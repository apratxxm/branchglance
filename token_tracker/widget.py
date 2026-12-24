from __future__ import annotations

import ctypes
import argparse
import atexit
import faulthandler
import json
import logging
import math
import os
import re
import secrets
import socket
import subprocess
import threading
import time
import unicodedata
from dataclasses import dataclass
from contextlib import suppress, contextmanager
from collections import deque
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


_shutdown_trace_file = None
_shutdown_trace_lock = threading.Lock()


def _cancel_shutdown_trace() -> None:
    global _shutdown_trace_file
    with _shutdown_trace_lock:
        if _shutdown_trace_file is not None:
            faulthandler.cancel_dump_traceback_later()
            _shutdown_trace_file.close()
            _shutdown_trace_file = None


# Register before importing services so their atexit cleanup is traced too.
atexit.register(_cancel_shutdown_trace)

import pystray
import webview
from PIL import Image

from .limit_reset import LimitResetService, _runtime_dir
from .server import CACHE, FAST_CLAUDE_LIMITS, Handler, ThreadingHTTPServer, _claim_address
from . import agent_links, debug_report, product, reset_delivery, reset_use, server as server_module
from . import ledger_service


_WAIT_OBJECT_0 = 0x0
_WAIT_ABANDONED = 0x80
_WAIT_TIMEOUT = 0x102
SETTINGS_DIALOG_WAIT_SECONDS = 300.0
BRIDGE_REFUSAL_DEADLINES = {
    "queue_message": 20.0,
    "reset_offer": 20.0,
    "reset_use": 20.0,
    "reset_manage": 10.0,
    "open_thread": 10.0,
    "open_reset_actions": 10.0,
    "save_ledger_csv": SETTINGS_DIALOG_WAIT_SECONDS + 10.0,
}


@dataclass
class NativeBridgeReceipt:
    authority: object
    window: object
    operation: str
    source_url: str
    top_url: str
    generation: int
    committed: bool = False


@dataclass
class SettingsChildReservation:
    token: str
    authority: object
    window: object | None = None
    opener_receipt: object | None = None
    source_window: object | None = None
    native_created: bool = False


class BridgeAuthority:
    """Per-window bridge lease tied to a native receipt and trusted document generation."""

    def __init__(self, page_paths):
        self._lock = threading.RLock()
        self._page_paths = frozenset(page_paths)
        self._port = None
        self._generation = 0
        self._document_epoch = 0
        self._admitted = False
        self._shutting_down = False
        self._window = None
        self._pending_window = None
        self._adapter = None
        self._navigating = False
        self._document_url = None
        self._previous_document_url = None
        self._pending_navigation_id = None

    @property
    def generation(self):
        with self._lock:
            return self._generation

    def enable(self, port):
        with self._lock:
            self._port = int(port)
            self._admitted = False

    def install(self, window, adapter=None):
        with self._lock:
            if self._port is None or self._shutting_down:
                return False
            if self._window is not None:
                return self._window is window and self._adapter is adapter
            if self._pending_window is not None and self._pending_window is not window:
                return False
            self._window = window
            self._adapter = adapter
            self._pending_window = None
            return True

    def reserve_window(self, window):
        with self._lock:
            if self._shutting_down or self._port is None or self._window is not None:
                return False
            if self._pending_window not in (None, window):
                return False
            self._pending_window = window
            return True

    def activate(self, window, adapter, target_url):
        with self._lock:
            if (self._port is None or self._shutting_down or self._window is not window
                    or self._adapter is not adapter or not self._trusted_url_locked(target_url)):
                return False
            self._admitted = True
            return True

    def already_installed(self, window, adapter):
        with self._lock:
            return self._window is window and self._adapter is adapter

    def guards_installed(self, window):
        with self._lock:
            return self._window is window and self._adapter is not None and self._port is not None

    def window_registered(self, window):
        with self._lock:
            if self._port is None or self._shutting_down:
                return False
            if window is None:
                return self._window is None and self._pending_window is None
            return (self._window is window and self._adapter is not None) or self._pending_window is window

    def document_ready(self, window):
        with self._lock:
            return (self._window is window and self._admitted and not self._shutting_down
                    and not self._navigating and self._document_url is not None)

    def revoke(self):
        with self._lock:
            self._shutting_down = True
            self._admitted = False
            self._pending_window = None
            self._generation += 1

    def begin_navigation(self, target, navigation_id=None):
        if not self._lock.acquire(blocking=False):
            return None
        try:
            self._generation += 1
            self._previous_document_url = self._document_url
            self._navigating = True
            self._pending_navigation_id = navigation_id
            return (self._admitted and not self._shutting_down
                    and self._trusted_url_locked(target))
        finally:
            self._lock.release()

    def cancel_navigation(self, navigation_id=None):
        with self._lock:
            if (navigation_id is not None and self._pending_navigation_id is not None
                    and navigation_id != self._pending_navigation_id):
                return False
            self._navigating = False
            self._document_url = self._previous_document_url
            self._previous_document_url = None
            self._pending_navigation_id = None
            return bool(self._document_url)

    def complete_navigation(self, navigation_id, succeeded, top_url):
        with self._lock:
            if self._pending_navigation_id is None and navigation_id is not None:
                return False
            if (navigation_id is not None and self._pending_navigation_id is not None
                    and navigation_id != self._pending_navigation_id):
                return False
            if succeeded and self._admitted and self._trusted_url_locked(top_url):
                self._document_url = top_url
                self._document_epoch += 1
                self._navigating = False
                self._previous_document_url = None
                self._pending_navigation_id = None
                return True
            self._navigating = True
            return False

    def trusted_url(self, value):
        with self._lock:
            return self._trusted_url_locked(value)

    def _trusted_url_locked(self, value):
        port = self._port
        if not port or not isinstance(value, str):
            return False
        try:
            parsed = urlsplit(value)
            return (parsed.scheme == "http" and parsed.hostname == "127.0.0.1"
                    and parsed.port == port and not parsed.username and not parsed.password
                    and parsed.path in self._page_paths and not parsed.query)
        except (ValueError, TypeError):
            return False

    def receive(self, window, operation, sender_url, top_url, allowed_operations):
        receipt, _refusal, _generation = self.receive_status(window, operation, sender_url, top_url,
                                                              allowed_operations)
        return receipt

    def receive_status(self, window, operation, sender_url, top_url, allowed_operations):
        if not self._lock.acquire(blocking=False):
            epoch = self._document_epoch
            return None, "suspended" if self._navigating else "contended", epoch
        try:
            if (not self._admitted or self._shutting_down or self._window is not window):
                return None, "rejected", self._document_epoch
            if (not isinstance(operation, str) or operation.startswith("_") or "." in operation
                    or operation not in allowed_operations
                    or not self._trusted_url_locked(sender_url) or not self._trusted_url_locked(top_url)):
                return None, "rejected", self._document_epoch
            if self._navigating or self._document_url is None:
                return None, "suspended", self._document_epoch
            if (urlsplit(sender_url).path != urlsplit(top_url).path
                    or urlsplit(sender_url).netloc != urlsplit(top_url).netloc
                    or urlsplit(top_url).path != urlsplit(self._document_url).path
                    or urlsplit(top_url).netloc != urlsplit(self._document_url).netloc):
                return None, "rejected", self._document_epoch
            return NativeBridgeReceipt(self, window, operation, sender_url, top_url, self._generation), None, self._document_epoch
        finally:
            self._lock.release()

    def retryable_current(self, window, operation, sender_url, top_url, generation, allowed_operations):
        return self.retryable_state(window, operation, sender_url, top_url, generation,
                                    allowed_operations) == "current"

    def retryable_state(self, window, operation, sender_url, top_url, generation, allowed_operations):
        if not self._lock.acquire(blocking=False):
            return "contended"
        try:
            if (not self._admitted or self._shutting_down or self._window is not window
                    or generation != self._document_epoch or operation not in allowed_operations
                    or operation.startswith("_") or "." in operation
                    or not self._trusted_url_locked(sender_url) or not self._trusted_url_locked(top_url)):
                return "stale"
            if self._navigating or self._document_url is None:
                return "pending"
            if (urlsplit(sender_url).netloc != urlsplit(top_url).netloc
                    or urlsplit(sender_url).path != urlsplit(top_url).path
                    or urlsplit(top_url).netloc != urlsplit(self._document_url).netloc
                    or urlsplit(top_url).path != urlsplit(self._document_url).path):
                return "stale"
            return "current"
        finally:
            self._lock.release()

    def receipt_is_current(self, receipt, window, operation=None):
        with self._lock:
            return self.receipt_is_current_locked(receipt, window, operation)

    def allows_popup(self, window, top_url):
        if not self._lock.acquire(blocking=False):
            return False
        try:
            return (self._admitted and not self._shutting_down and not self._navigating
                    and self._window is window and self._document_url is not None
                    and self._trusted_url_locked(top_url)
                    and urlsplit(top_url).path == urlsplit(self._document_url).path
                    and urlsplit(top_url).netloc == urlsplit(self._document_url).netloc)
        finally:
            self._lock.release()

    def receipt_is_current_locked(self, receipt, window, operation=None):
        return (isinstance(receipt, NativeBridgeReceipt) and receipt.authority is self
                and receipt.window is window and self._window is window
                and receipt.generation == self._generation and self._admitted
                and not self._shutting_down and not self._navigating and self._document_url is not None
                and (operation is None or receipt.operation == operation))

    def commit(self, receipt, window, operation):
        """Linearize a side effect against navigation and shutdown without holding the lock through UI work."""
        with self._lock:
            if not self.receipt_is_current_locked(receipt, window, operation):
                return False
            receipt.committed = True
            return True


def _explicit_external_url(value):
    """Only the dashboard's deliberate public bug-report link is handed off."""
    try:
        parsed = urlsplit(str(value))
        if (parsed.scheme != "https" or parsed.hostname != "github.com" or parsed.port is not None
                or parsed.username or parsed.password or parsed.path != "/apratxxm/branchglance/issues/new"
                or parsed.fragment):
            return False
        query = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
        if set(query) - {"template", "version", "os"} or any(len(values) != 1 for values in query.values()):
            return False
        if query.get("template") != ["bug_report.yml"]:
            return False
        if "version" in query and not re.fullmatch(r"\d+\.\d+\.\d+(?:[-.][A-Za-z0-9.]+)?", query["version"][0]):
            return False
        return "os" not in query or query["os"][0] in {"Windows", "macOS", "Linux", "unknown"}
    except (TypeError, ValueError):
        return False


_MAIN_BRIDGE_OPERATIONS = frozenset({
    "begin_drag", "close", "end_drag", "fit", "get_inspection_hotkey", "get_keep_open",
    "get_monitors", "get_widget_lock", "minimize", "open_reset_actions", "open_thread",
    "pointer_over", "queue_message", "recenter", "reset_manage", "reset_offer", "reset_use",
    "resize", "resize_start", "select_monitor",
    "set_inspection_hotkey", "set_keep_open", "set_monitor_name", "set_notch",
    "set_widget_lock", "toggle_maximize",
})
_SETTINGS_BRIDGE_OPERATIONS = frozenset({"close_settings", "save_ledger_csv"})
_RECEIPTED_OPERATIONS = frozenset({"open_reset_actions", "open_thread", "queue_message", "reset_manage",
                                   "reset_offer", "reset_use", "save_ledger_csv"})


def claim_install_mutex(timeout: float = 20.0) -> tuple[object | None, str]:
    """Wait briefly for setup to finish before importing the frozen policy snapshot."""
    if not product.is_frozen():
        return None, "acquired"
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        kernel32.WaitForSingleObject.restype = ctypes.c_ulong
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = product.create_secured_mutex(product.INSTALL_MUTEX_NAME)
    except (AttributeError, OSError):
        return None, "failed"
    result = kernel32.WaitForSingleObject(handle, max(0, min(int(timeout * 1000), 0xFFFFFFFE)))
    if result == _WAIT_OBJECT_0:
        return handle, "acquired"
    if result == _WAIT_ABANDONED:
        product.release_secured_mutex(handle)
        return None, "abandoned"
    kernel32.CloseHandle(handle)
    return None, "busy" if result == _WAIT_TIMEOUT else "failed"


def claim_instance_mutex(name: str | None = None) -> tuple[object | None, str]:
    """Try to own the per-session single-instance mutex, without waiting.

    Opening an existing mutex says nothing about ownership (another process
    may only hold a handle), so ownership is decided by a zero-time wait.
    Returns ``(handle, status)`` where status is ``acquired``, ``abandoned``
    (the previous owner died while holding it: we now own it and must recover),
    ``busy`` (a live owner: another Branchglance or the installer) or ``failed``.
    The handle is returned only when the mutex is owned.
    """
    name = name or product.INSTANCE_MUTEX_NAME
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    except (AttributeError, OSError):
        return None, "acquired"  # not Windows: no named-mutex facility
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    kernel32.WaitForSingleObject.restype = ctypes.c_ulong
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    try:
        handle = product.create_secured_mutex(name)
    except (AttributeError, OSError):
        return None, "failed"
    if not handle:
        return None, "failed"
    result = kernel32.WaitForSingleObject(handle, 0)
    if result == _WAIT_OBJECT_0:
        return handle, "acquired"
    if result == _WAIT_ABANDONED:
        return handle, "abandoned"
    kernel32.CloseHandle(handle)
    return None, "busy" if result == _WAIT_TIMEOUT else "failed"


def acquire_instance_mutex(name: str | None = None) -> tuple[object | None, bool]:
    """``(handle, owned)`` view of :func:`claim_instance_mutex`; abandoned counts as owned."""
    handle, status = claim_instance_mutex(name)
    return (handle, True) if status in ("acquired", "abandoned") else (None, False)


def recover_abandoned_instance() -> None:
    """The previous instance died holding the mutex: discard what only it could have cleaned up."""
    logging.getLogger(__name__).warning("Previous Branchglance instance ended without releasing its lock; recovering")
    with suppress(OSError):
        product.control_nonce_path().unlink()


def show_message(title: str, text: str) -> None:
    """Visible, blocking notice for failures that happen before any window exists."""
    logging.getLogger(__name__).error("%s: %s", title, text)
    try:
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x40)  # MB_OK | MB_ICONINFORMATION
    except (AttributeError, OSError):
        pass


_LineReader = product.LineReader
CONTROL_REPLY_LIMIT = product.CONTROL_REPLY_LIMIT


def _control_request(line: str, timeout: float = 0.6) -> str | None:
    """One line out, one line back, against the control port. None on any failure."""
    return product.control_request(line, port=CONTROL_PORT, timeout=timeout)


def control_command(command: str, nonce: str | None = None, timeout: float = 0.6) -> str | None:
    """Authenticated command to this session's app (see :func:`product.control_command`)."""
    nonce = read_control_nonce() if nonce is None else nonce
    return product.control_command(command, nonce, port=CONTROL_PORT, timeout=timeout)


def read_control_nonce() -> str | None:
    return product.read_nonce_file(product.control_nonce_path())


def _reset_usage(provider):
    """The percentages already on screen, for the confirm step."""
    snapshot = CACHE.get_background()
    snapshot = FAST_CLAUDE_LIMITS.overlay(snapshot) if snapshot else {}
    for row in snapshot.get("providers") or ():
        if isinstance(row, dict) and str(row.get("name", "")).lower() == provider:
            if provider == "claude" and row.get("identityVerified") is not True:
                return {}  # Possibly another account's figures.
            return {name: (row.get(name) or {}).get("percent") for name in ("fiveHour", "weekly")}
    return {}


def _warm_snapshot() -> None:
    try:
        CACHE.get()
    except Exception:
        logging.getLogger(__name__).exception("Branchglance snapshot warmup failed")


class _StartupCancelled(Exception):
    """A shutdown (maintenance-exit) was accepted before startup finished."""


HTTP_HOST = "127.0.0.1"
_INSTANCE_HANDLE = None
HTTP_PORT = 8765
WEBVIEW2_ARGUMENTS_ENV = "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"
# V8's size mode keeps the page's JS heap near 10 MB instead of ~60 MB (measured over 40 minutes);
# the widget's script work is light, so the speed it trades away is not noticeable.
WEBVIEW2_MEMORY_ARGUMENTS = "--js-flags=--optimize-for-size"


def apply_webview2_memory_arguments(environ=None) -> None:
    """Ask WebView2 for V8's size mode unless the user already passes their own V8 flags."""
    environ = os.environ if environ is None else environ
    current = environ.get(WEBVIEW2_ARGUMENTS_ENV, "").strip()
    if "--js-flags" in current:
        return
    environ[WEBVIEW2_ARGUMENTS_ENV] = f"{current} {WEBVIEW2_MEMORY_ARGUMENTS}".strip()
CONTROL_PORT = product.CONTROL_PORT
# A just-closed instance can leave the listening ports unavailable for a moment
# (TIME_WAIT); retry a bounded number of times, then fail visibly.
BIND_RETRY_ATTEMPTS = 20
BIND_RETRY_DELAY = 0.25
CONTROL_LINE_LIMIT = 160

# quit() stops three background services that each wait on their own worker. Run
# side by side under one budget so a slow one cannot stack onto the others and push
# shutdown past what an upgrade or a user will wait. The workers are daemons: one
# still finishing when the budget ends cannot keep the process alive.
SHUTDOWN_SERVICES_BUDGET = 6.0


def _arm_shutdown_trace(root: Path | None = None, timeout: float = 10.0) -> None:
    global _shutdown_trace_file
    with _shutdown_trace_lock:
        if _shutdown_trace_file is not None:
            return
        try:
            path = (root if root is not None else _runtime_dir()) / "logs" / "shutdown-trace.log"
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists() and path.stat().st_size >= 192 * 1024:
                with path.open("wb"):
                    pass
            stream = path.open("ab")
            try:
                faulthandler.dump_traceback_later(timeout, repeat=False, file=stream, exit=False)
            except Exception:
                stream.close()
                raise
            _shutdown_trace_file = stream
        except (OSError, RuntimeError, ValueError):
            logging.getLogger(__name__).warning("Could not arm shutdown trace")


def _stop_claude_usage_refresher() -> None:
    from . import claude_usage_api
    claude_usage_api.REFRESHER.stop()


def _stop_services_together(steps, budget: float | None = None) -> None:
    budget = SHUTDOWN_SERVICES_BUDGET if budget is None else budget
    end = time.monotonic() + budget
    threads = []
    for step in steps:
        def run(step=step) -> None:
            with suppress(Exception):
                step()
        try:
            thread = threading.Thread(target=run, name="shutdown-step", daemon=True)
            thread.start()
        except Exception:
            continue  # never run a blocking stop inline: the rest of quit() must still happen
        threads.append(thread)
    for thread in threads:
        thread.join(max(0.0, end - time.monotonic()))


WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
PM_NOREMOVE = 0x0000
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_NOREPEAT = 0x0001, 0x0002, 0x0004, 0x4000
VK_T = 0x54
INSPECTION_HOTKEY_ID = 0x544B
INSPECTION_HOTKEY_STOP_SECONDS = 1.0
WINDOW_WIDTH = 420
# Main cards fit this opening size; the chat list takes the remaining space.
WINDOW_HEIGHT = 880
WINDOW_CORNER_RADIUS = 20
# Windows 11 DWM attributes: compositor-drawn rounded corners clip WebView2 content
# (a GDI window region does not) and the border colour "none" removes the 1px outline.
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_BORDER_COLOR = 34
DWMWA_SYSTEMBACKDROP_TYPE = 38
DWMWCP_DONOTROUND = 1
DWMWCP_ROUND = 2
DWMWA_COLOR_NONE = 0xFFFFFFFE
DWMSBT_NONE = 1
DWM_BB_ENABLE = 0x1
DWM_BB_BLURREGION = 0x2


def _set_dwm_attribute(dwmapi, hwnd_ptr, attribute: int, value: int) -> bool:
    """DwmSetWindowAttribute with a DWORD value; False when unsupported (pre-Windows 11)."""
    if dwmapi is None:
        return False
    data = ctypes.c_uint32(value)
    try:
        return dwmapi.DwmSetWindowAttribute(hwnd_ptr, attribute, ctypes.byref(data), ctypes.sizeof(data)) == 0
    except (AttributeError, OSError, ctypes.ArgumentError):
        return False


class _BlurBehind(ctypes.Structure):
    _fields_ = [("dwFlags", ctypes.c_uint32), ("fEnable", ctypes.c_int32),
                ("hRgnBlur", ctypes.c_void_p), ("fTransitionOnMaximized", ctypes.c_int32)]


def _clear_backdrop(hwnd) -> None:
    _set_dwm_attribute(getattr(ctypes.windll, "dwmapi", None), ctypes.c_void_p(hwnd),
                       DWMWA_SYSTEMBACKDROP_TYPE, DWMSBT_NONE)


def _enable_see_through(window, hwnd) -> bool:
    """Let the desktop show wherever the page paints nothing. False leaves the window solid.

    DWM then honors the window's alpha: the web view's background is already transparent, and
    black painted by the host has none. An empty blur region asks for the alpha alone. The window
    is not layered (unlike TransparencyKey), so the gaps still take the pointer and clicks, and
    crossing one does not leave the widget.
    """
    if hwnd is None:
        return False
    try:
        native = window.native
        if native.browser.webview.DefaultBackgroundColor.A != 0:
            return False
        from System.Drawing import Color

        gdi32 = ctypes.windll.gdi32
        region = gdi32.CreateRectRgn(0, 0, -1, -1)
        if not region:
            return False
        try:
            blur = _BlurBehind(DWM_BB_ENABLE | DWM_BB_BLURREGION, 1, region, 0)
            result = ctypes.windll.dwmapi.DwmEnableBlurBehindWindow(ctypes.c_void_p(hwnd), ctypes.byref(blur))
        finally:
            gdi32.DeleteObject(ctypes.c_void_p(region))
        if result != 0:
            return False
        native.BackColor = Color.Black
        # In dark mode pywebview gives every window the Mica backdrop, a grey box behind the page,
        # and sets it again whenever a Windows preference changes. This window has no title bar to theme.
        native.update_title_bar_theme = lambda: None
        _clear_backdrop(hwnd)
        return True
    except Exception:
        logging.getLogger(__name__).warning("Could not make the window see-through; keeping it solid",
                                            exc_info=True)
        return False


class _Rect(ctypes.Structure):
    """Win32 RECT, kept local so this module remains importable off Windows."""

    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


_MONITOR_INFO_LOCK = threading.Lock()
_MONITOR_INFO_TYPES = None


def _monitor_info_type(device: bool = False):
    """Create and retain the monitor structures before ctypes caches pointers to them."""
    global _MONITOR_INFO_TYPES
    with _MONITOR_INFO_LOCK:
        if _MONITOR_INFO_TYPES is None:
            class MonitorInfo(ctypes.Structure):
                _fields_ = [("size", ctypes.c_ulong), ("monitor", _Rect),
                            ("work", _Rect), ("flags", ctypes.c_ulong)]

            class MonitorInfoEx(ctypes.Structure):
                _fields_ = [("size", ctypes.c_ulong), ("monitor", _Rect),
                            ("work", _Rect), ("flags", ctypes.c_ulong),
                            ("device", ctypes.c_wchar * 32)]

            _MONITOR_INFO_TYPES = (MonitorInfo, MonitorInfoEx)
        return _MONITOR_INFO_TYPES[1 if device else 0]


@contextmanager
def _physical_coordinates():
    """Use one coordinate space for native rectangles on mixed-DPI displays."""
    previous = None
    try:
        user32 = ctypes.windll.user32
        user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        previous = user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
    except (AttributeError, OSError, ctypes.ArgumentError):
        pass
    try:
        yield
    finally:
        if previous:
            with suppress(AttributeError, OSError, ctypes.ArgumentError):
                user32.SetThreadDpiAwarenessContext(previous)


@_physical_coordinates()
def _work_area(hwnd: int | None = None) -> tuple[int, int, int, int]:
    """Usable monitor bounds, excluding the taskbar (including secondary screens)."""
    user32 = ctypes.windll.user32
    try:
        if hwnd:
            MonitorInfo = _monitor_info_type()
            user32.MonitorFromWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
            user32.MonitorFromWindow.restype = ctypes.c_void_p
            user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            info = MonitorInfo()
            info.size = ctypes.sizeof(info)
            monitor = user32.MonitorFromWindow(hwnd, 2)  # nearest monitor
            if monitor and user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
                r = info.work
                return r.left, r.top, r.right, r.bottom
        rect = _Rect()
        if user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
            return rect.left, rect.top, rect.right, rect.bottom
    except (AttributeError, OSError):
        pass
    return 0, 0, user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)


MIN_WINDOW_WIDTH, MIN_WINDOW_HEIGHT = 300, 600
BOUNDS_SAVE_DELAY_SECONDS = 0.6
NOTCH_WIDTH = 680
NOTCH_COLLAPSED_HEIGHT = 148
NOTCH_MIN_HEIGHT, NOTCH_DEFAULT_HEIGHT = NOTCH_COLLAPSED_HEIGHT, 560
COMPACT_NOTCH_MODES = {"idle", "rest", "controls", "inspect", "dashboard", "settings"}
COMPACT_NOTCH_SIZES = {"idle": (540, 100), "rest": (540, 100),
                       "controls": (540, 126), "inspect": (540, 114),
                       "dashboard": (806, 676), "settings": (540, 470)}
COMPACT_DASHBOARD_MIN_HEIGHT = 478
COMPACT_SETTINGS_HEIGHTS = (240, 676)
# The page lives in a browser control this wide, whatever the window's size, so
# opening and closing only uncover it: nothing inside reflows or slides about.
PAGE_WIDTH = 840
# The compact widget is drawn at three quarters of its page size: the web view zooms and every window is sized to match.
# The sizes above stay in page pixels; ui_scale is applied only where they become window pixels.
UI_SCALE = 0.75
COMPACT_ONE_LIMIT_SAVING = 42  # one row of limits
COMPACT_DRAG_LEASE_SECONDS = 60
COMPACT_DRAG_WATCHDOG_SECONDS = 0.10
COMPACT_DRAG_FOLLOW_SECONDS = 1 / 120
COMPACT_DRAG_THRESHOLD = 3  # physical pixels of travel before a press becomes a drag
COMPACT_NOTCH_TRANSITION_SECONDS = 0.2
COMPACT_NOTCH_CLOSE_TRANSITION_SECONDS = 0.16
NOTCH_TRANSITION_SECONDS = 0.125
NOTCH_OPEN_TRANSITION_SECONDS = 0.182
NOTCH_FRAME_INTERVAL = 1 / 120
NOTCH_EVENT_GUARD_SECONDS = 1.0


def _window_state_path() -> Path:
    return _runtime_dir() / "window-state.json"


WINDOW_STATE_RETRY_SECONDS = 0.05


def _read_window_state_bytes(path: Path, attempts: int) -> bytes | None:
    """The saved file, or None when there is none. Waits out a brief lock by another program, then raises OSError."""
    for attempt in range(attempts):
        if attempt:
            time.sleep(WINDOW_STATE_RETRY_SECONDS)
        try:
            return path.read_bytes()
        except FileNotFoundError:
            return None
        except OSError:
            if attempt == attempts - 1:
                raise


def _saved_window_state(source: Path | dict) -> dict:
    """Saved state from a file or an already-read dict; {} when the file is missing or unusable."""
    if isinstance(source, dict):
        return source
    try:
        state = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    return state if isinstance(state, dict) else {}


def _load_window_bounds(source: Path | dict) -> dict | None:
    """Last normal (un-maximized) bounds in pywebview logical pixels, if valid."""
    data = _saved_window_state(source)
    bounds = {}
    for key in ("x", "y", "width", "height"):
        value = data.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            return None
        bounds[key] = int(value)
    if bounds["width"] < 100 or bounds["height"] < 100:
        return None
    bounds["maximized"] = data.get("maximized") is True
    return bounds


# Placement, lock, hotkey and monitor-name writes all merge into one file from
# different threads; the whole read-merge-write must not interleave.
_WINDOW_STATE_LOCK = threading.Lock()


def _update_window_state(path: Path, change) -> None:
    """Apply ``change`` to the saved state and write it back, or raise OSError with the file untouched.

    A file that cannot be read is never replaced: that would erase every other saved value.
    Damaged JSON is first copied to ``<name>.bad``, which keeps only the newest damaged copy.
    """
    with _WINDOW_STATE_LOCK:
        raw = _read_window_state_bytes(path, attempts=3)
        try:
            state = {} if raw is None else json.loads(raw.decode("utf-8"))
        except (ValueError, RecursionError):
            product.atomic_write_bytes(path.with_name(path.name + ".bad"), raw)
            state = {}
        if not isinstance(state, dict):
            raise OSError("saved window state is not in a known format")
        change(state)
        product.atomic_write_bytes(path, json.dumps(state, sort_keys=True).encode("utf-8"))


def _save_window_bounds(path: Path, bounds: dict) -> None:
    _update_window_state(path, lambda state: state.update(bounds))


def _system_scale() -> float:
    try:
        user32 = ctypes.windll.user32
        return (user32.GetDpiForSystem() or 96) / 96 if hasattr(user32, "GetDpiForSystem") else 1.0
    except (AttributeError, OSError):
        return 1.0


def _monitor_work_areas(physical: bool = False) -> list[tuple[int, int, int, int]]:
    """Work areas of every connected monitor.

    Logical pixels (what pywebview uses) by default; physical pixels, the space of
    GetWindowRect/SetWindowPos and of the saved bounds, with ``physical=True``.
    """
    areas: list[tuple[int, int, int, int]] = []
    try:
        user32 = ctypes.windll.user32

        MonitorInfo = _monitor_info_type()

        callback_type = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(_Rect), ctypes.c_long)
        scale = 1.0 if physical else _system_scale()

        def collect(monitor, _dc, _rect, _data):
            info = MonitorInfo()
            info.size = ctypes.sizeof(info)
            if user32.GetMonitorInfoW(ctypes.c_void_p(monitor), ctypes.byref(info)):
                r = info.work
                areas.append((round(r.left / scale), round(r.top / scale), round(r.right / scale), round(r.bottom / scale)))
            return 1

        user32.EnumDisplayMonitors(None, None, callback_type(collect), 0)
    except (AttributeError, OSError, ValueError):
        return []
    return areas


class _DisplayConfigLuid(ctypes.Structure):
    _fields_ = [("low_part", ctypes.c_uint32), ("high_part", ctypes.c_int32)]


class _DisplayConfigPathSourceInfo(ctypes.Structure):
    _fields_ = [("adapter_id", _DisplayConfigLuid), ("id", ctypes.c_uint32),
                ("mode_info_idx", ctypes.c_uint32), ("status_flags", ctypes.c_uint32)]


class _DisplayConfigPathTargetInfo(ctypes.Structure):
    _fields_ = [("adapter_id", _DisplayConfigLuid), ("id", ctypes.c_uint32),
                ("mode_info_idx", ctypes.c_uint32), ("output_technology", ctypes.c_uint32),
                ("rotation", ctypes.c_uint32), ("scaling", ctypes.c_uint32),
                ("refresh_rate_numerator", ctypes.c_uint32),
                ("refresh_rate_denominator", ctypes.c_uint32),
                ("scan_line_ordering", ctypes.c_uint32), ("target_available", ctypes.c_int32),
                ("status_flags", ctypes.c_uint32)]


class _DisplayConfigPathInfo(ctypes.Structure):
    _fields_ = [("source_info", _DisplayConfigPathSourceInfo),
                ("target_info", _DisplayConfigPathTargetInfo), ("flags", ctypes.c_uint32)]


class _DisplayConfigModeUnion(ctypes.Union):
    _fields_ = [("alignment", ctypes.c_uint64), ("data", ctypes.c_byte * 48)]


class _DisplayConfigModeInfo(ctypes.Structure):
    _fields_ = [("info_type", ctypes.c_uint32), ("id", ctypes.c_uint32),
                ("adapter_id", _DisplayConfigLuid), ("data", _DisplayConfigModeUnion)]


class _DisplayConfigDeviceInfoHeader(ctypes.Structure):
    _fields_ = [("info_type", ctypes.c_uint32), ("size", ctypes.c_uint32),
                ("adapter_id", _DisplayConfigLuid), ("id", ctypes.c_uint32)]


class _DisplayConfigSourceNameInfo(ctypes.Structure):
    _fields_ = [("header", _DisplayConfigDeviceInfoHeader),
                ("view_gdi_device_name", ctypes.c_wchar * 32)]


class _DisplayConfigTargetNameInfo(ctypes.Structure):
    _fields_ = [("header", _DisplayConfigDeviceInfoHeader), ("flags", ctypes.c_uint32),
                ("output_technology", ctypes.c_uint32), ("edid_manufacturer_id", ctypes.c_uint16),
                ("edid_product_code_id", ctypes.c_uint16), ("connector_instance", ctypes.c_uint32),
                ("monitor_friendly_device_name", ctypes.c_wchar * 64),
                ("monitor_device_path", ctypes.c_wchar * 128)]


class _WinPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_int32), ("y", ctypes.c_int32)]


class _WinMessage(ctypes.Structure):
    _fields_ = [("hwnd", ctypes.c_void_p), ("message", ctypes.c_uint32),
                ("wparam", ctypes.c_size_t), ("lparam", ctypes.c_ssize_t),
                ("time", ctypes.c_uint32), ("point", _WinPoint), ("private", ctypes.c_uint32)]


def _display_source_targets() -> dict[str, list[dict]]:
    """Return active GDI sources and target connector/path records from Windows."""
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        get_sizes = user32.GetDisplayConfigBufferSizes
        get_sizes.argtypes = [ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_uint32)]
        get_sizes.restype = ctypes.c_int32
        query = user32.QueryDisplayConfig
        query.argtypes = [ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32),
                          ctypes.POINTER(_DisplayConfigPathInfo), ctypes.POINTER(ctypes.c_uint32),
                          ctypes.POINTER(_DisplayConfigModeInfo), ctypes.c_void_p]
        query.restype = ctypes.c_int32
        get_device_info = user32.DisplayConfigGetDeviceInfo
        get_device_info.argtypes = [ctypes.POINTER(_DisplayConfigDeviceInfoHeader)]
        get_device_info.restype = ctypes.c_int32

        flags = 0x00000002  # QDC_ONLY_ACTIVE_PATHS
        for _attempt in range(2):  # a single bounded retry handles a hot-plug between the two calls
            path_count, mode_count = ctypes.c_uint32(), ctypes.c_uint32()
            if get_sizes(flags, ctypes.byref(path_count), ctypes.byref(mode_count)) != 0:
                return {}
            paths = (_DisplayConfigPathInfo * path_count.value)()
            modes = (_DisplayConfigModeInfo * mode_count.value)()
            actual_paths, actual_modes = ctypes.c_uint32(path_count.value), ctypes.c_uint32(mode_count.value)
            result = query(flags, ctypes.byref(actual_paths), paths, ctypes.byref(actual_modes), modes, None)
            if result == 122:  # ERROR_INSUFFICIENT_BUFFER after a display change
                continue
            if result != 0:
                return {}

            sources: dict[str, list[dict]] = {}
            for path in paths[:actual_paths.value]:
                name = _DisplayConfigSourceNameInfo()
                name.header = _DisplayConfigDeviceInfoHeader(1, ctypes.sizeof(name),
                                                             path.source_info.adapter_id,
                                                             path.source_info.id)
                if get_device_info(ctypes.byref(name.header)) != 0 or not name.view_gdi_device_name:
                    continue
                target = _DisplayConfigTargetNameInfo()
                target.header = _DisplayConfigDeviceInfoHeader(2, ctypes.sizeof(target),
                                                               path.target_info.adapter_id,
                                                               path.target_info.id)
                device_path = None
                if get_device_info(ctypes.byref(target.header)) == 0 and target.monitor_device_path:
                    device_path = target.monitor_device_path
                sources.setdefault(name.view_gdi_device_name, []).append({
                    "output_technology": int(path.target_info.output_technology),
                    "device_path": device_path,
                })
            return sources
        return {}
    except (AttributeError, OSError, ValueError, ctypes.ArgumentError):
        return {}


def _display_source_output_technologies() -> dict[str, set[int]]:
    """Compatibility view used by diagnostics and focused classification tests."""
    return {source: {target["output_technology"] for target in targets}
            for source, targets in _display_source_targets().items()}


def _display_stable_ids_by_source(source_targets: dict[str, list[dict]]) -> dict[str, str]:
    """Use a physical path only when it maps one-to-one to one active GDI source."""
    paths_by_source = {}
    for source, targets in source_targets.items():
        paths = [target.get("device_path") for target in targets]
        if not paths or any(not isinstance(path, str) or not path for path in paths):
            continue
        paths_by_source[source] = {path.casefold(): path for path in paths}
    sources_by_path: dict[str, set[str]] = {}
    for source, paths in paths_by_source.items():
        for normalized_path in paths:
            sources_by_path.setdefault(normalized_path, set()).add(source)
    return {source: next(iter(paths.values())) for source, paths in paths_by_source.items()
            if len(paths) == 1 and len(sources_by_path[next(iter(paths))]) == 1}


def _monitor_key(value) -> str:
    return value.casefold() if isinstance(value, str) else ""


def _is_stable_monitor_id(value) -> bool:
    """DisplayConfig monitor device paths have this prefix; GDI aliases do not."""
    return _monitor_key(value).startswith("\\\\?\\display#")


def _display_kinds_by_device(source_technologies: dict[str, set[int]]) -> dict[str, str]:
    """Classify only unambiguous source-to-target identities; unknowns stay neutral."""
    internal = {0x80000000, 6, 11, 13}
    external = {0, 1, 2, 3, 4, 5, 8, 9, 10, 12, 14, 15, 16, 17, 18}
    kinds = {}
    for source, technologies in source_technologies.items():
        target_kinds = {"internal" if value in internal else "external" if value in external else None
                        for value in technologies}
        if len(target_kinds) == 1 and None not in target_kinds:
            kinds[source] = target_kinds.pop()
    return kinds


@_physical_coordinates()
def _monitor_descriptors() -> list[dict]:
    """Stable display device IDs, physical work areas and each display's own scale."""
    monitors = []
    try:
        user32 = ctypes.windll.user32
        user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]

        MonitorInfo = _monitor_info_type(device=True)

        callback_type = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
                                           ctypes.POINTER(_Rect), ctypes.c_ssize_t)

        def collect(handle, _dc, _rect, _data):
            info = MonitorInfo()
            info.size = ctypes.sizeof(info)
            if user32.GetMonitorInfoW(ctypes.c_void_p(handle), ctypes.byref(info)):
                scale = _system_scale()
                with suppress(AttributeError, OSError, ctypes.ArgumentError):
                    factor = ctypes.c_int()
                    if ctypes.windll.shcore.GetScaleFactorForMonitor(ctypes.c_void_p(handle), ctypes.byref(factor)) == 0 and factor.value:
                        scale = factor.value / 100
                r = info.work
                monitors.append({"id": info.device, "primary": bool(info.flags & 1),
                                 "scale": scale, "area": (r.left, r.top, r.right, r.bottom)})
            return 1

        user32.EnumDisplayMonitors(None, None, callback_type(collect), 0)
    except (AttributeError, OSError, ValueError):
        pass
    if not monitors:
        monitors = [{"id": "primary", "primary": True, "scale": _system_scale(), "area": _work_area()}]
    # Match GDI sources to active targets; only a one-to-one target path is a persisted identity.
    source_targets = _display_source_targets()
    technologies = {source: {target["output_technology"] for target in targets}
                    for source, targets in source_targets.items()}
    kinds = _display_kinds_by_device(technologies)
    stable_ids = _display_stable_ids_by_source(source_targets)
    monitors.sort(key=lambda monitor: monitor["id"])
    for index, monitor in enumerate(monitors, 1):
        gdi_id = monitor["id"]
        kind = kinds.get(gdi_id)
        stable_id = stable_ids.get(gdi_id)
        monitor.update(id=stable_id or gdi_id, stableId=stable_id, gdiId=gdi_id, index=index,
                       label="Laptop" if kind == "internal" else "Monitor" if kind == "external"
                       else f"Monitor {index}")
        if kind is not None:
            monitor["kind"] = kind
    return monitors


def _load_notch_placement(source: Path | dict) -> dict:
    try:
        placement = _saved_window_state(source).get("notch", {})
        if not isinstance(placement, dict):
            return {}
        valid = {"monitor_id": placement.get("monitor_id")} if isinstance(placement.get("monitor_id"), str) else {}
        if placement.get("manual") is True and all(
                isinstance(placement.get(key), (int, float)) and not isinstance(placement[key], bool)
                and math.isfinite(placement[key]) for key in ("x", "y")):
            valid.update(manual=True, x=round(placement["x"]), y=round(placement["y"]))
            reference_width = placement.get("reference_width")
            if type(reference_width) is int and reference_width > 0:
                valid["reference_width"] = reference_width
        return valid
    except (OSError, ValueError, AttributeError):
        return {}


def _monitor_names(source: Path | dict) -> dict[str, str]:
    values = _saved_window_state(source).get("monitor_names", {})
    if not isinstance(values, dict):
        return {}
    return {key.casefold(): value.strip() for key, value in values.items()
            if _is_stable_monitor_id(key) and _valid_monitor_name(value) is not None}


def _valid_monitor_name(value) -> str | None:
    if not isinstance(value, str):
        return None
    name = value.strip()
    # Control, format (bidi overrides, zero-width) and line/paragraph separators
    # could reorder or hide text in the Settings list.
    if not name or len(name) > 32 or any(unicodedata.category(char) in {"Cc", "Cf", "Zl", "Zp"} for char in name):
        return None
    return name


def _load_widget_lock(source: Path | dict) -> dict[str, bool]:
    state = _saved_window_state(source)
    return {"locked": state.get("widget_locked") is True,
            "expanded": state.get("widget_lock_expanded") is True,
            "keep_open": state.get("keep_open") is True}


INSPECTION_HOTKEYS = {"ctrl_shift_t", "ctrl_alt_t", "off"}


def _load_inspection_hotkey(source: Path | dict) -> str:
    value = _saved_window_state(source).get("inspection_hotkey")
    return value if isinstance(value, str) and value in INSPECTION_HOTKEYS else "ctrl_shift_t"


def _restorable_bounds(bounds: dict | None, areas: list[tuple[int, int, int, int]]) -> tuple[int, int, int, int] | None:
    """Saved bounds adjusted to a connected screen, or None when that screen is gone.

    The window must keep a grabbable part of its top edge on some work area.
    Size is capped to that area and the position nudged so the whole widget fits.
    """
    if not bounds or not areas:
        return None
    x, y, width, height = bounds["x"], bounds["y"], bounds["width"], bounds["height"]
    for left, top, right, bottom in areas:
        visible_width = min(x + width, right) - max(x, left)
        if visible_width < 80 or not (top <= y < bottom - 24):
            continue
        width = max(min(width, right - left), min(MIN_WINDOW_WIDTH, right - left))
        height = max(min(height, bottom - top), min(MIN_WINDOW_HEIGHT, bottom - top))
        x = min(max(x, left), right - width)
        y = min(max(y, top), bottom - height)
        return width, height, x, y
    return None


def _opening_bounds(area: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    left, top, right, bottom = area
    available_width, available_height = max(1, right-left-32), max(1, bottom-top-32)
    # Always open as the single-column widget; on short screens the chat list
    # (the only scroll region) absorbs the lost height.
    width = min(WINDOW_WIDTH, available_width)
    height = min(WINDOW_HEIGHT, available_height)
    return width, height, right-width-16, bottom-height-16


def _notch_height(height=None):
    if height is None:
        return NOTCH_DEFAULT_HEIGHT
    if isinstance(height, bool) or not isinstance(height, (int, float)) or (isinstance(height, float) and not math.isfinite(height)):
        raise ValueError("Notch height must be a finite number")
    return round(max(NOTCH_MIN_HEIGHT, height))


def _compact_notch_dimensions(mode, height=None):
    if not isinstance(mode, str) or mode not in COMPACT_NOTCH_MODES:
        raise ValueError("Unknown compact notch mode")
    width, default_height = COMPACT_NOTCH_SIZES[mode]
    if height is not None and (isinstance(height, bool) or not isinstance(height, (int, float))
                               or (isinstance(height, float) and not math.isfinite(height))):
        raise ValueError("Notch height must be a finite number")
    if mode == "inspect":
        # No limit here: _notch_target fits the list to the usable height of the widget's monitor.
        return width, round(max(default_height, height if height is not None else default_height))
    if mode in ("idle", "rest", "controls") and height is not None:
        # One limit column drops the bottom row.
        return width, round(min(default_height, max(default_height - COMPACT_ONE_LIMIT_SAVING, height)))
    if mode == "dashboard" and height is not None:
        # The 24h panel is shorter; every other dashboard view keeps the full height.
        return width, round(min(default_height, max(COMPACT_DASHBOARD_MIN_HEIGHT, height)))
    if mode == "settings" and height is not None:
        low, high = COMPACT_SETTINGS_HEIGHTS
        return width, round(min(high, max(low, height)))
    return width, default_height


def _notch_animation_enabled():
    """Respect the Windows accessibility preference for client-area animation."""
    enabled = ctypes.c_int(1)
    try:
        if ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0):
            return bool(enabled.value)
    except (AttributeError, OSError, ctypes.ArgumentError):
        pass
    return True


def _notch_transition_frame(start, target, progress):
    """One (width, height, x, y) frame, easing out (the page's CSS uses the same curve).

    Widths stay even and x follows the centre, so a centred page never wobbles by a pixel.
    """
    if progress >= 1:
        return tuple(target)
    eased = 1 - (1 - max(0.0, progress)) ** 3
    if eased <= 0:
        return tuple(start)
    width, height, y = (start[i] + (target[i] - start[i]) * eased for i in (0, 1, 3))
    if (start[0], start[2]) == (target[0], target[2]):
        # Opening and closing the list only change the height: moving the window sideways drags the page with it.
        return start[0], round(height), start[2], round(y)
    width = round(width / 2) * 2
    centre = (start[2] + start[0] / 2) + ((target[2] + target[0] / 2) - (start[2] + start[0] / 2)) * eased
    return width, round(height), round(centre - width / 2), round(y)


def _advance_notch_deadline(deadline, now, interval=NOTCH_FRAME_INTERVAL):
    """Advance one or more sample slots so late frames never trigger catch-up bursts."""
    if now < deadline:
        return deadline
    missed_slots = math.floor((now - deadline) / interval) + 1
    return deadline + missed_slots * interval


class SettingsWindowApi:
    """The Settings window's only bridge: saving the history CSV, and closing itself."""

    def __init__(self, on_save_ledger_csv, on_close=None) -> None:
        self._save_ledger_csv = on_save_ledger_csv
        self._close = on_close

    def close_settings(self):
        if self._close:
            self._close()

    def save_ledger_csv(self):
        return {"ok": False, "error": "Settings window is no longer trusted."}


class WindowApi:
    def __init__(self, on_minimize, on_toggle_maximize, on_close, on_size=None, on_resize=None, on_fit=None, on_notch=None,
                 on_monitors=None, on_monitor=None, on_recenter=None, on_drag_begin=None, on_drag_end=None,
                 on_lock=None, on_get_lock=None, on_reset_actions=None,
                 on_keep_open=None, on_get_keep_open=None, on_compact_profile=None,
                 on_set_monitor_name=None, on_get_inspection_hotkey=None, on_set_inspection_hotkey=None,
                 on_queue_message=None, on_open_thread=None, on_reset_offer=None, on_reset_use=None,
                 on_reset_manage=None, on_pointer_over=None) -> None:
        self._minimize = on_minimize
        self._toggle_maximize = on_toggle_maximize
        self._close = on_close
        self._size = on_size
        self._resize = on_resize
        self._fit = on_fit
        self._notch = on_notch
        self._monitors = on_monitors
        self._monitor = on_monitor
        self._recenter = on_recenter
        self._drag_begin = on_drag_begin
        self._drag_end = on_drag_end
        self._set_widget_lock = on_lock
        self._get_widget_lock = on_get_lock
        self._open_reset_actions = on_reset_actions
        self._set_keep_open = on_keep_open
        self._get_keep_open = on_get_keep_open
        self._pointer_over = on_pointer_over
        self._is_compact_profile = on_compact_profile
        self._set_monitor_name = on_set_monitor_name
        self._get_inspection_hotkey = on_get_inspection_hotkey
        self._set_inspection_hotkey = on_set_inspection_hotkey
        self._queue_message = on_queue_message
        self._open_thread = on_open_thread
        self._reset_offer = on_reset_offer
        self._reset_use = on_reset_use
        self._reset_manage = on_reset_manage

    def reset_offer(self, provider):
        return {"ok": False, "error": "Reset call has no native receipt."}

    def reset_use(self, token):
        return {"ok": False, "error": "Reset call has no native receipt."}

    def reset_manage(self, request):
        return {"ok": False, "error": "Reset call has no native receipt."}

    def queue_message(self, thread, message):
        return {"ok": False, "error": "Queue call has no native receipt."}

    def open_thread(self, thread):
        return {"ok": False, "error": "Open call has no native receipt."}

    def open_reset_actions(self):
        return False

    def begin_drag(self, intent=None):
        if intent is None:
            return self._drag_begin() if self._drag_begin else False
        if intent != "compact-v1":
            return {"accepted": False, "generation": None}
        return self._drag_begin(intent) if self._drag_begin else {"accepted": False, "generation": None}

    def end_drag(self, generation=None, commit=None):
        if self._drag_end and generation is None and commit is None:
            return self._drag_end(True)
        if self._drag_end and type(generation) is bool and commit is None:
            return self._drag_end(generation)
        if (self._drag_end and type(generation) is int and generation > 0
                and type(commit) is bool):
            return self._drag_end(generation, commit)
        return False

    def get_monitors(self):
        return self._monitors() if self._monitors else []

    def select_monitor(self, monitor_id):
        return self._monitor(monitor_id) if self._monitor else []

    def set_monitor_name(self, monitor_id, name):
        return self._set_monitor_name(monitor_id, name) if self._set_monitor_name else []

    def get_inspection_hotkey(self):
        return self._get_inspection_hotkey() if self._get_inspection_hotkey else None

    def set_inspection_hotkey(self, choice):
        return self._set_inspection_hotkey(choice) if self._set_inspection_hotkey else None

    def recenter(self):
        return self._recenter() if self._recenter else None

    def get_widget_lock(self):
        return self._get_widget_lock() if self._get_widget_lock else {
            "locked": False, "expanded": False, "revision": 0,
            "keepOpen": False, "keepOpenRevision": 0}

    def set_widget_lock(self, locked, expanded, height=None, expected_revision=None):
        if (not isinstance(locked, bool) or not isinstance(expanded, bool)
                or (expected_revision is not None
                    and (type(expected_revision) is not int or expected_revision < 0))
                or (height is not None and self._set_widget_lock is None)):
            return self.get_widget_lock()
        if self._set_widget_lock:
            if height is None:
                if expected_revision is None:
                    return self._set_widget_lock(locked, expanded)
                return self._set_widget_lock(locked, expanded, None, expected_revision)
            try:
                if (isinstance(height, bool) or not isinstance(height, (int, float))
                        or (isinstance(height, float) and not math.isfinite(height))):
                    raise ValueError("Invalid lock height")
                if not (self._is_compact_profile and self._is_compact_profile()):
                    height = _notch_height(height)
            except (TypeError, ValueError):
                return self.get_widget_lock()
            if expected_revision is None:
                return self._set_widget_lock(locked, expanded, height)
            return self._set_widget_lock(locked, expanded, height, expected_revision)
        return self.get_widget_lock()

    def pointer_over(self):
        """Whether the cursor is over this window; None when that cannot be told."""
        return self._pointer_over() if self._pointer_over else None

    def get_keep_open(self):
        return self._get_keep_open() if self._get_keep_open else {"keepOpen": False, "keepOpenRevision": 0}

    def set_keep_open(self, keep_open, expected_revision=None):
        if (not isinstance(keep_open, bool)
                or (expected_revision is not None
                    and (type(expected_revision) is not int or expected_revision < 0))):
            return self.get_keep_open()
        if self._set_keep_open:
            return self._set_keep_open(keep_open, expected_revision)
        return self.get_keep_open()

    def set_notch(self, expanded=False, height=None, reduced_motion=False, mode=None, transition_id=None) -> None:
        if self._notch and isinstance(expanded, bool) and isinstance(reduced_motion, bool):
            if mode is not None:
                if transition_id is not None and (type(transition_id) is not int or not 0 <= transition_id <= 9007199254740991):
                    return
                try:
                    _compact_notch_dimensions(mode, height)
                except ValueError:
                    return
                if transition_id is None:
                    self._notch(expanded, height, reduced_motion, mode)
                else:
                    self._notch(expanded, height, reduced_motion, mode, transition_id)
                return
            if height is None:
                if reduced_motion:
                    self._notch(expanded, None, True)
                else:
                    self._notch(expanded)  # Preserve callbacks accepting the original single argument.
            else:
                try:
                    height = _notch_height(height)
                except ValueError:
                    return
                if reduced_motion:
                    self._notch(expanded, height, True)
                else:
                    self._notch(expanded, height)

    def minimize(self) -> None:
        self._minimize()

    def toggle_maximize(self) -> None:
        self._toggle_maximize()

    def close(self) -> None:
        self._close()

    def resize_start(self):
        return self._size() if self._size else None

    def resize(self, width, height) -> None:
        if self._resize:
            self._resize(width, height)

    def fit(self) -> None:
        if self._fit:
            self._fit()



class _ExclusiveHTTPServer(ThreadingHTTPServer):
    """The widget's server; the shared class already claims its address."""


SETTINGS_DOCK_MODES = frozenset({"dashboard", "settings"})
SETTINGS_DOCK_HEIGHT = 600
SETTINGS_LOAD_SECONDS = 8.0
SETTINGS_WINDOW_SIZE = (440, 540)
SETTINGS_BACKGROUND = "#07090e"
GWL_EXSTYLE = -20
WS_EX_APPWINDOW = 0x40000
SWP_NOZORDER, SWP_NOACTIVATE, SWP_NOOWNERZORDER = 0x4, 0x10, 0x200
RESET_ACTIONS_URL = f"http://{HTTP_HOST}:{HTTP_PORT}/reset_actions.html"


class WidgetApp:
    ui_scale = 1.0  # UI_SCALE for the compact widget, until the web view refuses to zoom

    def __init__(self, *, start_hidden: bool = False, compact_profile: bool = True,
                 recenter_on_start: bool = False, appdata_redirected: bool = False) -> None:
        self.window = None
        self.reset_actions_window = None
        self._reset_actions_token = None
        self._reset_actions_lock = threading.Lock()
        self.ui_scale = UI_SCALE if compact_profile else 1.0
        self._bridge_authority = BridgeAuthority({"/runway.html"})
        self._settings_bridge_authority = None
        self._settings_child_reservation: SettingsChildReservation | None = None
        self.start_hidden = bool(start_hidden)
        self.visible = not self.start_hidden
        self.server: ThreadingHTTPServer | None = None
        self.tray: pystray.Icon | None = None
        self.quitting = False
        self.notch_mode = True
        self.compact_profile = bool(compact_profile)
        self._compact_notch_mode = "controls" if self.compact_profile else None
        self._recenter_on_start = bool(recenter_on_start)
        self.notch_expanded = False
        self.notch_height = NOTCH_DEFAULT_HEIGHT
        self._notch_lock = threading.RLock()
        self._notch_transition = None
        self._notch_thread = None
        self.maximized = False
        self.minimized = False
        self.control = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        _claim_address(self.control)
        self.nonce_path: Path | None = product.control_nonce_path()
        self._nonce: str | None = None
        self.maintenance_exit_requested = False
        # Startup and shutdown are serialized: each startup step checks for a
        # requested shutdown and acquires its resource under this lock, and
        # quit() marks the app quitting under the same lock before releasing
        # whatever exists. A shutdown accepted mid-startup cancels the rest.
        self._lifecycle = threading.RLock()
        self._shutdown_requested = threading.Event()
        self._maintenance_thread: threading.Thread | None = None
        self._startup_install_mutex = None
        self._policy_notice_shown = False
        self._appdata_redirected = appdata_redirected
        self._webview_storage: Path | None = None
        # Reopen where the user left it: last normal bounds plus the maximized flag.
        self.window_state_path = _window_state_path()
        # A file that stays unreadable leaves this session on defaults, which must never be saved over it.
        self._window_state_unread = False
        saved_state = {}
        try:
            saved_state = json.loads((_read_window_state_bytes(self.window_state_path, attempts=20) or b"{}").decode("utf-8"))
        except (ValueError, RecursionError):
            pass
        except OSError:
            self._window_state_unread = True
        if not isinstance(saved_state, dict):
            saved_state = {}
        self.bounds: dict | None = _load_window_bounds(saved_state)
        widget_lock = _load_widget_lock(saved_state)
        self.widget_locked = widget_lock["locked"]
        self.keep_open = widget_lock.get("keep_open", False)
        self._keep_open_revision = 0
        self.notch_expanded = widget_lock["expanded"] if self.widget_locked else False
        self._widget_lock_revision = 0
        self.inspection_hotkey = _load_inspection_hotkey(saved_state)
        self._hotkey_lock = threading.RLock()
        self._hotkey_config_lock = threading.Lock()
        self._inspection_hotkey_thread = None
        self._inspection_hotkey_thread_id = None
        self._inspection_hotkey_stop_event = None
        self._inspection_hotkey_ready = threading.Event()
        self._inspection_hotkey_registered = False
        self._inspection_hotkey_status = "off" if self.inspection_hotkey == "off" else "pending"
        self._window_loaded = False
        self._inspection_pending = False
        self._notch_placement = _load_notch_placement(saved_state)
        self.selected_monitor_id = self._notch_placement.get("monitor_id")
        self._notch_manual_position = bool(self._notch_placement.get("manual"))
        self._notch_position = ((self._notch_placement["x"], self._notch_placement["y"])
                                if self._notch_manual_position else None)
        self._notch_reference_width = self._notch_placement.get("reference_width")
        if self._recenter_on_start:
            self._notch_manual_position = False
            self._notch_position = None
            self._notch_reference_width = None
        self._widget_lock_render_position = None
        self._notch_native_frames = deque(maxlen=128)
        # Last rectangle commanded for the window. Animation frames are posted
        # asynchronously, so this can differ from GetWindowRect while frames wait.
        self._notch_last_frame = None
        self._notch_placing = False
        self._notch_placement_ready = False
        self._notch_user_dragging = False
        self._notch_drag_events_registered = False
        self._notch_command_guard_until = 0.0
        self._notch_drag_before = None
        self._notch_drag_generation = 0
        self._active_compact_drag_generation = None
        self._compact_drag_deadline = None
        self._compact_drag_timer = None
        self._compact_drag_watchdog_timer = None
        self._compact_drag_start_rect = None
        self._compact_drag_target = None
        self._page_place = None
        self._page_size = (0, 0)
        self._page_box = None
        self._page_box_thread = None
        self._page_box_lock = threading.Lock()
        self._bounds_lock = threading.Lock()
        self._bounds_timer: threading.Timer | None = None
        if self._recenter_on_start:
            self._remember_notch_placement()
            with suppress(OSError):
                self._persist_widget_lock()
        # One widget-owned service is the sole state writer; Handler shares it.
        self.limit_reset = LimitResetService(
            list_candidates=reset_delivery.list_candidates,
            inspect_target=reset_delivery.inspect_target,
            queue_continue=reset_delivery.queue_continue,
        )
        Handler.reset_service = self.limit_reset
        self.resets = reset_use.ResetService(
            usage=_reset_usage, continues=self._reset_continues,
            log=self.limit_reset.record_reset_use,
            refreshed=self._show_after_reset)
        self.ledger = ledger_service.LedgerService()

    def _native_window_handle(self) -> int | None:
        """Return the Edge/WinForms host HWND once pywebview has created it."""
        native = getattr(self.window, "native", None)
        handle = getattr(native, "Handle", None)
        if handle is None:
            return None
        try:
            # WinForms exposes IntPtr; tests and some bridges expose an int.
            value = handle.ToInt64() if hasattr(handle, "ToInt64") else int(handle)
            return int(value) or None
        except (TypeError, ValueError, OverflowError):
            return None

    def _native_state(self) -> dict[str, bool] | None:
        """Read the real HWND state; None when no native window is available."""
        hwnd = self._native_window_handle()
        if hwnd is None:
            return None
        try:
            user32 = ctypes.windll.user32
            hwnd_ptr = ctypes.c_void_p(hwnd)
            return {
                "visible": bool(user32.IsWindowVisible(hwnd_ptr)),
                "minimized": bool(user32.IsIconic(hwnd_ptr)),
                "maximized": bool(user32.IsZoomed(hwnd_ptr)),
            }
        except (AttributeError, OSError, ctypes.ArgumentError):
            return None

    def sync_window_state(self, *, maximized: bool | None = None, minimized: bool | None = None) -> None:
        """Keep flags aligned with changes made outside the page buttons.

        Win+Up/Down, taskbar clicks and Aero Snap change the window without
        going through toggle_maximize/minimize. Native state wins; the hints
        are the pywebview event meaning, used when no HWND is available.
        """
        native = self._native_state()
        visible = None
        if native is not None:
            minimized = native["minimized"]
            # An iconic window reports IsZoomed False but still restores to
            # maximized, so keep the remembered flag while minimized.
            maximized = None if minimized else native["maximized"]
            visible = native["visible"] and not minimized
        elif minimized is not None:
            visible = not minimized
        if maximized is not None:
            self.maximized = maximized
        if minimized is not None:
            self.minimized = minimized
        if visible is not None:
            self.visible = visible

    def on_maximized(self, *_args) -> None:
        self._cancel_active_compact_drag()
        self._cancel_notch_transition()
        self.sync_window_state(maximized=True, minimized=False)
        self._remember(maximized=True)

    def on_minimized(self, *_args) -> None:
        self._cancel_active_compact_drag()
        self._cancel_notch_transition()
        self.sync_window_state(minimized=True)

    def on_restored(self, *_args) -> None:
        self.sync_window_state(maximized=False, minimized=False)
        self._remember(maximized=False)

    @_physical_coordinates()
    def _native_rect(self) -> tuple[int, int, int, int] | None:
        """Real window rectangle (left, top, width, height), or None without a native HWND."""
        hwnd = self._native_window_handle()
        if hwnd is None:
            return None
        try:
            rect = _Rect()
            if not ctypes.windll.user32.GetWindowRect(ctypes.c_void_p(hwnd), ctypes.byref(rect)):
                return None
            return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top
        except (AttributeError, OSError, ctypes.ArgumentError):
            return None

    def _normal_bounds_event(self) -> bool:
        """Only a normal, on-screen window's geometry is remembered.

        Restoring from minimized can briefly report the parking position
        (-32000, -32000) with the minimum size; saving that would overwrite
        the user's real size.
        """
        self.sync_window_state()
        if self.maximized or self.minimized:
            return False
        rect = self._native_rect()
        return rect is None or (rect[0] > -30000 and rect[1] > -30000)

    def on_moved(self, x, y, *_args) -> None:
        # Minimized windows report a parking position around (-32000, -32000).
        if x <= -30000 or y <= -30000 or not self._normal_bounds_event():
            return
        if self.notch_mode:
            if not self._notch_placement_ready:
                return
            rect = self._native_rect()
            position = (rect[0], rect[1]) if rect else (int(x), int(y))
            with self._notch_lock:
                now = time.monotonic()
                active_generation = self._active_compact_drag_generation
                if (active_generation is not None and self._compact_drag_deadline is not None
                        and now >= self._compact_drag_deadline):
                    self._finish_compact_drag(active_generation, False)
                    rect = self._native_rect()
                    position = (rect[0], rect[1]) if rect else (int(x), int(y))
                    now = time.monotonic()
                while self._notch_native_frames and now-self._notch_native_frames[0][4] > NOTCH_EVENT_GUARD_SECONDS:
                    self._notch_native_frames.popleft()
                programmatic = (not self._notch_user_dragging and (
                    self._notch_placing or self._notch_transition is not None
                    or any(frame[2:4] == position for frame in self._notch_native_frames)))
                if (self.compact_profile and self._active_compact_drag_generation is not None
                        and self._notch_user_dragging and self._compact_drag_deadline is not None
                        and now < self._compact_drag_deadline and rect and rect[2] > 0):
                    if self.widget_locked:
                        self._widget_lock_render_position = position
                    return
                if self.widget_locked:
                    if programmatic:
                        return
                    if (self._widget_lock_render_position is not None
                            and position != self._widget_lock_render_position):
                        self._apply_notch_bounds(animate=False)
                    return
                # A moved callback is geometry telemetry, not evidence of a
                # drag. WinForms can round/coalesce a programmatic resize and
                # deliver its callback after a newer frame was already read.
                if self._notch_drag_events_registered and not self._notch_user_dragging:
                    return
                if programmatic or (not self._notch_user_dragging
                                    and now <= self._notch_command_guard_until):
                    return
                self._cancel_notch_transition()
                self._notch_manual_position = True
                self._notch_position = position
                self._notch_reference_width = rect[2] if rect and rect[2] > 0 else None
                # Dragging onto another monitor follows that monitor on restart.
                for monitor in _monitor_descriptors():
                    left, top, right, bottom = monitor["area"]
                    if left <= position[0] < right and top <= position[1] < bottom:
                        self.selected_monitor_id = monitor["id"]
                        break
                self._remember_notch_placement()
            return
        self._remember_geometry(x=int(x), y=int(y))

    def on_bounds_resized(self, width, height, *_args) -> None:
        if self.notch_mode:
            return
        if width < 100 or height < 100 or not self._normal_bounds_event():
            return
        self._remember_geometry(width=int(width), height=int(height))

    def _remember_geometry(self, **event_values) -> None:
        """Prefer the real window rectangle over pywebview's DPI-converted event values.

        pywebview converts with the DPI it reads for the window at that moment; on
        mixed-DPI setups those logical values do not round-trip, so a relaunch drifted.
        """
        rect = self._native_rect()
        if rect is not None and rect[2] >= 100 and rect[3] >= 100:
            self._remember(x=rect[0], y=rect[1], width=rect[2], height=rect[3])
        else:
            self._remember(**event_values)

    def _remember(self, **changes) -> None:
        if getattr(self, "notch_mode", False):
            return  # Hover geometry must never replace the legacy saved rectangle.
        with self._bounds_lock:
            current = dict(self.bounds or {})
            if not current and self.window is not None:
                with suppress(Exception):
                    current = {"x": int(self.window.x), "y": int(self.window.y),
                               "width": int(self.window.width), "height": int(self.window.height), "maximized": False}
            if not current and not {"x", "y", "width", "height"} <= set(changes):
                current = {}
            current.update(changes)
            if not {"x", "y", "width", "height"} <= set(current):
                self.bounds = current or None
                return
            current.setdefault("maximized", False)
            if current == self.bounds:
                return
            self.bounds = current
            if self._bounds_timer:
                self._bounds_timer.cancel()
            # Moves and resizes fire continuously while dragging; write once they settle.
            self._bounds_timer = threading.Timer(BOUNDS_SAVE_DELAY_SECONDS, self.save_bounds)
            self._bounds_timer.daemon = True
            self._bounds_timer.start()

    def save_bounds(self) -> None:
        with self._bounds_lock:
            if self._bounds_timer:
                self._bounds_timer.cancel()
                self._bounds_timer = None
            bounds = dict(self.bounds or {})
            if self._notch_placement:
                bounds["notch"] = dict(self._notch_placement)
        if {"x", "y", "width", "height"} <= set(bounds) or "notch" in bounds:
            with suppress(OSError):
                self._save_session_state(bounds)

    def _save_session_state(self, state: dict) -> None:
        """Save placement and lock values together, unless they grew from defaults of an unreadable file."""
        if self._window_state_unread:
            raise OSError("saved window state could not be read at startup")
        _save_window_bounds(self.window_state_path, state)

    def initial_bounds(self) -> tuple[int, int, int, int]:
        """Logical creation bounds; the exact physical rectangle is applied once the window loads."""
        if getattr(self, "notch_mode", False):
            scale = _system_scale()
            # Start with the collapsed rail so persisted expansion can wait for
            # the first painted page and its measured content height.
            width, height, x, y = self._notch_target(expanded=False)
            return tuple(round(value / scale) for value in (width, height, x, y))
        scale = _system_scale()
        logical = self.bounds and {key: round(self.bounds[key] / scale) for key in ("x", "y", "width", "height")}
        restored = _restorable_bounds(logical, _monitor_work_areas())
        return restored or _opening_bounds(_work_area())

    @_physical_coordinates()
    def _place(self, width: int, height: int, x: int, y: int, *, asynchronous=False) -> bool:
        """Set the exact native rectangle; False when no native window is available."""
        hwnd = self._native_window_handle()
        if hwnd is None:
            return False
        try:
            # SWP_NOZORDER | SWP_NOACTIVATE: keep the topmost widget where it is in z-order.
            # Background animation posts to the GUI thread rather than waiting
            # synchronously for that thread to dispatch native resize messages.
            flags = 0x0004 | 0x0010 | (0x4000 if asynchronous else 0)
            if self.notch_mode:
                self._record_notch_frame((int(width), int(height), int(x), int(y)))
            return bool(ctypes.windll.user32.SetWindowPos(ctypes.c_void_p(hwnd), None, int(x), int(y), int(width), int(height), flags))
        except (AttributeError, OSError, ctypes.ArgumentError):
            return False

    def restore_saved_placement(self, *_args) -> None:
        """Once the native window exists, put it exactly where it was left."""
        if getattr(self, "notch_mode", False):
            self._register_notch_drag_events()
            self._apply_notch_bounds(animate=False, expanded=False)
            if self.widget_locked and not self._notch_manual_position:
                self._capture_widget_lock_anchor()
                with suppress(OSError):
                    self._persist_widget_lock()
                self._apply_notch_bounds(animate=False, expanded=False)
            self._notch_placement_ready = True
            self._notify_widget_lock()
            return
        if not self.bounds or not self.window:
            return
        # Saved bounds are physical pixels, so they are fitted to physical work areas.
        target = _restorable_bounds(self.bounds, _monitor_work_areas(physical=True))
        if target is not None:
            self._place(*target)
        if self.bounds.get("maximized"):
            with suppress(Exception):
                self.window.maximize()
                self.maximized = True

    restore_maximized_state = restore_saved_placement

    def _register_notch_drag_events(self):
        """WinForms raises ResizeBegin/End for the native move/size modal loop."""
        native = getattr(self.window, "native", None)
        if native is None or self._notch_drag_events_registered:
            return
        try:
            native.ResizeBegin += self._on_notch_drag_begin
            native.ResizeEnd += self._on_notch_drag_end
            self._notch_drag_events_registered = True
        except (AttributeError, TypeError):
            pass

    def _primary_button_down(self):
        try:
            return bool(ctypes.windll.user32.GetAsyncKeyState(0x01) & 0x8000)
        except (AttributeError, OSError, ctypes.ArgumentError):
            return None

    @_physical_coordinates()
    def _cursor_position(self) -> tuple[int, int] | None:
        try:
            point = (ctypes.c_long * 2)()
            if not ctypes.windll.user32.GetCursorPos(ctypes.byref(point)):
                return None
            return point[0], point[1]
        except (AttributeError, OSError, ctypes.ArgumentError):
            return None

    @_physical_coordinates()
    def pointer_over(self) -> bool | None:
        """Whether the cursor is over the window. The browser sometimes misses the pointer leaving a window
        that is changing size, so the page asks while it believes it is hovered. None when unknown."""
        if not self.visible or self.minimized:
            return False
        cursor, rect = self._cursor_position(), self._native_rect()
        if cursor is None or rect is None:
            return None
        left, top, width, height = rect
        return left <= cursor[0] < left + width and top <= cursor[1] < top + height

    @_physical_coordinates()
    def _move_window(self, x, y) -> bool:
        """Move without resizing. Posted, so the GUI thread is never waited on under our lock."""
        hwnd = self._native_window_handle()
        if hwnd is None:
            return False
        try:
            # SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_ASYNCWINDOWPOS
            return bool(ctypes.windll.user32.SetWindowPos(
                ctypes.c_void_p(hwnd), None, int(x), int(y), 0, 0, 0x0001 | 0x0004 | 0x0010 | 0x4000))
        except (AttributeError, OSError, ctypes.ArgumentError):
            return False

    def _follow_compact_drag(self, generation, origin, start_rect):
        """Keep the window under the cursor while this drag owns it.

        The page only says a drag began; the host reads the cursor itself, so no
        page-supplied coordinates are ever trusted (pywebview's own move message
        is refused by the bridge).
        """
        while True:
            with self._notch_lock:
                if generation != self._active_compact_drag_generation or self.quitting:
                    return
                if self._primary_button_down() is False:
                    return  # The release watchdog or the page's mouseup finishes the drag.
                cursor = self._cursor_position()
                if cursor is not None:
                    dx, dy = cursor[0]-origin[0], cursor[1]-origin[1]
                    target = (start_rect[0]+dx, start_rect[1]+dy)
                    if ((self._compact_drag_target is not None
                         or max(abs(dx), abs(dy)) >= COMPACT_DRAG_THRESHOLD)
                            and target != self._compact_drag_target
                            and self._move_window(*target)):
                        self._compact_drag_target = target
            time.sleep(COMPACT_DRAG_FOLLOW_SECONDS)

    def _schedule_compact_drag_watchdog(self, generation):
        if (generation != self._active_compact_drag_generation
                or self._compact_drag_deadline is None):
            return
        timer = threading.Timer(COMPACT_DRAG_WATCHDOG_SECONDS,
                                self._watch_compact_drag_release, args=(generation,))
        timer.daemon = True
        self._compact_drag_watchdog_timer = timer
        timer.start()

    def _watch_compact_drag_release(self, generation):
        with self._notch_lock:
            if (generation != self._active_compact_drag_generation
                    or not self._notch_user_dragging):
                return
            if (self._compact_drag_deadline is None
                    or time.monotonic() >= self._compact_drag_deadline):
                self._finish_compact_drag(generation, False)
                return
            normal = self._normal_bounds_event()
            rect = self._native_rect()
            if (not self.window or not self.visible or self.minimized or self.maximized
                    or self.quitting or not normal or rect is None
                    or rect[0] <= -30000 or rect[1] <= -30000 or rect[2] <= 0):
                self._finish_compact_drag(generation, False)
                return
            button_down = self._primary_button_down()
            if button_down is False:
                self._finish_compact_drag(generation, True, button_up_confirmed=True)
                return
            if generation == self._active_compact_drag_generation:
                self._schedule_compact_drag_watchdog(generation)

    def _arm_notch_drag(self, generation=None, start_rect=None):
        if self._notch_user_dragging:
            return False
        self._cancel_notch_transition()
        self._notch_drag_before = (self._notch_manual_position, self._notch_position,
                                   self._notch_reference_width, self.selected_monitor_id)
        self._notch_user_dragging = True
        self._notch_native_frames.clear()
        if generation is not None:
            self._compact_drag_start_rect = start_rect or self._native_rect()
            self._active_compact_drag_generation = generation
            self._compact_drag_deadline = time.monotonic() + COMPACT_DRAG_LEASE_SECONDS
            timer = threading.Timer(COMPACT_DRAG_LEASE_SECONDS,
                                    self._expire_compact_drag, args=(generation,))
            timer.daemon = True
            self._compact_drag_timer = timer
            timer.start()
            self._schedule_compact_drag_watchdog(generation)
            origin = self._cursor_position()
            if origin is not None and self._compact_drag_start_rect is not None:
                threading.Thread(target=self._follow_compact_drag, daemon=True, name="widget-drag",
                                 args=(generation, origin, self._compact_drag_start_rect)).start()
        return True

    def _restore_drag_before(self):
        if self._notch_drag_before is not None:
            (self._notch_manual_position, self._notch_position,
             self._notch_reference_width, self.selected_monitor_id) = self._notch_drag_before
            self._remember_notch_placement()

    def _finish_compact_drag(self, generation, moved, *, button_up_confirmed=False):
        with self._notch_lock:
            if (type(generation) is not int or generation != self._active_compact_drag_generation
                    or not self._notch_user_dragging):
                return False
            if (self._compact_drag_deadline is None
                    or time.monotonic() >= self._compact_drag_deadline):
                moved = False
            if moved:
                normal = self._normal_bounds_event()
                rect = self._native_rect()
                if (not self.window or not self.visible or self.minimized or self.maximized
                        or self.quitting or not normal or rect is None
                        or rect[0] <= -30000 or rect[1] <= -30000 or rect[2] <= 0):
                    moved = False
            else:
                rect = None
            if moved and not button_up_confirmed and self._primary_button_down() is not False:
                return True
            if moved and self._compact_drag_target is not None:
                # The last move may still be queued on the GUI thread.
                rect = (*self._compact_drag_target, rect[2], rect[3])
            if moved and rect == self._compact_drag_start_rect:
                moved = False
            if moved:
                self._notch_manual_position = True
                self._notch_position = (rect[0], rect[1])
                self._notch_reference_width = rect[2]
                for monitor in _monitor_descriptors():
                    left, top, right, bottom = monitor["area"]
                    if left <= rect[0] < right and top <= rect[1] < bottom:
                        self.selected_monitor_id = monitor["id"]
                        break
                self._remember_notch_placement()
                self.save_bounds()
            else:
                self._restore_drag_before()
                self.save_bounds()
            timer = self._compact_drag_timer
            watchdog = self._compact_drag_watchdog_timer
            self._compact_drag_timer = None
            self._compact_drag_watchdog_timer = None
            self._active_compact_drag_generation = None
            self._compact_drag_deadline = None
            self._compact_drag_start_rect = None
            followed = self._compact_drag_target is not None
            self._compact_drag_target = None
            self._notch_user_dragging = False
            self._notch_drag_before = None
            if timer is not None:
                timer.cancel()
            if watchdog is not None:
                watchdog.cancel()
            if (self.window and self.visible and not self.minimized and not self.quitting):
                self._apply_notch_bounds(animate=False)
                if followed and self._notch_last_frame is not None:
                    # Queue the final placement behind any drag move still waiting on the GUI thread.
                    self._place(*self._notch_last_frame, asynchronous=True)
            return True

    def _expire_compact_drag(self, generation):
        self._finish_compact_drag(generation, False)

    def _cancel_active_compact_drag(self):
        generation = self._active_compact_drag_generation
        if generation is not None:
            return self._finish_compact_drag(generation, False)
        return False

    def _on_notch_drag_begin(self, *_args):
        with self._notch_lock:
            if self._notch_user_dragging:
                # The explicit bridge token owns compact drags. ResizeBegin
                # only confirms an already armed gesture; it cannot authorize one.
                return True
            if self.compact_profile:
                return False  # Compact gestures must be armed by the explicit bridge call.
            if self.widget_locked:
                self._apply_notch_bounds(animate=False)
                return False
            self.sync_window_state()
            if not self.window or self.quitting or not self.visible or self.minimized:
                return False
            return self._arm_notch_drag()

    def _on_notch_drag_end(self, *_args):
        with self._notch_lock:
            if self.compact_profile:
                # Compact native ResizeEnd is untagged; the tokenized bridge end
                # or its generation-owned watchdog is authoritative.
                return
            self._finish_notch_drag(True)

    def _finish_notch_drag(self, moved):
        with self._notch_lock:
            if self.widget_locked or self._active_compact_drag_generation is not None or not self._notch_user_dragging:
                return False
            rect = self._native_rect()
            if moved and rect is not None:
                self.on_moved(rect[0], rect[1])
            elif not moved:
                self._restore_drag_before()
            self._notch_user_dragging = False
            self._notch_drag_before = None
            return True

    def begin_drag(self, intent=None):
        rejected = {"accepted": False, "generation": None}
        if intent is not None and intent != "compact-v1":
            return rejected
        with self._notch_lock:
            self.sync_window_state()
            if (not self.window or not self.notch_mode or self.quitting
                    or not self.visible or self.minimized):
                return rejected if intent is not None else False
            if intent is None:
                if self.widget_locked or self._notch_user_dragging:
                    return False
                if self.compact_profile:
                    if not self._notch_placement_ready or not self._normal_bounds_event():
                        return False
                    return self._arm_notch_drag()
                return bool(self._on_notch_drag_begin())
            start_rect = self._native_rect()
            if (self.widget_locked or not self.compact_profile
                    or not self._notch_placement_ready or self.maximized
                    or not self._primary_button_down() or start_rect is None
                    or start_rect[0] <= -30000 or start_rect[1] <= -30000 or start_rect[2] <= 0
                    or not self._normal_bounds_event()):
                return rejected
            if self._active_compact_drag_generation is not None:
                if (self._notch_user_dragging and self._compact_drag_deadline is not None
                        and time.monotonic() < self._compact_drag_deadline):
                    return rejected
                self._cancel_active_compact_drag()
            if self._notch_user_dragging:
                return rejected
            self._notch_drag_generation += 1
            generation = self._notch_drag_generation
            if not self._arm_notch_drag(generation, start_rect):
                return rejected
            return {"accepted": True, "generation": generation}

    def end_drag(self, generation=None, commit=None):
        if generation is None and commit is None:
            generation, commit = True, None
        if type(generation) is bool and commit is None:
            legacy_moved = generation
        elif type(generation) is int and generation > 0 and type(commit) is bool:
            return self._finish_compact_drag(generation, commit)
        else:
            return False
        with self._notch_lock:
            if self._active_compact_drag_generation is not None:
                return False
            ended = self._finish_notch_drag(legacy_moved)
            if ended and not legacy_moved and self.window and self.visible and not self.minimized:
                self._apply_notch_bounds(animate=False)
            return ended

    def _record_notch_frame(self, frame):
        now = time.monotonic()
        self._notch_last_frame = tuple(frame[:4])
        self._notch_native_frames.append((*frame, now))
        self._notch_command_guard_until = now + NOTCH_EVENT_GUARD_SECONDS

    def _set_native_background_fallback(self, *_args) -> None:
        """Color the opaque WinForms host behind transparent WebView2 content."""
        window = self.window
        native = getattr(window, "native", None) if window else None
        if native is None or not all(
            hasattr(native, name) for name in ("BackColor", "Opacity", "TransparencyKey")
        ):
            return
        try:
            # Only touch hosts exposing the complete WinForms transparency surface.
            host_color = native.BackColor
            opacity = float(native.Opacity)
            transparency_key = native.TransparencyKey
            configured_color = window.background_color
            if opacity < 1.0 or int(host_color.A) < 255 or not transparency_key.IsEmpty:
                return
            from System.Drawing import ColorTranslator

            native.BackColor = ColorTranslator.FromHtml(configured_color)
        except Exception:
            logging.getLogger(__name__).warning(
                "Could not set the native background fallback; leaving the host unchanged",
                exc_info=True,
            )

    def _see_through_main_window(self, *_args) -> None:
        # Windows compact widget only; anywhere else the page keeps its solid look.
        if self.notch_mode and self.compact_profile and os.name == "nt":
            self._see_through = _enable_see_through(self.window, self._native_window_handle())

    def _mark_see_through(self, *_args) -> None:
        if getattr(self, "_see_through", False):
            try:
                self.window.evaluate_js("document.body.classList.add('see-through')")
            except Exception:
                logging.getLogger(__name__).warning("Could not show the see-through look", exc_info=True)

    def apply_native_window_region(self, *_args) -> None:
        """Round the native window itself with no outline around it.

        pywebview's WinForms "transparent" host still paints its full rectangle,
        and a GDI window region does not clip WebView2's composited content, so
        a gray box showed around the rounded page. On Windows 11 the compositor
        rounds (and clips) the window and draws no border; older Windows falls
        back to a window region. SetWindowRgn owns a region only on success.
        """
        hwnd = self._native_window_handle()
        if hwnd is None:
            return
        try:
            user32 = ctypes.windll.user32
            gdi32 = ctypes.windll.gdi32
            dwmapi = getattr(ctypes.windll, "dwmapi", None)
            hwnd_ptr = ctypes.c_void_p(hwnd)
            if getattr(self, "_see_through", False):
                # Rounding brings a shadow and clipping around a rectangle that is not drawn.
                user32.SetWindowRgn(hwnd_ptr, None, True)
                _set_dwm_attribute(dwmapi, hwnd_ptr, DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_DONOTROUND)
                _set_dwm_attribute(dwmapi, hwnd_ptr, DWMWA_BORDER_COLOR, DWMWA_COLOR_NONE)
                _clear_backdrop(hwnd)
                return
            # IsZoomed reflects native title-bar/double-click maximization too.
            is_maximized = bool(user32.IsZoomed(hwnd_ptr))
            if is_maximized:
                # A clipped maximized HWND can leave visible desktop slivers.
                user32.SetWindowRgn(hwnd_ptr, None, True)
                _set_dwm_attribute(dwmapi, hwnd_ptr, DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_DONOTROUND)
                return
            if _set_dwm_attribute(dwmapi, hwnd_ptr, DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND):
                # A window region disables compositor rounding; remove any earlier one.
                user32.SetWindowRgn(hwnd_ptr, None, True)
                _set_dwm_attribute(dwmapi, hwnd_ptr, DWMWA_BORDER_COLOR, DWMWA_COLOR_NONE)
                return
            rect = _Rect()
            if not user32.GetClientRect(hwnd_ptr, ctypes.byref(rect)):
                return
            width = rect.right - rect.left
            height = rect.bottom - rect.top
            if width <= 0 or height <= 0:
                return
            # Match the CSS radius on high-DPI displays.
            dpi = user32.GetDpiForWindow(hwnd_ptr) or 96
            diameter = max(1, round(WINDOW_CORNER_RADIUS * 2 * dpi / 96))
            region = gdi32.CreateRoundRectRgn(0, 0, width + 1, height + 1, diameter, diameter)
            if not region:
                return
            region_value = region.value if isinstance(region, ctypes.c_void_p) else region
            if not user32.SetWindowRgn(hwnd_ptr, ctypes.c_void_p(region_value), True):
                # Windows owns the region after a successful SetWindowRgn only.
                gdi32.DeleteObject(ctypes.c_void_p(region_value))
        except (AttributeError, OSError, ctypes.ArgumentError):
            # Keep the widget functional on non-Windows or unusual webview hosts.
            return

    @staticmethod
    def notify_existing() -> bool:
        """Focus a running Branchglance, but only after it proves who it is.

        The listener must prove it holds this session's control nonce (see
        :func:`control_command`); self-reported identity fields are not enough,
        and an unverified listener is never sent the nonce or a command.
        """
        return control_command("show") == "ok"

    def start_http(self) -> bool:
        """Bind the UI server, retrying briefly. Failure is reported, never swallowed."""
        self.server = None
        for attempt in range(max(1, BIND_RETRY_ATTEMPTS)):
            try:
                self.server = _ExclusiveHTTPServer((HTTP_HOST, HTTP_PORT), Handler)
                break
            except OSError:
                if attempt + 1 < BIND_RETRY_ATTEMPTS:
                    time.sleep(BIND_RETRY_DELAY)
        if self.server is None:
            return False
        from .claude_hook import start_event_retention
        start_event_retention()
        from . import claude_usage_api
        claude_usage_api.REFRESHER.start()
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        # The first transcript scan is the slow cold path; build it before the page asks.
        threading.Thread(target=_warm_snapshot, name="token-snapshot-warmup", daemon=True).start()
        return True

    def _write_control_nonce(self) -> None:
        nonce = secrets.token_hex(32)
        path = self.nonce_path
        if path is None:
            self._nonce = nonce
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + f".{os.getpid()}.tmp")
        temporary.write_text(nonce, encoding="ascii")
        os.replace(temporary, path)
        self._nonce = nonce

    def _remove_control_nonce(self) -> None:
        # Only the instance that wrote the nonce may remove it; a loser of the
        # control-port race must never delete the winner's file.
        written, self._nonce = self._nonce, None
        if written is not None and self.nonce_path is not None:
            with suppress(OSError):
                self.nonce_path.unlink()

    def handle_control_command(self, line: str) -> str:
        """Answer an unauthenticated one-line request. Only read-only identity is served this way."""
        if line.split() == ["identity"]:
            return json.dumps(product.identity(), separators=(",", ":"))
        return "error"

    def _request_maintenance_exit(self) -> None:
        # Cancel any remaining startup work synchronously, then quit on a thread
        # (quit waits for an in-progress startup step and releases what it made).
        thread = threading.Thread(target=self.quit, name="maintenance-exit", daemon=True)
        self._maintenance_thread = thread
        thread.start()
        self.maintenance_exit_requested = True
        self._shutdown_requested.set()

    def _execute_control(self, command: str) -> None:
        if command == "show":
            self.show()
        elif command == "maintenance-exit":
            self._request_maintenance_exit()

    def serve_control_connection(self, connection: socket.socket) -> None:
        """One exchange per connection: identity, or hello + authenticated command."""
        reader = _LineReader(connection, CONTROL_LINE_LIMIT)
        first = reader.line()
        if not first:
            return
        parts = first.split()
        if len(parts) != 2 or parts[0] != "hello":
            connection.sendall(self.handle_control_command(first).encode("utf-8") + b"\n")
            return
        client_challenge, nonce = parts[1], self._nonce
        if not product.valid_challenge(client_challenge) or not nonce:
            connection.sendall(b"denied\n")
            return
        server_challenge = product.new_challenge()
        hello = dict(product.identity(), protocol=product.CONTROL_PROTOCOL, challenge=server_challenge,
                     proof=product.control_mac(nonce, "server", client_challenge, server_challenge))
        connection.sendall(json.dumps(hello, separators=(",", ":")).encode("utf-8") + b"\n")
        second = reader.line()
        parts = second.split() if second else []
        if len(parts) != 2 or parts[0] not in product.CONTROL_COMMANDS:
            connection.sendall(b"error\n")
            return
        who = product.identity()
        health_parts = (str(who["pid"]), who["build"], who["stateRoot"])
        signed_parts = (parts[0], *health_parts) if parts[0] == "health" else (parts[0],)
        expected = product.control_mac(nonce, "client", client_challenge, server_challenge, *signed_parts)
        if self._nonce != nonce or not product.control_mac_matches(expected, parts[1]):
            connection.sendall(b"denied\n")
            return
        if parts[0] == "health":
            proof = product.control_mac(nonce, "server", client_challenge, server_challenge, "health", *health_parts)
            response = {"identity": who, "proof": proof}
            connection.sendall(json.dumps(response, separators=(",", ":")).encode("utf-8") + b"\n")
            return
        if parts[0] == "maintenance-exit":
            connection.sendall(b"ok\n")
            self._request_maintenance_exit()
            return
        self._execute_control(parts[0])
        connection.sendall(b"ok\n")

    def start_control(self) -> None:
        for attempt in range(max(1, BIND_RETRY_ATTEMPTS)):
            try:
                self.control.bind((HTTP_HOST, CONTROL_PORT))
                break
            except OSError:
                if attempt + 1 >= BIND_RETRY_ATTEMPTS:
                    raise
                with suppress(OSError):
                    self.control.close()
                self.control = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                _claim_address(self.control)
                time.sleep(BIND_RETRY_DELAY)
        self.control.listen(2)
        self._write_control_nonce()

        slots = threading.BoundedSemaphore(8)

        def serve(connection: socket.socket) -> None:
            try:
                with connection:
                    # A silent client only ever stalls its own handler thread.
                    connection.settimeout(1.0)
                    self.serve_control_connection(connection)
            except OSError:
                pass
            finally:
                slots.release()

        def listen() -> None:
            while True:
                try:
                    connection, _ = self.control.accept()
                except OSError:
                    # A client resetting before accept must not kill the
                    # listener; only a closed socket (quit) ends it.
                    if self.quitting or self.control.fileno() == -1:
                        return
                    continue
                if not slots.acquire(blocking=False):
                    connection.close()
                    continue
                threading.Thread(target=serve, args=(connection,), name="control-client", daemon=True).start()

        threading.Thread(target=listen, daemon=True).start()

    def _inspection_hotkey_loop(self, choice: str, stop_event: threading.Event) -> None:
        registered = False
        user32 = None
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            user32.PeekMessageW.argtypes = [ctypes.POINTER(_WinMessage), ctypes.c_void_p,
                                            ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32]
            user32.PeekMessageW.restype = ctypes.c_int
            user32.RegisterHotKey.argtypes = [ctypes.c_void_p, ctypes.c_int,
                                              ctypes.c_uint32, ctypes.c_uint32]
            user32.RegisterHotKey.restype = ctypes.c_int
            user32.UnregisterHotKey.argtypes = [ctypes.c_void_p, ctypes.c_int]
            user32.UnregisterHotKey.restype = ctypes.c_int
            user32.GetMessageW.argtypes = [ctypes.POINTER(_WinMessage), ctypes.c_void_p,
                                           ctypes.c_uint32, ctypes.c_uint32]
            user32.GetMessageW.restype = ctypes.c_int
            kernel32.GetCurrentThreadId.restype = ctypes.c_uint32
            thread_id = int(kernel32.GetCurrentThreadId())
            message = _WinMessage()
            user32.PeekMessageW(ctypes.byref(message), None, 0, 0, PM_NOREMOVE)
            with self._hotkey_lock:
                self._inspection_hotkey_thread_id = thread_id
            if stop_event.is_set() or choice == "off":
                return
            modifiers = MOD_CONTROL | (MOD_SHIFT if choice == "ctrl_shift_t" else MOD_ALT) | MOD_NOREPEAT
            registered = bool(user32.RegisterHotKey(None, INSPECTION_HOTKEY_ID, modifiers, VK_T))
            with self._hotkey_lock:
                self._inspection_hotkey_registered = registered
                self._inspection_hotkey_status = "registered" if registered else "unavailable"
            self._inspection_hotkey_ready.set()
            if not registered:
                logging.getLogger(__name__).warning(
                    "Global inspection shortcut registration failed (Windows error %s)", ctypes.get_last_error())
                return
            while not stop_event.is_set():
                result = user32.GetMessageW(ctypes.byref(message), None, 0, 0)
                if result <= 0:
                    break
                if message.message == WM_HOTKEY and message.wparam == INSPECTION_HOTKEY_ID:
                    self._request_current_chat_inspection()
        except (AttributeError, OSError, ctypes.ArgumentError) as exc:
            with self._hotkey_lock:
                self._inspection_hotkey_registered = False
                self._inspection_hotkey_status = "unavailable"
            logging.getLogger(__name__).warning("Global inspection shortcut unavailable (%s)", type(exc).__name__)
        finally:
            if registered and user32 is not None:
                with suppress(AttributeError, OSError, ctypes.ArgumentError):
                    user32.UnregisterHotKey(None, INSPECTION_HOTKEY_ID)
            with self._hotkey_lock:
                self._inspection_hotkey_registered = False
                self._inspection_hotkey_thread_id = None
                self._inspection_hotkey_ready.set()
                if stop_event.is_set() or self.quitting:
                    if self._inspection_hotkey_status == "registered":
                        self._inspection_hotkey_status = "pending"
                elif self._inspection_hotkey_status != "unavailable":
                    self._inspection_hotkey_status = "unavailable"

    def _start_inspection_hotkey(self, wait_seconds: float = 1.0) -> str:
        with self._hotkey_lock:
            if self.inspection_hotkey == "off":
                self._inspection_hotkey_status = "off"
                return "off"
            if not self._window_loaded:
                self._inspection_hotkey_status = "pending"
                return "pending"
            if self._inspection_hotkey_thread and self._inspection_hotkey_thread.is_alive():
                return self._inspection_hotkey_status
            stop_event = threading.Event()
            self._inspection_hotkey_stop_event = stop_event
            self._inspection_hotkey_ready.clear()
            self._inspection_hotkey_status = "pending"
            thread = threading.Thread(target=self._inspection_hotkey_loop,
                                      args=(self.inspection_hotkey, stop_event),
                                      name="token-inspection-hotkey", daemon=True)
            self._inspection_hotkey_thread = thread
            thread.start()
        self._inspection_hotkey_ready.wait(timeout=max(0.0, wait_seconds))
        return self._inspection_hotkey_status

    def _stop_inspection_hotkey(self) -> bool:
        with self._hotkey_lock:
            thread = self._inspection_hotkey_thread
            stop_event = self._inspection_hotkey_stop_event
            thread_id = self._inspection_hotkey_thread_id
            ready = self._inspection_hotkey_ready
        if not thread:
            return True
        if stop_event:
            stop_event.set()
        if thread.is_alive():
            if thread_id is None:
                ready.wait(timeout=0.5)
                with self._hotkey_lock:
                    thread_id = self._inspection_hotkey_thread_id
            if thread_id is not None:
                try:
                    user32 = ctypes.WinDLL("user32", use_last_error=True)
                    post = user32.PostThreadMessageW
                    post.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_size_t, ctypes.c_ssize_t]
                    post.restype = ctypes.c_int
                    post(thread_id, WM_QUIT, 0, 0)
                except (AttributeError, OSError, ctypes.ArgumentError):
                    pass
            thread.join(timeout=INSPECTION_HOTKEY_STOP_SECONDS)
        stopped = not thread.is_alive()
        if stopped:
            with self._hotkey_lock:
                if self._inspection_hotkey_thread is thread:
                    self._inspection_hotkey_thread = None
                    self._inspection_hotkey_thread_id = None
                    self._inspection_hotkey_registered = False
        return stopped

    def set_inspection_hotkey(self, choice: str) -> dict:
        if choice not in INSPECTION_HOTKEYS:
            return {"ok": False, "status": "invalid"}
        with self._hotkey_config_lock:
            if choice == self.inspection_hotkey and (
                    (choice == "off" and self._inspection_hotkey_status == "off")
                    or (choice != "off" and self._inspection_hotkey_status == "registered")):
                return {"ok": True, "choice": choice, "status": self._inspection_hotkey_status}
            if not self._stop_inspection_hotkey():
                return {"ok": False, "choice": self.inspection_hotkey, "status": "stopping"}
            try:
                _save_window_bounds(self.window_state_path, {"inspection_hotkey": choice})
            except OSError:
                self._start_inspection_hotkey()  # keep the shortcut that was working
                return {"ok": False, "choice": self.inspection_hotkey, "status": "save_failed"}
            self.inspection_hotkey = choice
            if choice == "off":
                self._inspection_hotkey_status = "off"
                return {"ok": True, "choice": choice, "status": "off"}
            status = self._start_inspection_hotkey()
            return {"ok": status == "registered", "choice": choice, "status": status}

    def get_inspection_hotkey(self) -> dict:
        return {"choice": self.inspection_hotkey, "status": self._inspection_hotkey_status}

    def _inspection_hotkey_menu_item(self, choice: str, label: str):
        def text(_item):
            if choice == self.inspection_hotkey and choice != "off" and self._inspection_hotkey_status == "unavailable":
                return label + " (not registered)"
            return label

        def checked(_item):
            return choice == self.inspection_hotkey and (
                choice == "off" or self._inspection_hotkey_status == "registered")

        return pystray.MenuItem(text, lambda _icon, _item: self.set_inspection_hotkey(choice),
                                checked=checked, radio=True)

    def _request_current_chat_inspection(self) -> None:
        window = self.window
        if window is None:
            self._inspection_pending = True
            return
        if self.minimized:
            with suppress(Exception):
                window.restore()
            self.minimized = False
        self.visible = True
        with suppress(Exception):
            window.show()
        if not self._window_loaded:
            self._inspection_pending = True
            return
        self._inspection_pending = False
        with suppress(Exception):
            window.evaluate_js("window.tokenTrackerInspect && window.tokenTrackerInspect()")

    def _mark_window_loaded(self, *_args) -> None:
        self._window_loaded = True
        self._start_inspection_hotkey(wait_seconds=0)
        if self._inspection_pending:
            self._request_current_chat_inspection()

    def claim_instance(self) -> bool:
        """Own the control port, or hand off to the instance that already does."""
        try:
            self.start_control()
            return True
        except OSError as exc:
            # Another process holds the control port. The single-instance mutex
            # makes a second Branchglance unlikely here, so surface the owner
            # instead of crashing with a bind traceback.
            with suppress(OSError):
                self.control.close()
            self._remove_control_nonce()
            if not self.notify_existing():
                show_message(product.PRODUCT, "Branchglance could not start because its control port "
                             f"({CONTROL_PORT}) is in use by another program. If another Branchglance instance "
                             f"is running, quit it from its tray icon and start Branchglance again.\n\n{exc}")
            return False

    @staticmethod
    def icon_image() -> Image.Image:
        with Image.open(product.brand_icon_path()) as source:
            return source.convert("RGBA").resize((64, 64), Image.Resampling.LANCZOS)

    def show(self, *_args) -> None:
        if not self.window:
            return
        self.sync_window_state()
        self._cancel_notch_transition()
        # Going straight back to maximized avoids restore() flashing the
        # normal bounds (and firing restored/maximized events) first.
        with suppress(Exception):
            if self.maximized:
                self.window.maximize()
            else:
                # Keep the size and position the user left; only rescue an off-screen window.
                self.window.restore()
                if not self.notch_mode:
                    self.ensure_on_screen()
                else:
                    self.maximized = False
        self.visible = True
        self.minimized = False
        with suppress(Exception):
            self.window.show()
        if self.notch_mode and not self.maximized and self._native_window_handle():
            with suppress(Exception):
                self._apply_notch_bounds(animate=False)
        with suppress(Exception):
            self.window.evaluate_js("window.tokenTrackerRefresh && window.tokenTrackerRefresh(true)")

    def minimize(self, *_args) -> None:
        self._close_docked_settings()
        if self.window:
            with self._notch_lock:
                self.visible = False
                self.minimized = True
                self._cancel_notch_transition()
            self.window.minimize()

    def hide(self, *_args) -> None:
        self._close_docked_settings()
        if self.window:
            with self._notch_lock:
                self._cancel_active_compact_drag()
                self.visible = False
                self._cancel_notch_transition()
            self.save_bounds()
            self.window.hide()

    def toggle(self, *_args) -> None:
        # The taskbar can restore/minimize behind our back; decide on real state.
        self.sync_window_state()
        self.hide() if self.visible else self.show()

    def toggle_maximize(self, *_args) -> None:
        if not self.window:
            return
        # Win+Up / taskbar maximize would otherwise need two clicks to restore.
        self.sync_window_state()
        if self.maximized:
            self.window.restore()
            self.maximized = False
        else:
            self.window.maximize()
            self.maximized = True
        self.minimized = False

    def size(self):
        if not self.window:
            return None
        self.sync_window_state()
        if self.maximized or self.minimized:
            return None
        return {"width": self.window.width, "height": self.window.height}

    def _selected_monitor(self, monitors=None):
        monitors = _monitor_descriptors() if monitors is None else monitors
        saved_id = _monitor_key(self.selected_monitor_id)
        selected = next((monitor for monitor in monitors if _monitor_key(monitor["id"]) == saved_id), None)
        missing_stable_id = selected is None and _is_stable_monitor_id(saved_id)
        legacy_id = selected is None and bool(saved_id) and not missing_stable_id
        if legacy_id:
            legacy = [monitor for monitor in monitors if _monitor_key(monitor.get("gdiId")) == saved_id]
            selected = legacy[0] if len(legacy) == 1 else None
        if self._notch_manual_position and self._notch_position and (legacy_id or selected is None) and not missing_stable_id:
            x, y = self._notch_position
            containing = [monitor for monitor in monitors
                          if monitor["area"][0] <= x < monitor["area"][2]
                          and monitor["area"][1] <= y < monitor["area"][3]]
            if len(containing) == 1:
                selected = containing[0]
            else:
                selected = None
        if selected is None:
            fallback = next((monitor for monitor in monitors if monitor.get("primary")), monitors[0])
            if missing_stable_id:
                # Render on a connected screen while retaining the unavailable
                # physical target and its anchor for when that target returns.
                selected = {**fallback, "_temporary_physical_fallback": True}
            else:
                selected = fallback
                # Unknown/disconnected legacy IDs must not leave placement offscreen.
                self._notch_manual_position = False
                self._notch_position = None
                self._notch_reference_width = None
        if not missing_stable_id and self.selected_monitor_id != selected["id"]:
            self.selected_monitor_id = selected["id"]
            self._remember_notch_placement()
        return selected

    def _remember_notch_placement(self):
        placement = {"monitor_id": self.selected_monitor_id, "manual": self._notch_manual_position}
        if self._notch_manual_position and self._notch_position:
            placement.update(x=self._notch_position[0], y=self._notch_position[1])
            if type(self._notch_reference_width) is int and self._notch_reference_width > 0:
                placement["reference_width"] = self._notch_reference_width
        with self._bounds_lock:
            if self._notch_placement == placement:
                return
            self._notch_placement = placement
            if self._bounds_timer:
                self._bounds_timer.cancel()
            self._bounds_timer = threading.Timer(BOUNDS_SAVE_DELAY_SECONDS, self.save_bounds)
            self._bounds_timer.daemon = True
            self._bounds_timer.start()

    def get_widget_lock(self):
        with self._notch_lock:
            return {"locked": self.widget_locked, "expanded": self.notch_expanded,
                    "revision": self._widget_lock_revision, "keepOpen": self.keep_open,
                    "keepOpenRevision": self._keep_open_revision}

    def get_keep_open(self):
        with self._notch_lock:
            return {"keepOpen": self.keep_open, "keepOpenRevision": self._keep_open_revision}

    def set_keep_open(self, keep_open, expected_revision=None):
        if (not isinstance(keep_open, bool)
                or (expected_revision is not None
                    and (type(expected_revision) is not int or expected_revision < 0))):
            return self.get_keep_open()
        with self._notch_lock:
            if expected_revision is not None and expected_revision != self._keep_open_revision:
                return self.get_keep_open()
            if self.keep_open != keep_open:
                self.keep_open = keep_open
                self._keep_open_revision += 1
                unsaved = self._try_persist_widget_lock()
                self._notify_widget_lock()
                if unsaved:
                    raise unsaved
            return self.get_keep_open()

    def _persist_widget_lock(self):
        with self._bounds_lock:
            if self._bounds_timer:
                self._bounds_timer.cancel()
                self._bounds_timer = None
            state = {
                "widget_locked": self.widget_locked,
                "widget_lock_expanded": self.notch_expanded,
                "keep_open": self.keep_open,
            }
            if self._notch_placement:
                state["notch"] = dict(self._notch_placement)
            self._save_session_state(state)

    def _try_persist_widget_lock(self) -> OSError | None:
        """Save, or return the error so the caller can finish applying the change before raising it.

        Raising rejects the page's call, which shows the change as not saved and rereads the live state.
        """
        try:
            self._persist_widget_lock()
        except OSError as exc:
            return exc
        return None

    def _notify_widget_lock(self):
        if not self.window:
            return
        state = json.dumps(self.get_widget_lock(), separators=(",", ":"))
        with suppress(Exception):
            self.window.evaluate_js(
                f"window.tokenTrackerSetWidgetLock&&window.tokenTrackerSetWidgetLock({state})")

    def _capture_widget_lock_anchor(self):
        previously_manual = self._notch_manual_position
        previous_reference_width = self._notch_reference_width
        rect = self._native_rect()
        if rect is None or rect[0] <= -30000 or rect[1] <= -30000 or rect[2] <= 0:
            target = self._notch_target()
            x, y = target[2], target[3]
            reference_width = previous_reference_width if previously_manual else None
        else:
            x, y = rect[0], rect[1]
            reference_width = rect[2] if rect[2] > 0 else None
        if previously_manual and previous_reference_width is None:
            reference_width = None
        self._notch_manual_position = True
        self._notch_position = (x, y)
        self._notch_reference_width = reference_width
        for monitor in _monitor_descriptors():
            left, top, right, bottom = monitor["area"]
            if left <= x < right and top <= y < bottom:
                self.selected_monitor_id = monitor["id"]
                break
        self._remember_notch_placement()

    def set_widget_lock(self, locked, expanded, height=None, expected_revision=None):
        if (not isinstance(locked, bool) or not isinstance(expanded, bool)
                or (expected_revision is not None
                    and (type(expected_revision) is not int or expected_revision < 0))
                or (height is not None and (isinstance(height, bool)
                    or not isinstance(height, (int, float))
                    or (isinstance(height, float) and not math.isfinite(height))))):
            return self.get_widget_lock()
        with self._notch_lock:
            compact_profile = self.compact_profile
            normalized_height = (_notch_height(height)
                                 if height is not None and not compact_profile else None)
            if expected_revision is not None and expected_revision != self._widget_lock_revision:
                return self.get_widget_lock()
            self._cancel_active_compact_drag()
            changed = self.widget_locked != locked or (
                not compact_profile and self.notch_expanded != expanded)
            if locked and not self.widget_locked and (not self.compact_profile or not self._notch_manual_position):
                self._capture_widget_lock_anchor()
            self.widget_locked = locked
            if not compact_profile:
                self.notch_expanded = expanded
            if locked:
                self._notch_user_dragging = False
                self._notch_drag_before = None
                self._notch_native_frames.clear()
            if not locked:
                self._widget_lock_render_position = None
            if normalized_height is not None:
                self.notch_height = normalized_height
            if changed:
                self._widget_lock_revision += 1
            unsaved = self._try_persist_widget_lock()
            self._cancel_notch_transition()
            if self.window and self.visible and not self.minimized and not self.maximized:
                self._apply_notch_bounds(animate=False)
            self._notify_widget_lock()
            if unsaved:
                raise unsaved
            return self.get_widget_lock()

    def get_monitors(self):
        with self._notch_lock:
            monitors = _monitor_descriptors()
            selected = self._selected_monitor(monitors)
            saved_names = _monitor_names(self.window_state_path)
            result = []
            for monitor in monitors:
                left, top, right, bottom = monitor["area"]
                stable_id = monitor.get("stableId")
                result.append({"id": monitor["id"], "stableId": monitor.get("stableId"),
                               "gdiId": monitor.get("gdiId"), "kind": monitor.get("kind"),
                               "label": saved_names.get(_monitor_key(stable_id), monitor["label"]) if stable_id else monitor["label"],
                               "index": monitor["index"],
                               "primary": monitor["primary"], "selected": monitor["id"] == selected["id"],
                               # Window pixels per page pixel, which the page uses to size itself.
                               "scale": monitor["scale"] * self.ui_scale, "uiScale": self.ui_scale,
                               "workArea": {"x": left, "y": top, "width": right-left, "height": bottom-top}})
            return result

    def set_monitor_name(self, monitor_id, name):
        """Rename a monitor; a failed save raises, so the page's call is rejected rather than answered with old names."""
        if not isinstance(monitor_id, str) or not _is_stable_monitor_id(monitor_id):
            return self.get_monitors()
        if not isinstance(name, str):
            return self.get_monitors()
        normalized = _valid_monitor_name(name)
        if name.strip() and normalized is None:
            return self.get_monitors()
        with self._notch_lock:
            matches = [monitor for monitor in _monitor_descriptors()
                       if _monitor_key(monitor.get("stableId")) == _monitor_key(monitor_id)]
            if len(matches) != 1:
                return self.get_monitors()

            def rename(state):
                # Runs on the state just read for this save, so another name can't be lost in between.
                names = _monitor_names(state)
                if normalized is None:
                    names.pop(_monitor_key(monitor_id), None)
                else:
                    names[_monitor_key(matches[0]["stableId"])] = normalized
                state["monitor_names"] = names
            with self._bounds_lock:
                _update_window_state(self.window_state_path, rename)
            return self.get_monitors()

    def select_monitor(self, monitor_id):
        with self._notch_lock:
            if self.widget_locked:
                return self.get_monitors()
            monitors = _monitor_descriptors()
            requested_key = _monitor_key(monitor_id)
            selected = next((monitor for monitor in monitors if _monitor_key(monitor["id"]) == requested_key), None)
            if selected is None:
                aliases = [monitor for monitor in monitors if _monitor_key(monitor.get("gdiId")) == requested_key]
                selected = aliases[0] if len(aliases) == 1 else None
            if selected is not None:
                self.selected_monitor_id = selected["id"]
                self.recenter()
            return self.get_monitors()

    def recenter(self):
        if not self.notch_mode:
            self.fit_opening_size()
            return self.get_monitors()
        with self._notch_lock:
            self._cancel_active_compact_drag()
            selected = self._selected_monitor()
            if selected.get("_temporary_physical_fallback"):
                # Recenter is an explicit placement choice, so it can adopt the
                # connected fallback instead of preserving a missing target.
                self.selected_monitor_id = selected["id"]
            self.widget_locked = False
            self._widget_lock_revision += 1
            self._notch_manual_position = False
            self._notch_position = None
            self._notch_reference_width = None
            self._widget_lock_render_position = None
            self._remember_notch_placement()
            unsaved = self._try_persist_widget_lock()
            self._notify_widget_lock()
            if self.window and self.visible and not self.minimized:
                self._apply_notch_bounds(animate=False)
            if unsaved:
                raise unsaved
            return self.get_monitors()

    def _notch_target(self, expanded=None):
        monitor = self._selected_monitor()
        scale = monitor["scale"]
        left, top, right, bottom = monitor["area"]
        if self.compact_profile:
            mode = self._compact_notch_mode or "idle"
            width_logical, height_logical = _compact_notch_dimensions(
                mode, self.notch_height)
            width = min(round(width_logical * scale * self.ui_scale), right-left)
            height = min(round(height_logical * scale * self.ui_scale), bottom-top)
            x, y = left + (right-left-width) // 2, top
            if self._notch_manual_position and self._notch_position and not monitor.get("_temporary_physical_fallback"):
                anchor_x, anchor_y = self._notch_position
                anchor_left = anchor_x
                reference = self._notch_reference_width
                if type(reference) is int and reference > 0:
                    anchor_left = round(anchor_x + (reference-width)/2)
                    # A widget left against a side of the screen stays against it at another width.
                    if reference != width and abs(anchor_x - left) <= 1:
                        anchor_left = left
                    elif reference != width and abs(anchor_x + reference - right) <= 1:
                        anchor_left = right - width
                if monitor.get("stableId"):
                    x = min(max(anchor_left, left), right-width)
                    y = min(max(anchor_y, top), max(top, bottom-height))
                elif (anchor_x >= right-24 or anchor_x+80 <= left
                        or anchor_y >= bottom-24 or anchor_y < top):
                    self._notch_manual_position = False
                    self._notch_position = None
                    self._notch_reference_width = None
                    self._remember_notch_placement()
                else:
                    x = min(max(anchor_left, left), right-width)
                    y = min(max(anchor_y, top), max(top, bottom-height))
            return max(1, width), max(1, height), x, y
        width = min(round(NOTCH_WIDTH * scale), right-left)
        is_expanded = self.notch_expanded if expanded is None else expanded
        requested_height = self.notch_height if is_expanded else NOTCH_COLLAPSED_HEIGHT
        height = round(min(requested_height, (bottom-top) / scale) * scale)
        x, y = left + (right-left-width) // 2, top
        if (self._notch_manual_position and self._notch_position
                and not monitor.get("_temporary_physical_fallback")):
            anchor_x, anchor_y = self._notch_position
            if monitor.get("stableId"):
                # A stable physical target lets us keep the manual anchor when
                # resolution changes; clamp it to the same monitor's new area.
                x = min(max(anchor_x, left), right-width)
                collapsed_height = min(round(NOTCH_COLLAPSED_HEIGHT * scale), bottom-top)
                # Expansion grows down from the saved top edge. If the requested
                # content is taller than the remaining work area, clip its height
                # instead of moving the user's anchor upward.
                y = min(max(anchor_y, top), max(top, bottom-collapsed_height))
                height = min(height, bottom-y)
                self._notch_position = (x, y)
            elif anchor_x >= right-24 or anchor_x+80 <= left or anchor_y >= bottom-24 or anchor_y < top:
                self._notch_manual_position = False
                self._notch_position = None
                self._notch_reference_width = None
                self._remember_notch_placement()
            else:
                x = min(max(anchor_x, left), right-width)
                collapsed_height = min(round(NOTCH_COLLAPSED_HEIGHT * scale), bottom-top)
                y = min(max(anchor_y, top), max(top, bottom-collapsed_height))
                height = min(height, bottom-y)
        return max(1, width), max(1, height), x, y

    def ensure_on_screen(self) -> None:
        """Put a window that restored off-screen (or at the parking position) back
        at the user's saved bounds, or the opening position if that screen is gone."""
        rect = self._native_rect()
        areas = _monitor_work_areas(physical=True)
        if rect is None or not areas:
            return
        current = {"x": rect[0], "y": rect[1], "width": rect[2], "height": rect[3]}
        if rect[0] > -30000 and rect[1] > -30000 and _restorable_bounds(current, areas) == (rect[2], rect[3], rect[0], rect[1]):
            return
        target = _restorable_bounds(self.bounds, areas)
        if target is None:
            self.fit_opening_size()
            return
        if not self._place(*target):
            width, height, x, y = target
            self.window.resize(width, height)
            self.window.move(x, y)

    def fit_opening_size(self) -> None:
        if getattr(self, "notch_mode", False):
            if not self.window:
                return
            self.sync_window_state()
            if self.maximized or self.minimized:
                self.window.restore()
                self.maximized = self.minimized = False
                # Fit is an explicit restoration request. Native visibility
                # can lag restore(), but the recenter must still be applied.
                self.visible = True
            self.recenter()
            return
        if not self.window:
            return
        self.sync_window_state()
        if self.maximized or self.minimized:
            self.window.restore()
            self.maximized = False
            self.minimized = False
        hwnd = self._native_window_handle()
        scale = _system_scale()
        if hwnd:
            with suppress(AttributeError, OSError, ctypes.ArgumentError):
                dpi = ctypes.windll.user32.GetDpiForWindow(ctypes.c_void_p(hwnd))
                if dpi:
                    scale = dpi / 96
        # Work areas are physical pixels; pywebview move/resize take logical
        # pixels. Compute one logical target, then place the exact native rect.
        area = tuple(round(value / scale) for value in _work_area(hwnd))
        width, height, x, y = _opening_bounds(area)
        target = tuple(round(value * scale) for value in (width, height, x, y))
        if not self._place(*target):
            self.window.resize(width, height)
            self.window.move(x, y)

    def resize(self, width, height) -> None:
        if not self.window or self.maximized or self.minimized:
            return
        try:
            width, height = max(300, round(float(width))), max(600, round(float(height)))
        except (TypeError, ValueError, OverflowError):
            return
        self.window.resize(width, height)

    def set_notch(self, expanded=False, height=None, reduced_motion=False, mode=None, transition_id=None) -> None:
        if (not isinstance(expanded, bool) or not isinstance(reduced_motion, bool)
                or (transition_id is not None and (type(transition_id) is not int or not 0 <= transition_id <= 9007199254740991))
                or (mode is not None and (not isinstance(mode, str) or mode not in COMPACT_NOTCH_MODES))):
            return
        try:
            if mode is None:
                height = _notch_height(height)
            else:
                _width, height = _compact_notch_dimensions(mode, height)
        except ValueError:
            return
        if not self.window or not self.notch_mode or self.quitting:
            return
        if mode not in SETTINGS_DOCK_MODES:
            self._close_docked_settings()
        notice = None
        with self._notch_lock:
            self.sync_window_state()
            previous_mode = self._compact_notch_mode
            self.compact_profile = mode is not None
            self._compact_notch_mode = mode
            if self.widget_locked and not self.compact_profile:
                # Lock state owns expansion intent. Content measurement may
                # still resize a locked-open widget while its native anchor stays fixed.
                if self.notch_expanded and height is not None:
                    self.notch_height = height
                if not self.visible or self.minimized or self._notch_user_dragging:
                    self._cancel_notch_transition()
                    return
                if self.maximized:
                    self.window.restore()
                    self.maximized = False
                self._apply_notch_bounds(animate=not reduced_motion,
                                         duration=NOTCH_TRANSITION_SECONDS,
                                         expanded=self.notch_expanded)
                return
            was_expanded = self.notch_expanded
            self.notch_expanded = expanded
            self.notch_height = height
            # A stale hover delivery must never surface a tray-hidden or
            # minimized window. Show/Fit explicitly handle restoration.
            if not self.visible or self.minimized or self._notch_user_dragging:
                self._cancel_notch_transition()
                return
            if self.maximized:
                self.window.restore()
                self.maximized = False
            duration = (COMPACT_NOTCH_CLOSE_TRANSITION_SECONDS if previous_mode in ("dashboard", "settings") and mode != previous_mode else
                        COMPACT_NOTCH_TRANSITION_SECONDS if self.compact_profile and expanded else
                        COMPACT_NOTCH_CLOSE_TRANSITION_SECONDS if self.compact_profile else
                        NOTCH_OPEN_TRANSITION_SECONDS if expanded and not was_expanded else NOTCH_TRANSITION_SECONDS)
            notice = self._apply_notch_bounds(animate=not reduced_motion, duration=duration,
                                               notice=(self.window, mode, expanded, transition_id))
        if notice:
            self._notify_notch_settled(*notice)

    def _cancel_notch_transition(self) -> None:
        with self._notch_lock:
            self._notch_transition = None

    def _notify_notch_settled(self, window, mode, expanded, transition_id) -> None:
        if window and mode and not self.quitting and self.window is window:
            with suppress(Exception):
                window.evaluate_js("window.tokenTrackerNotchSettled?.(%s, %s, %s)" % (
                    json.dumps(mode), json.dumps(expanded), json.dumps(transition_id)))

    def _apply_notch_bounds(self, *, animate=True, duration=NOTCH_TRANSITION_SECONDS, expanded=None, notice=None):
        if not self.window or self.quitting:
            return
        hwnd = self._native_window_handle()
        with self._notch_lock:
            if self.quitting:
                return
            native_target = self._notch_target(expanded=expanded)
            if self.widget_locked:
                self._widget_lock_render_position = (native_target[2], native_target[3])
            rect = self._native_rect() if animate and hwnd and _notch_animation_enabled() else None
            moving = bool(rect and self.visible and not self.minimized and rect[0] > -30000 and rect[1] > -30000)
            self._publish_page_box(native_target[0], native_target[1], duration if moving else 0)
            if rect and self.visible and not self.minimized and rect[0] > -30000 and rect[1] > -30000:
                start = (rect[2], rect[3], rect[0], rect[1])
                # Identical content measurements must not restart the animation.
                if self._notch_transition and self._notch_transition[1] == native_target:
                    if notice is not None:
                        self._notch_transition_notice = notice
                    return
                if start == native_target:
                    self._cancel_notch_transition()
                    last_frame = getattr(self, "_notch_last_frame", None)
                    if last_frame is not None and last_frame != native_target:
                        # GetWindowRect already shows this target, but asynchronous frames
                        # toward an earlier request (such as the controls height) may still
                        # be queued on the GUI thread. Post the target behind them so the
                        # window ends at this request; on failure keep the old frame so the
                        # next identical request tries again.
                        self._record_notch_frame(native_target)
                        if not self._place(*native_target, asynchronous=True):
                            self._notch_last_frame = last_frame
                    return notice
                self._notch_transition = (start, native_target, time.perf_counter(), duration)
                self._notch_transition_notice = notice
                if self._notch_thread is None:
                    self._notch_thread = threading.Thread(target=self._animate_notch, daemon=True)
                    self._notch_thread.start()
                return
            self._cancel_notch_transition()
            self._record_notch_frame(native_target)
            if not self._place(*native_target):
                scale = _system_scale()
                width, height, x, y = (round(value / scale) for value in native_target)
                self._notch_placing = True
                try:
                    self.window.resize(width, height)
                    self.window.move(x, y)
                finally:
                    self._notch_placing = False
            return notice

    def _apply_ui_scale(self, window) -> bool:
        """Zoom one window's web view to ui_scale, before it paints. False leaves it at full size.

        Runs on the GUI thread. The control keeps the factor across navigation and applies it
        when the browser finishes starting. Ctrl+wheel and pinch are turned off with it.
        """
        if self.ui_scale == 1.0:
            return False
        try:
            control = window.native.browser.webview

            def lock(*_event):
                with suppress(Exception):
                    settings = control.CoreWebView2.Settings
                    settings.IsZoomControlEnabled = False
                    settings.IsPinchZoomEnabled = False

            control.ZoomFactor = self.ui_scale
            if abs(control.ZoomFactor - self.ui_scale) > 0.001:
                raise ValueError("the web view did not keep the zoom factor")
            # pywebview turns zoom control on in its own handler, which was added first.
            control.CoreWebView2InitializationCompleted += lock
            if control.CoreWebView2 is not None:
                lock()
            return True
        except Exception:
            logging.getLogger(__name__).warning("Could not scale the page; showing it at full size", exc_info=True)
            with suppress(Exception):
                window.native.browser.webview.ZoomFactor = 1.0
            return False

    def _scale_main_window(self, *_args) -> None:
        # The window and the page scale together or not at all. The loaded event sizes the window again.
        if self.ui_scale != 1.0 and not self._apply_ui_scale(self.window):
            self.ui_scale = 1.0

    def _hold_page_size(self, *_args) -> None:
        """Give the browser control one fixed size, centred; the window then only uncovers it.

        Runs on the GUI thread, before the first page. If anything here is not as
        expected the control goes back to filling the window, as before.
        """
        native = getattr(self.window, "native", None)
        control = getattr(getattr(native, "browser", None), "webview", None)
        if control is None or not self.compact_profile or not self.notch_mode or os.name != "nt":
            return
        try:
            from System.Drawing import Size
            from System.Windows.Forms import DockStyle

            def place(*_event):
                width, height = native.ClientSize.Width, native.ClientSize.Height
                if width <= 0 or height <= 0:
                    return  # Minimized.
                page_width, page_height = max(self._page_size[0], width), max(self._page_size[1], height)
                if control.Width != page_width or control.Height != page_height:
                    control.Size = Size(page_width, page_height)
                left = (width - page_width) // 2
                if control.Left != left or control.Top != 0:
                    control.Left, control.Top = left, 0

            try:
                self._page_size = self._wanted_page_size()
                control.Dock = getattr(DockStyle, "None")
                place()
                native.Resize += place
            except Exception:
                control.Dock = DockStyle.Fill
                raise
            self._page_place = place
        except Exception:
            logging.getLogger(__name__).debug("fixed page size unavailable", exc_info=True)

    def _wanted_page_size(self):
        monitor = self._selected_monitor()
        left, top, right, bottom = monitor["area"]
        unit = self._window_unit(monitor)
        return (round(min(round(PAGE_WIDTH * monitor["scale"] * self.ui_scale), right - left) * unit),
                round((bottom - top) * unit))

    def _window_unit(self, monitor) -> float:
        """Window pixels per screen pixel on this monitor.

        The window keeps the scaling the app started with; where a display uses another, Windows
        stretches it, so the window and its page count fewer (or more) pixels than the screen does.
        """
        hwnd = self._native_window_handle()
        if hwnd is None:
            return 1.0
        try:
            dpi = ctypes.windll.user32.GetDpiForWindow(ctypes.c_void_p(hwnd))
            return dpi / 96 / monitor["scale"] if dpi else 1.0
        except (AttributeError, OSError, ctypes.ArgumentError, TypeError, ZeroDivisionError):
            return 1.0

    def _publish_page_box(self, width, height, seconds) -> None:
        """Tell the page which size the window is heading for. Only the host decides it."""
        if getattr(self, "_page_place", None) is None:
            return
        unit = 1.0
        with suppress(Exception):
            unit = self._window_unit(self._selected_monitor())
            wanted = self._wanted_page_size()
            if wanted != self._page_size:
                self._page_size = wanted
                from System import Action
                self.window.native.BeginInvoke(Action(self._page_place))
        with self._page_box_lock:
            self._page_box = (round(width * unit), round(height * unit), round(seconds * 1000))
            if self._page_box_thread is not None:
                return
            self._page_box_thread = threading.Thread(target=self._send_page_box, name="widget-page-box", daemon=True)
            self._page_box_thread.start()

    def _send_page_box(self) -> None:
        # A thread of its own: evaluate_js waits for the GUI thread, which may want our lock.
        while True:
            with self._page_box_lock:
                box, self._page_box = self._page_box, None
                if box is None or self.quitting:
                    self._page_box_thread = None
                    return
            with suppress(Exception):
                self.window.evaluate_js("window.tokenTrackerPageBox?.(%d,%d,%d)" % box)

    @staticmethod
    def _wait_notch_frame(seconds) -> None:
        # On Windows Event.wait and time.monotonic only move every 15.6 ms, half the frames asked for. sleep()
        # and perf_counter are precise, and one frame is short enough that a new request need not interrupt it.
        if seconds > 0:
            time.sleep(seconds)

    def _animate_notch(self) -> None:
        transition = None
        sampled_transition = None
        last_frame = None
        next_sample_deadline = None
        try:
            while True:
                with self._notch_lock:
                    transition = self._notch_transition
                    if not transition or self.quitting or not self.notch_mode or not self.visible or self.minimized:
                        self._notch_transition = None
                        return
                    native = self._native_state()
                    if native and (not native["visible"] or native["minimized"] or native["maximized"]):
                        self._notch_transition = None
                        return
                    start, target, started, duration = transition
                    if transition is not sampled_transition:
                        sampled_transition = transition
                        last_frame = start
                        next_sample_deadline = started + NOTCH_FRAME_INTERVAL
                    progress = min(1.0, max(0.0, (time.perf_counter() - started) / duration))
                    frame = target if progress >= 1 else _notch_transition_frame(start, target, progress)
                    if frame != last_frame or progress >= 1:
                        self._record_notch_frame(frame)
                        placed = self._place(*frame, asynchronous=True)
                        last_frame = frame
                    else:
                        placed = True
                    if not placed or progress >= 1:
                        self._notch_transition = None
                        if not placed:
                            return
                        notice = getattr(self, "_notch_transition_notice", None)
                        break
                    after_placement = time.perf_counter()
                    next_sample_deadline = _advance_notch_deadline(
                        next_sample_deadline, after_placement)
                    final_deadline = started + duration
                    wait_seconds = max(0.0, min(next_sample_deadline, final_deadline) - after_placement)
                self._wait_notch_frame(wait_seconds)
            if notice:
                self._notify_notch_settled(*notice)
        except Exception:
            # Native teardown or an unavailable backend must not restart a
            # failed transition in an unbounded series of daemon workers.
            with self._notch_lock:
                if self._notch_transition is transition:
                    self._notch_transition = None
        finally:
            with self._notch_lock:
                self._notch_thread = None
                # A request can arrive after the last frame but before cleanup
                # acquires the lock. Preserve that new transition.
                if self._notch_transition and not self.quitting:
                    self._notch_thread = threading.Thread(target=self._animate_notch, daemon=True)
                    self._notch_thread.start()

    def _begin_shutdown(self):
        """Publish shutdown and revoke all authorities under the Settings registration gate."""
        with self._lifecycle:
            authority = getattr(self, "_bridge_authority", None)
            if authority is not None:
                with authority._lock:
                    self._shutdown_requested.set()
                    self.quitting = True
                    authority.revoke()
            else:
                self._shutdown_requested.set()
                self.quitting = True
            settings_authority = getattr(self, "_settings_bridge_authority", None)
            with self._reset_actions_lock:
                settings_token = self._reset_actions_token
                self._reset_actions_token = None
                self._settings_child_reservation = None
                server_module.clear_settings_token(
                    settings_token, settings_authority.revoke if settings_authority is not None else None)

    def quit(self, *_args) -> None:
        self._begin_shutdown()
        _arm_shutdown_trace()
        from .providers import stop_snapshot_workers
        stop_snapshot_workers()
        # Wait out any in-progress startup step; once quitting is set under the
        # lock no further startup resource is acquired, so the cleanup below
        # sees everything that exists.
        self._cancel_active_compact_drag()
        with self._notch_lock:
            self.quitting = True
            self._cancel_notch_transition()
        with suppress(Exception):
            self.save_bounds()
        self._stop_inspection_hotkey()
        # Each step is independent: one failure must not leave the process
        # alive with a destroyed tray or an undestroyed window.
        with suppress(Exception):
            _stop_services_together([lambda: self.resets.stop(), lambda: self.limit_reset.stop(),
                                     _stop_claude_usage_refresher,
                                     lambda: self.ledger.stop(),
                                     lambda: ledger_service.current().stop() if isinstance(self.ledger, ledger_service.LedgerService) and ledger_service.current() is not None and ledger_service.current() is not self.ledger else None])
        if self.tray:
            with suppress(Exception):
                self.tray.stop()
        # The Settings capability was revoked synchronously before shutdown work began.
        with self._reset_actions_lock:
            self._reset_actions_token = None
        child, self.reset_actions_window = self.reset_actions_window, None
        if child is not None:
            with suppress(Exception):
                child.destroy()
        if self.server:
            with suppress(Exception):
                self.server.shutdown()
                self.server.server_close()
        with suppress(OSError):
            self.control.close()
        self._remove_control_nonce()
        if self.window:
            with suppress(Exception):
                self.window.destroy()

    def on_closing(self, *_args) -> bool:
        if self.quitting:
            return True
        self.hide()
        return False

    def _recenter_after_start(self, *_args) -> None:
        if self._recenter_on_start:
            self._recenter_on_start = False
            with self._notch_lock:
                selected = self._selected_monitor()
                if selected.get("_temporary_physical_fallback"):
                    self.selected_monitor_id = selected["id"]
                self._notch_manual_position = False
                self._notch_position = None
                self._notch_reference_width = None
                self._widget_lock_render_position = None
                self._remember_notch_placement()
                with suppress(OSError):
                    self._persist_widget_lock()
                if self.window and self.visible and not self.minimized:
                    self._apply_notch_bounds(animate=False)

    def open_reset_actions(self) -> bool:
        """Open or focus the user-requested reset action settings window."""
        return self._open_settings_with_receipt()

    def _open_reset_actions_from_bridge(self, receipt, window):
        if window is not getattr(self, "window", None):
            return {"ok": False, "error": "Widget document is no longer trusted."}
        return self._open_settings_with_receipt(receipt, window)

    def _shutdown_pending(self):
        requested = getattr(self, "_shutdown_requested", None)
        return self.quitting or bool(requested and requested.is_set())

    def _open_settings_with_receipt(self, receipt=None, source_window=None):
        """Register Settings capability under lifecycle lock, then create its native child."""
        existing = None
        plan = None
        with self._lifecycle:
            if self._shutdown_pending():
                return False
            if receipt is not None:
                authority = getattr(self, "_bridge_authority", None)
                if (authority is None or source_window is not getattr(self, "window", None)
                        or not authority.receipt_is_current(receipt, source_window, "open_reset_actions")):
                    return False
            reservation = getattr(self, "_settings_child_reservation", None)
            if (reservation is not None and reservation.token == self._reset_actions_token
                    and reservation.authority.window_registered(reservation.window)):
                if receipt is not None and reservation.window is not None:
                    if reservation.authority.document_ready(reservation.window):
                        existing = reservation.window
                    elif not authority.receipt_is_current(receipt, source_window, "open_reset_actions"):
                        return False
                    else:
                        reservation.opener_receipt = receipt
                        reservation.source_window = source_window
                elif receipt is not None:
                    reservation.opener_receipt = receipt
                    reservation.source_window = source_window
                if existing is None and (reservation.window is None
                                         or not reservation.authority.document_ready(reservation.window)):
                    return True  # Reuse the one pending child while its trusted document loads.
                if existing is None:
                    existing = reservation.window
            else:
                child = getattr(self, "reset_actions_window", None)
                if child is not None:
                    self.reset_actions_window = None
                token = secrets.token_urlsafe(32)
                authority = BridgeAuthority({"/reset_actions.html"})
                authority.enable(self.server.server_address[1])
                authority.settings_token = token
                reservation = SettingsChildReservation(token, authority, None, receipt, source_window)
                with self._reset_actions_lock:
                    server_module.set_settings_token(token)
                    self._reset_actions_token = token
                    self._settings_bridge_authority = authority
                    self._settings_child_reservation = reservation

                def revoke_on_closing():
                    with self._lifecycle:
                        with self._reset_actions_lock:
                            if (self._settings_child_reservation is reservation
                                    and self._reset_actions_token == token):
                                self._reset_actions_token = None
                                self._settings_child_reservation = None
                                if self.reset_actions_window is reservation.window:
                                    self.reset_actions_window = None
                                server_module.clear_settings_token(token, authority.revoke)
                            else:
                                authority.revoke()

                def clear_on_closed(closed_child):
                    with self._lifecycle:
                        if self._settings_child_reservation is reservation:
                            self._settings_child_reservation = None
                        self._clear_closed_settings_reference(closed_child)

                def register_child(created_child, create_native=None):
                    with self._lifecycle:
                        if (self._shutdown_pending() or self._settings_child_reservation is not reservation
                                or self._reset_actions_token != token):
                            return False
                        opener_receipt = reservation.opener_receipt
                        if opener_receipt is not None:
                            opener_authority = getattr(opener_receipt, "authority", None)
                            if (opener_authority is not self._bridge_authority
                                    or reservation.source_window is not getattr(self, "window", None)
                                    or not opener_authority.receipt_is_current(
                                        opener_receipt, reservation.source_window, "open_reset_actions")):
                                with self._reset_actions_lock:
                                    if (self._settings_child_reservation is reservation
                                            and self._reset_actions_token == token):
                                        self._reset_actions_token = None
                                        self._settings_child_reservation = None
                                        server_module.clear_settings_token(token, authority.revoke)
                                return False
                        if create_native is None:
                            if not authority.reserve_window(created_child):
                                return False
                            reservation.window = created_child
                            return True
                        if opener_receipt is not None and not opener_authority.commit(
                                opener_receipt, reservation.source_window, "open_reset_actions"):
                            with self._reset_actions_lock:
                                if (self._settings_child_reservation is reservation
                                        and self._reset_actions_token == token):
                                    self._reset_actions_token = None
                                    self._settings_child_reservation = None
                                    server_module.clear_settings_token(token, authority.revoke)
                            return False
                        # WinForms invokes this callback on its GUI thread. The native
                        # constructor runs synchronously below, so a navigation event
                        # cannot interleave between the receipt check and construction.
                        create_native()
                        reservation.native_created = True
                        reservation.window = created_child
                        self.reset_actions_window = created_child
                        return True

                settings_api = SettingsWindowApi(lambda native_receipt, source_child:
                                                 self.save_ledger_csv(source_child, native_receipt),
                                                 self._close_settings_child)
                plan = (settings_api, authority, revoke_on_closing, clear_on_closed,
                        register_child, reservation)

        if existing is not None:
            return self._show_existing_settings_child(existing, receipt, source_window)

        settings_api, authority, revoke_on_closing, clear_on_closed, register_child, reservation = plan
        token = reservation.token
        child = None
        try:
            child = self._create_settings_native_window(settings_api, authority, revoke_on_closing,
                                                        clear_on_closed, register_child, token)
            discard_child = None
            with self._lifecycle:
                if (self._shutdown_pending() or self._settings_child_reservation is not reservation
                        or self._reset_actions_token != token
                        or not authority.guards_installed(child)):
                    with self._reset_actions_lock:
                        if self._settings_child_reservation is reservation:
                            self._settings_child_reservation = None
                        if self.reset_actions_window is reservation.window:
                            self.reset_actions_window = None
                        if self._reset_actions_token == token:
                            self._reset_actions_token = None
                            server_module.clear_settings_token(token, authority.revoke)
                    discard_child = child
                else:
                    reservation.window = child
                    self.reset_actions_window = child
            if discard_child is not None:
                with suppress(Exception):
                    discard_child.destroy()
                return False
            if child is None:
                return False
            return True
        except Exception:
            with self._lifecycle:
                with self._reset_actions_lock:
                    if self._settings_child_reservation is reservation:
                        self._settings_child_reservation = None
                        if self.reset_actions_window is reservation.window:
                            self.reset_actions_window = None
                    if self._reset_actions_token == token:
                        self._reset_actions_token = None
                        server_module.clear_settings_token(token, authority.revoke)
            if child is not None:
                with suppress(Exception):
                    child.destroy()
            logging.getLogger(__name__).warning("Could not open reset action settings")
            return False

    def _show_existing_settings_child(self, child, receipt, source_window):
        result = {"ok": False}
        completed = threading.Event()

        def show_on_gui():
            try:
                with self._lifecycle:
                    if self._shutdown_pending() or self.reset_actions_window is not child:
                        return
                    if receipt is not None:
                        authority = getattr(self, "_bridge_authority", None)
                        if (authority is None or source_window is not self.window
                                or not authority.commit(receipt, source_window, "open_reset_actions")):
                            return
                child.show()
                child.restore()
                child.focus()
                result["ok"] = True
            except Exception:
                result["ok"] = False
            finally:
                completed.set()

        native = getattr(child, "native", None)
        begin_invoke = getattr(native, "BeginInvoke", None) if native is not None else None
        if not callable(begin_invoke):
            show_on_gui()
        else:
            try:
                from System import Func, Object
                begin_invoke(Func[Object](show_on_gui))
            except Exception:
                return False
            if not completed.wait(10.0):
                return False
        return result["ok"]

    def _show_after_reset(self):
        """Rebuild the snapshot after a used reset, then have the page read it at once."""
        # A build already running may have read the old count, so it doesn't count as the new one.
        for _ in range(2 if CACHE.building else 1):
            with suppress(Exception):
                CACHE.get(force=True)
        if self._shutdown_pending():
            return
        with suppress(Exception):
            self.window.evaluate_js("window.tokenTrackerRefresh && window.tokenTrackerRefresh()")

    def _reset_continues(self, provider):
        """How many chats an armed "continue" will resume after a Codex reset."""
        action = self.limit_reset.get_reset_action()
        if provider != "codex" or action.get("mode") != "continue" or not action.get("armed"):
            return 0
        return len(action.get("threadIds") or ())

    def _reset_call(self, operation, value, receipt, window, act):
        authority = getattr(self, "_bridge_authority", None)
        service = getattr(self, "resets", None)
        refused = {"ok": False, "error": "Widget document is no longer trusted."}
        if (authority is None or service is None or window is not getattr(self, "window", None)
                or self._shutdown_pending()
                or not authority.receipt_is_current(receipt, window, operation)
                or not authority.commit(receipt, window, operation)):
            return refused
        return act(service, value)

    def reset_offer(self, provider, receipt, window):
        return self._reset_call("reset_offer", provider, receipt, window,
                                lambda service, value: service.offer(value))

    def reset_use(self, token, receipt, window):
        return self._reset_call("reset_use", token, receipt, window,
                                lambda service, value: service.use(value))

    def reset_manage(self, request, receipt, window):
        return self._reset_call("reset_manage", request, receipt, window,
                                lambda service, value: service.manage(value))

    def queue_message(self, thread, message, receipt, window):
        authority = getattr(self, "_bridge_authority", None)
        if (authority is None or window is not getattr(self, "window", None)
                or self._shutdown_pending()
                or not authority.receipt_is_current(receipt, window, "queue_message")):
            return {"ok": False, "error": "Widget document is no longer trusted."}
        if not isinstance(thread, str) or not server_module.THREAD_ID.fullmatch(thread):
            return {"ok": False, "error": "invalid thread id"}
        if not isinstance(message, str) or not message.strip() or len(message) > server_module.QUEUE_MESSAGE_LIMIT:
            return {"ok": False, "error": "message must be 1 to 2000 characters"}
        if not server_module._codex_queue_allowed():
            return {"ok": False, "error": "Explicit Codex SEND consent is required."}
        if not server_module._is_collected_codex_thread(thread):
            return {"ok": False, "error": "unknown Codex thread"}
        if self._shutdown_pending() or not authority.commit(receipt, window, "queue_message"):
            return {"ok": False, "error": "Widget document is no longer trusted."}
        try:
            server_module.queue_codex_message(thread, message)
        except FileNotFoundError:
            return {"ok": False, "error": "Codex CLI unavailable"}
        except OSError:
            return {"ok": False, "error": "Could not start Codex CLI"}
        except subprocess.TimeoutExpired:
            return {"ok": False, "status": "unknown", "error": "queue status unknown; check the Codex task"}
        except subprocess.CalledProcessError:
            return {"ok": False, "error": "Codex CLI rejected the queue request"}
        return {"ok": True, "status": "queued", "detail": "Queued for the next turn. This does not answer the pending question."}

    def open_thread(self, thread, receipt, window):
        authority = getattr(self, "_bridge_authority", None)
        if (authority is None or window is not getattr(self, "window", None)
                or self._shutdown_pending()
                or not authority.receipt_is_current(receipt, window, "open_thread")):
            return {"ok": False, "error": "Widget document is no longer trusted."}
        if not isinstance(thread, str) or not server_module.THREAD_ID.fullmatch(thread):
            return {"ok": False, "error": "invalid thread id"}
        if not server_module._codex_allows("show"):
            return {"ok": False, "error": "Codex is not enabled."}
        if not server_module._is_collected_codex_thread(thread):
            return {"ok": False, "error": "unknown Codex thread"}
        if self._shutdown_pending() or not authority.commit(receipt, window, "open_thread"):
            return {"ok": False, "error": "Widget document is no longer trusted."}
        try:
            url = f"codex://threads/{thread}"
            startfile = getattr(os, "startfile", None)
            if startfile is None and os.name != "nt":
                subprocess.run(["/usr/bin/open", url], check=True, timeout=10,
                               stdin=subprocess.DEVNULL, capture_output=True)
            elif startfile is not None:
                startfile(url)
            else:
                return {"ok": False, "error": "Codex opener is unavailable."}
            return {"ok": True}
        except (AttributeError, TypeError, OSError, subprocess.SubprocessError) as exc:
            return {"ok": False, "error": str(exc)[:120]}

    def save_ledger_csv(self, window, receipt) -> dict:
        authority = getattr(receipt, "authority", None)
        if (not isinstance(authority, BridgeAuthority) or self._shutdown_pending()
                or not authority.receipt_is_current(receipt, window, "save_ledger_csv")
                or window is not getattr(self, "reset_actions_window", None)):
            return {"ok": False, "error": "Settings window is no longer trusted."}
        try:
            status, _headers, body = ledger_service.http_response(
                ledger_service.EXPORT_PATH, {"range": ["all"], "format": ["csv"]})
        except Exception:
            return {"ok": False, "error": "Saved history export is unavailable."}
        if status != 200 or not any(name.lower() == "content-type" and value.startswith("text/csv")
                                    for name, value in _headers.items()):
            return {"ok": False, "error": "Saved history is unavailable or starting."}
        if window is None or not callable(getattr(window, "create_file_dialog", None)):
            return {"ok": False, "error": "Native file saving is unavailable."}
        try:
            selected, dialog_error = self._launch_settings_file_dialog(window, authority, receipt)
            if dialog_error:
                return dialog_error
            if isinstance(selected, (list, tuple)):
                selected = selected[0] if selected else None
            if not selected:
                return {"ok": False, "cancelled": True}
            target = Path(selected)
            with authority._lock:
                if (not authority.receipt_is_current_locked(receipt, window, "save_ledger_csv")
                        or self._shutdown_pending() or window is not self.reset_actions_window):
                    return {"ok": False, "error": "Settings window is no longer trusted."}
                target.write_bytes(body)
            return {"ok": True}
        except Exception:
            return {"ok": False, "error": "Could not save the CSV file."}

    def _launch_settings_file_dialog(self, window, authority, receipt):
        done = threading.Event()
        cancelled = threading.Event()
        outcome = {"selected": None, "error": None}

        def launch():
            try:
                with authority._lock:
                    if (cancelled.is_set() or self._shutdown_pending()
                            or window is not self.reset_actions_window
                            or not authority.receipt_is_current_locked(receipt, window, "save_ledger_csv")
                            or not authority.commit(receipt, window, "save_ledger_csv")):
                        outcome["error"] = {"ok": False, "error": "Settings window is no longer trusted."}
                        return
                # This callback is running on the WinForms GUI thread. No native
                # event can interleave between the receipt commit above and the
                # ShowDialog call, while the lock remains free for close revocation
                # during the modal dialog loop.
                self._settings_dialog_open = True
                try:
                    selected = window.create_file_dialog(
                        webview.FileDialog.SAVE,
                        save_filename="branchglance-ledger-all.csv",
                        file_types=("CSV files (*.csv)",),
                    )
                finally:
                    self._settings_dialog_open = False
                    pending, self._settings_close_pending = getattr(self, "_settings_close_pending", None), None
                    if pending is not None:
                        self._destroy_settings_child(pending)
                with authority._lock:
                    if (cancelled.is_set() or self._shutdown_pending()
                            or window is not self.reset_actions_window
                            or not authority.receipt_is_current_locked(receipt, window, "save_ledger_csv")):
                        outcome["error"] = {"ok": False, "error": "Settings window is no longer trusted."}
                    else:
                        outcome["selected"] = selected
            except Exception:
                outcome["error"] = {"ok": False, "error": "Could not open the CSV save dialog."}
            finally:
                done.set()

        native = getattr(window, "native", None)
        begin_invoke = getattr(native, "BeginInvoke", None) if native is not None else None
        if callable(begin_invoke):
            try:
                from System import Func, Object
                begin_invoke(Func[Object](launch))
            except Exception:
                return None, {"ok": False, "error": "Could not open the CSV save dialog."}
            if not done.wait(SETTINGS_DIALOG_WAIT_SECONDS):
                cancelled.set()
                return None, {"ok": False, "status": "retryable", "error": "The CSV dialog timed out. Try again."}
        else:
            launch()
        return outcome["selected"], outcome["error"]

    def _clear_closed_settings_reference(self, child):
        with self._lifecycle:
            if self.reset_actions_window is child:
                self.reset_actions_window = None

    # Opened from the widget's Settings page on Windows, the protected window has no frame of its
    # own: it sits exactly over the widget and follows it, so it reads as a page of Settings.
    def _settings_can_dock(self) -> bool:
        return (os.name == "nt" and bool(getattr(self, "notch_mode", False))
                and getattr(self, "_compact_notch_mode", None) in SETTINGS_DOCK_MODES
                and bool(getattr(self, "visible", False)) and not getattr(self, "minimized", False)
                and self._native_rect() is not None)

    def _dock_settings_child(self, child) -> None:
        """Runs on the GUI thread before the child is first shown."""
        try:
            native, owner = child.native, self.window.native
            native.Owner = owner
            native.TopMost = owner.TopMost
            hwnd = ctypes.c_void_p(native.Handle.ToInt64())
            user32 = ctypes.windll.user32
            user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
            user32.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
            # Through ShowInTaskbar the form would recreate its handle under WebView2.
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & ~WS_EX_APPWINDOW)
            dwmapi = getattr(ctypes.windll, "dwmapi", None)
            _set_dwm_attribute(dwmapi, hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND)
            _set_dwm_attribute(dwmapi, hwnd, DWMWA_BORDER_COLOR, DWMWA_COLOR_NONE)

            def follow(*_args):
                self._place_settings_child(native)

            def release(*_args):
                with suppress(Exception):
                    owner.LocationChanged -= follow
                    owner.SizeChanged -= follow
                self._forget_docked_settings(child)

            owner.LocationChanged += follow
            owner.SizeChanged += follow
            child.events.closed += release
            self._place_settings_child(native)
        except Exception:
            logging.getLogger(__name__).warning("Could not dock the settings page", exc_info=True)

    def _forget_docked_settings(self, child) -> None:
        if getattr(self, "_docked_settings_child", None) is child:
            self._docked_settings_child = None

    @_physical_coordinates()
    def _place_settings_child(self, native) -> None:
        with suppress(Exception):
            rect = self._native_rect()
            if rect is None:
                return
            left, top, width, height = rect
            user32 = ctypes.windll.user32
            room = _work_area(self._native_window_handle())[3] - top
            height = max(height, min(round(SETTINGS_DOCK_HEIGHT * self._selected_monitor()["scale"] * self.ui_scale), room))
            user32.SetWindowPos(ctypes.c_void_p(native.Handle.ToInt64()), None, left, top, width, height,
                                SWP_NOZORDER | SWP_NOACTIVATE | SWP_NOOWNERZORDER)

    def _close_docked_settings(self) -> None:
        if getattr(self, "_docked_settings_child", None) is not None:
            self._close_settings_child()

    def _close_settings_child(self) -> None:
        """Revoke the protected window's access now, then close it without waiting for the GUI.

        A window still being created loses its reservation, so its creation is refused or undone.
        """
        child = getattr(self, "_docked_settings_child", None) or getattr(self, "reset_actions_window", None)
        self._docked_settings_child = None
        authority = getattr(self, "_settings_bridge_authority", None)
        if authority is not None:
            self._revoke_settings_authority(authority)
        if child is None:
            return
        if getattr(self, "_settings_dialog_open", False):
            # The file dialog is modal and returns into this window; it closes after the dialog.
            self._settings_close_pending = child
            return
        self._destroy_settings_child(child)

    def _destroy_settings_child(self, child) -> None:
        def close():
            with suppress(Exception):
                child.hide()
            try:
                child.destroy()
            except Exception:
                logging.getLogger(__name__).warning("Could not close the settings page", exc_info=True)

        threading.Thread(target=close, name="widget-settings-close", daemon=True).start()

    def _close_settings_if_blank(self, child, authority) -> None:
        """A docked page has no frame to close it by, so one that never loads is closed here."""
        if getattr(self, "_docked_settings_child", None) is child and not authority.document_ready(child):
            logging.getLogger(__name__).warning("The settings page did not load")
            self._close_settings_child()

    def _create_settings_native_window(self, settings_api, authority, revoke_on_closing,
                                       clear_on_closed, register_child, token):
        """Initialize the pinned pywebview Window model, then bind guards before native creation."""
        gui = getattr(webview, "guilib", None)
        if gui is None:
            child = webview.create_window(
                "Resets, Claude and history", f"{RESET_ACTIONS_URL}#t={token}",
                width=SETTINGS_WINDOW_SIZE[0], height=SETTINGS_WINDOW_SIZE[1], min_size=(360, 360),
                resizable=True, background_color=SETTINGS_BACKGROUND, js_api=settings_api)
            if not register_child(child):
                with suppress(Exception):
                    child.destroy()
                return None
            child.events.before_show += lambda *_: self._install_native_authority(
                child, authority, settings=True)
            child.events.closing += revoke_on_closing
            child.events.closed += lambda *_: clear_on_closed(child)
            self._install_native_authority(child, authority, settings=True)
            return child

        # pywebview 6.2.1's public create_window creates native children before it
        # returns on a running GUI thread. Construct its Window model directly so
        # the synchronous before_show/closing hooks exist before guilib creates
        # BrowserForm, EdgeChrome and the first CoreWebView2 navigation.
        uid = "child_" + secrets.token_hex(4)
        docked = self._settings_can_dock()
        frame = ({"frameless": True, "easy_drag": False, "shadow": False, "x": 0, "y": 0}
                 if docked else {})
        child = webview.Window(
            uid, "Resets, Claude and history",
            f"{RESET_ACTIONS_URL}#t={token}" + ("&docked=1" if docked else ""),
            width=SETTINGS_WINDOW_SIZE[0], height=SETTINGS_WINDOW_SIZE[1], min_size=(360, 360),
            resizable=True, background_color=SETTINGS_BACKGROUND, js_api=settings_api, **frame)
        webview.windows.append(child)
        if not child._initialize(gui=gui, server=None):
            webview.windows.remove(child)
            return None
        child.events.before_show += lambda *_: self._install_native_authority(
            child, authority, settings=True)
        if docked:
            # Known before it exists, so hiding the widget while it loads closes it too.
            self._docked_settings_child = child
            child.events.before_show += lambda *_: self._dock_settings_child(child)
            # It covers the scaled widget, so it is scaled with it.
            child.events.before_show += lambda *_: self._apply_ui_scale(child)
        child.events.closing += revoke_on_closing
        child.events.closed += lambda *_: clear_on_closed(child)
        if not register_child(child):
            self._forget_docked_settings(child)
            with suppress(ValueError):
                webview.windows.remove(child)
            return None
        try:
            created = {"ok": False}
            completed = threading.Event()

            def create_on_gui():
                # Never raise out of this callback: under BeginInvoke it runs in the WinForms
                # message loop, where an exception would surface as an unhandled-exception dialog.
                # The calling thread re-raises it after completion and runs the normal cleanup.
                try:
                    created["ok"] = register_child(child, lambda: gui.create_window(child))
                except Exception as error:
                    created["ok"] = False
                    created["error"] = error
                finally:
                    completed.set()

            main_window = getattr(self, "window", None)
            main_native = getattr(main_window, "native", None) if main_window is not None else None
            begin_invoke = getattr(main_native, "BeginInvoke", None) if main_native is not None else None
            invoke_required = bool(getattr(main_native, "InvokeRequired", False)) if main_native is not None else False
            if callable(begin_invoke) and invoke_required:
                try:
                    from System import Func, Object
                    begin_invoke(Func[Object](create_on_gui))
                except Exception:
                    raise
                if not completed.wait(30.0):
                    raise TimeoutError("Settings native creation timed out")
            else:
                create_on_gui()
            if created.get("error") is not None:
                raise created["error"]
            if not created["ok"]:
                self._forget_docked_settings(child)
                with suppress(ValueError):
                    webview.windows.remove(child)
                return None
        except Exception:
            self._forget_docked_settings(child)
            with suppress(ValueError):
                webview.windows.remove(child)
            raise
        if docked:
            if not self._settings_can_dock():
                self._close_settings_child()
            else:
                timer = threading.Timer(SETTINGS_LOAD_SECONDS, self._close_settings_if_blank, (child, authority))
                timer.daemon = True
                timer.start()
        return child

    def _install_native_authority(self, window, authority, *, settings=False):
        """Install receipt, navigation and popup guards on the pinned Edge adapter pre-navigation."""
        if authority is None or authority._port is None:
            return
        native = getattr(window, "native", None)
        if native is None:
            if settings:
                self._revoke_settings_authority(authority)
            else:
                authority.revoke()
            return False
        adapter = getattr(native, "browser", None)
        try:
            if adapter is None:
                if settings:
                    self._revoke_settings_authority(authority)
                else:
                    authority.revoke()
                return False
            if authority.already_installed(window, adapter):
                return True
            webview_control = getattr(adapter, "webview", None)
            original_notify = getattr(adapter, "on_script_notify", None)
            original_ready = getattr(adapter, "on_webview_ready", None)
            if webview_control is None or original_notify is None or original_ready is None:
                if settings:
                    self._revoke_settings_authority(authority)
                else:
                    authority.revoke()
                return False
            operations = _SETTINGS_BRIDGE_OPERATIONS if settings else _MAIN_BRIDGE_OPERATIONS

            def guarded_notify(sender, args):
                try:
                    wire = json.loads(args.get_WebMessageAsJson())
                    if not isinstance(wire, list) or len(wire) != 3:
                        return
                    operation, encoded_params, value_id = wire
                    if (not isinstance(operation, str) or operation.startswith("_") or "." in operation
                            or not isinstance(value_id, str) or not re.fullmatch(r"[0-9eE+.-]{0,64}", value_id)):
                        return
                    params = json.loads(encoded_params)
                    if not isinstance(params, list):
                        return
                    core = sender.CoreWebView2
                    source_url = str(args.Source)
                    top_url = str(core.Source)
                    receipt, refusal, generation = authority.receive_status(
                        window, operation, source_url, top_url, operations)
                    if receipt is None:
                        if refusal in {"contended", "suspended"}:
                            self._dispatch_retryable_bridge_refusal(
                                window, authority, operation, params, value_id, source_url,
                                top_url, generation, operations)
                        return
                except Exception:
                    return
                self._dispatch_native_bridge_call(window, operation, params, value_id, receipt)

            def navigation_starting(_sender, args):
                target = str(args.Uri)
                trusted = authority.begin_navigation(target, getattr(args, "NavigationId", None))
                if trusted is True:
                    return
                args.Cancel = True
                if trusted is None:
                    return
                authority.cancel_navigation(getattr(args, "NavigationId", None))
                if (getattr(args, "IsUserInitiated", False)
                        and not getattr(args, "IsRedirected", False)
                        and _explicit_external_url(target)):
                    import webbrowser
                    webbrowser.open(target)

            def new_window_requested(sender, args):
                args.set_Handled(True)
                try:
                    top_url = str(sender.Source)
                except Exception:
                    return
                if not authority.allows_popup(window, top_url):
                    return
                target = str(args.get_Uri())
                if (getattr(args, "IsUserInitiated", False) and _explicit_external_url(target)):
                    import webbrowser
                    webbrowser.open(target)

            # CoreWebView2InitializationCompleted is subscribed in EdgeChrome.__init__.
            # Replace the adapter's popup callback before invoking its initializer;
            # that callback registers NewWindowRequested before it starts navigation.
            def guarded_ready(sender, args):
                if not args.IsSuccess:
                    if settings:
                        self._revoke_settings_authority(authority)
                    else:
                        authority.revoke()
                    return original_ready(sender, args)
                adapter.on_new_window_request = new_window_requested
                original_load_url = adapter.load_url

                def activate_before_initial_navigation(target):
                    if not authority.activate(window, adapter, str(target)):
                        return None
                    return original_load_url(target)

                adapter.load_url = activate_before_initial_navigation
                return original_ready(sender, args)

            def navigation_completed(sender, args):
                try:
                    authority.complete_navigation(args.NavigationId, args.IsSuccess,
                                                  str(sender.CoreWebView2.Source))
                except Exception:
                    return

            webview_control.WebMessageReceived -= original_notify
            webview_control.WebMessageReceived += guarded_notify
            adapter.on_script_notify = guarded_notify
            webview_control.NavigationStarting += navigation_starting
            webview_control.NavigationCompleted += navigation_completed
            webview_control.CoreWebView2InitializationCompleted -= original_ready
            webview_control.CoreWebView2InitializationCompleted += guarded_ready
            if not authority.install(window, adapter):
                if settings:
                    self._revoke_settings_authority(authority)
                else:
                    authority.revoke()
                return False
            return True
        except Exception:
            if settings:
                self._revoke_settings_authority(authority)
            else:
                authority.revoke()
            return False

    def _revoke_settings_authority(self, authority):
        with self._lifecycle:
            with self._reset_actions_lock:
                token = getattr(authority, "settings_token", None)
                if (token is None or self._settings_bridge_authority is not authority
                        or self._reset_actions_token != token):
                    authority.revoke()
                    return
                self._reset_actions_token = None
                reservation = self._settings_child_reservation
                if reservation is not None and reservation.authority is authority:
                    self._settings_child_reservation = None
                    if self.reset_actions_window is reservation.window:
                        self.reset_actions_window = None
                server_module.clear_settings_token(token, authority.revoke)

    def _dispatch_native_bridge_call(self, window, operation, params, value_id, receipt):
        """Resolve only allowlisted top-level operations and carry native receipt to execution."""
        authority = receipt.authority
        api = getattr(window, "_js_api", None)

        def run():
            try:
                if operation in _RECEIPTED_OPERATIONS:
                    if operation == "queue_message":
                        callback = getattr(api, "_queue_message", None)
                        result = callback(*params, receipt, window) if callback else {"ok": False, "error": "Queue is unavailable."}
                    elif operation == "open_thread":
                        callback = getattr(api, "_open_thread", None)
                        result = callback(*params, receipt, window) if callback else {"ok": False, "error": "Open in Codex is unavailable."}
                    elif operation in ("reset_offer", "reset_use", "reset_manage"):
                        callback = getattr(api, "_" + operation, None)
                        result = callback(*params, receipt, window) if callback else {"ok": False, "error": "Resets are unavailable."}
                    elif operation == "open_reset_actions":
                        callback = getattr(api, "_open_reset_actions", None)
                        result = callback(receipt, window) if callback else False
                    else:
                        callback = getattr(api, "_save_ledger_csv", None)
                        result = callback(receipt, window) if callback else {"ok": False, "error": "Native file saving is unavailable."}
                else:
                    method = getattr(api, operation, None)
                    if method is None or operation.startswith("_") or "." in operation:
                        return
                    if not authority.commit(receipt, window, operation):
                        return
                    result = method(*params)
            except Exception:
                result = {"ok": False, "error": "Native action could not be completed."}
            if not authority.receipt_is_current(receipt, window, operation):
                return
            self._schedule_native_reply(window, operation, value_id, result)

        threading.Thread(target=run, name="widget-native-bridge", daemon=True).start()

    def _dispatch_retryable_bridge_refusal(self, window, authority, operation, params, value_id,
                                           source_url, top_url, generation, operations):
        def reply_if_current():
            deadline = time.monotonic() + BRIDGE_REFUSAL_DEADLINES.get(operation, 10.0)
            while True:
                state = authority.retryable_state(window, operation, source_url, top_url,
                                                  generation, operations)
                if state == "current":
                    self._schedule_native_reply(window, operation, value_id,
                                                {"ok": False, "status": "retryable",
                                                 "error": "The widget is busy. Try again."})
                    return
                if state == "stale" or time.monotonic() >= deadline:
                    return
                time.sleep(min(0.025, max(0, deadline - time.monotonic())))

        threading.Thread(target=reply_if_current, name="widget-bridge-retry", daemon=True).start()

    @staticmethod
    def _native_bridge_callback_script(operation, value_id, result):
        operation_key = json.dumps(operation)
        id_key = json.dumps(value_id)
        payload = json.dumps({"value": json.dumps(result, ensure_ascii=True)}, ensure_ascii=True)
        return ("(()=>{const cb=window.pywebview?._returnValuesCallbacks?.[" + operation_key
                + "]?.[" + id_key + "];if(typeof cb===\"function\")cb(" + payload + ");})();")

    @staticmethod
    def _schedule_native_reply(window, operation, value_id, result):
        """Post the response asynchronously to the GUI thread; never wait there for script completion."""
        try:
            from System import Func, Object
            native = window.native
            adapter = native.browser
            script = WidgetApp._native_bridge_callback_script(operation, value_id, result)
            native.BeginInvoke(Func[Object](lambda: adapter.webview.ExecuteScriptAsync(script)))
        except Exception:
            return

    def _startup_step(self, action):
        """Run one startup acquisition unless a shutdown was requested; serialized with quit()."""
        with self._lifecycle:
            if self.quitting or self._shutdown_requested.is_set():
                raise _StartupCancelled
            return action()

    def _finish_cancelled_startup(self) -> None:
        thread = self._maintenance_thread
        if thread is not None:
            thread.join(10)  # quit() releases everything acquired before the cancellation
        else:
            self.quit()

    def _tray_ready(self, icon) -> None:
        """pystray setup hook: show the icon, then report startup policy problems once."""
        icon.visible = True
        warnings = product.startup_policy_warnings()
        if self._appdata_redirected in (True, "redirected", "unknown") and not self._policy_notice_shown:
            self._policy_notice_shown = True
            with suppress(Exception):
                icon.notify("Branchglance may not see settings created by another app's terminal.", product.PRODUCT)
        if warnings and not self._policy_notice_shown:
            self._policy_notice_shown = True
            text = "Provider settings problem: " + "; ".join(warnings)
            with suppress(Exception):
                icon.notify(text[:250], product.PRODUCT)

    def _start_tray(self) -> None:
        inspection_menu = pystray.Menu(
            self._inspection_hotkey_menu_item("ctrl_shift_t", "Ctrl+Shift+T"),
            self._inspection_hotkey_menu_item("ctrl_alt_t", "Ctrl+Alt+T"),
            self._inspection_hotkey_menu_item("off", "Off"),
        )
        menu = pystray.Menu(
            pystray.MenuItem("Show / hide", self.toggle, default=True),
            pystray.MenuItem("Inspection shortcut", inspection_menu),
            pystray.MenuItem("Refresh", self.show),
            pystray.MenuItem("Quit", self.quit),
        )
        self.tray = pystray.Icon("branchglance", self.icon_image(), "Branchglance", menu)
        tray = self.tray
        threading.Thread(target=lambda: tray.run(setup=self._tray_ready), daemon=True).start()

    def run(self) -> None:
        # Installed storage must not be redirected (junctions into TokenTracker or
        # the legacy WebView2 profile); refuse before anything is written.
        try:
            try:
                product.validate_storage()
                self._webview_storage = product.prepare_webview_storage(product.webview_storage_path())
            except product.StorageRedirectedError as exc:
                show_message(product.PRODUCT, "Branchglance did not start because its data folder is "
                             f"redirected to another location, which it will not modify:\n\n{exc}")
                return
            if not self.claim_instance():
                return
            if not agent_links.initialize_receipt_inbox():
                logging.getLogger(__name__).warning("Receipt inbox unavailable; Codex link receipts are disabled")
            # The policy is already loaded by LimitResetService.__init__. The
            # control listener is now bound, so a waiting installer can safely
            # discover and stop this instance.
            self._release_startup_install_mutex()
            try:
                self._run_claimed()
            except _StartupCancelled:
                self._finish_cancelled_startup()
        finally:
            self._release_startup_install_mutex()

    def _release_startup_install_mutex(self) -> None:
        handle, self._startup_install_mutex = self._startup_install_mutex, None
        if handle is not None:
            product.release_secured_mutex(handle)

    def _run_claimed(self) -> None:
        if not self._startup_step(self.start_http):
            with suppress(OSError):
                self.control.close()
            self._remove_control_nonce()
            show_message(product.PRODUCT, "Branchglance could not start because its page server port "
                         f"({HTTP_PORT}) is in use by another program. If another Branchglance instance "
                         "is running, quit it from its tray icon and start Branchglance again.")
            return
        self._bridge_authority.enable(self.server.server_address[1])
        self._startup_step(self.limit_reset.start)
        self._startup_step(self.ledger.start)
        self._startup_step(self._create_main_window)
        self._startup_step(self._start_tray)
        storage = self._startup_step(lambda: self._webview_storage)
        apply_webview2_memory_arguments()
        webview.start(gui="edgechromium", debug=False, private_mode=False, storage_path=str(storage),
                      icon=str(product.brand_icon_path()))

    def _create_main_window(self) -> None:
        window_width, window_height, x, y = self.initial_bounds()
        self.window = webview.create_window(
            "Branchglance",
            f"http://{HTTP_HOST}:{HTTP_PORT}/runway.html",
            width=window_width,
            height=window_height,
            x=x,
            y=y,
            hidden=self.start_hidden,
            background_color="#0b0c0e",
            frameless=True,
            transparent=True,
            easy_drag=False,
            on_top=True,
            resizable=True,
            min_size=(min(round(300 * self.ui_scale), window_width),
                      min(round(66 * self.ui_scale) if self.compact_profile else NOTCH_COLLAPSED_HEIGHT, window_height)
                      if self.notch_mode else 100),
            js_api=WindowApi(self.minimize, self.toggle_maximize, self.hide, self.size, self.resize,
                             self.fit_opening_size, self.set_notch, self.get_monitors, self.select_monitor, self.recenter,
                             self.begin_drag, self.end_drag, on_lock=self.set_widget_lock,
                             on_get_lock=self.get_widget_lock, on_reset_actions=self._open_reset_actions_from_bridge,
                             on_keep_open=self.set_keep_open, on_get_keep_open=self.get_keep_open,
                             on_pointer_over=self.pointer_over,
                             on_compact_profile=lambda: self.compact_profile,
                             on_set_monitor_name=self.set_monitor_name,
                             on_get_inspection_hotkey=self.get_inspection_hotkey,
                             on_set_inspection_hotkey=self.set_inspection_hotkey,
                             on_queue_message=self.queue_message, on_open_thread=self.open_thread,
                             on_reset_offer=self.reset_offer, on_reset_use=self.reset_use,
                             on_reset_manage=self.reset_manage),
        )
        self.window.events.before_show += self._set_native_background_fallback
        self.window.events.before_show += lambda *_: self._install_native_authority(
            self.window, self._bridge_authority, settings=False)
        if self.notch_mode:
            self.window.events.before_show += self._scale_main_window
        self.window.events.before_show += self._hold_page_size
        self.window.events.before_show += self._see_through_main_window
        self.window.events.loaded += self._mark_see_through
        self.window.events.closing += self.on_closing
        # The native Handle does not exist until the GUI backend has loaded.
        self.window.events.loaded += self.apply_native_window_region
        # Resizing recreates the visible bounds, so keep the HWND region aligned.
        self.window.events.resized += self.apply_native_window_region
        # OS-driven state changes (Win+Up, taskbar, snap) keep the flags honest.
        self.window.events.maximized += self.on_maximized
        self.window.events.minimized += self.on_minimized
        self.window.events.restored += self.on_restored
        self.window.events.moved += self.on_moved
        self.window.events.resized += self.on_bounds_resized
        self.window.events.loaded += self.restore_saved_placement
        if self._recenter_on_start:
            self.window.events.loaded += self._recenter_after_start
        self.window.events.loaded += self._mark_window_loaded


def _debug_report_target(path: str) -> Path:
    """The installed launcher starts the app inside its release folder, where any extra file
    makes the next launch reject the release, so relative paths go to Downloads instead."""
    target = Path(path)
    if not product.is_frozen() or target.is_absolute():
        return target
    # A drive- or root-relative path (C:report.md, or one starting with a backslash) is not absolute,
    # but joining it would replace the Downloads prefix and land on the release drive, so drop its anchor.
    if target.anchor:
        target = target.relative_to(target.anchor)
    downloads = Path.home() / "Downloads"
    return (downloads if downloads.is_dir() else Path.home()) / target


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description="Run the Branchglance widget")
    parser.add_argument("--background", action="store_true", help="start hidden in the tray")
    parser.add_argument("--recenter", action="store_true",
                        help="recenter the widget once on startup")
    parser.add_argument("--debug-report", nargs="?", const=debug_report.DEFAULT_OUTPUT, metavar="PATH",
                        help="write a privacy-filtered debug report to PATH and exit")
    parser.add_argument("--install-handoff", help=argparse.SUPPRESS)
    parser.add_argument("--redirect-relaunch", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--launcher-appdata-ok", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--launcher-appdata-unknown", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.debug_report is not None:
        # CLI only: no UI, no instance lock. Writes a file; the frozen app has no console to print to.
        raise SystemExit(debug_report.write_cli(_debug_report_target(args.debug_report), port=HTTP_PORT))
    debug_report.install_handler()
    with suppress(Exception):
        from . import memory_diagnostics
        memory_diagnostics.start_if_requested()
    # Wait for any setup transaction before taking the Instance lock or loading
    # provider policy. A timeout exits quietly so repeated Start-menu clicks do
    # not leave message-box processes behind.
    install_handle = None
    install_status = "busy"
    handoff_valid = False
    if args.install_handoff:
        handoff_valid = product.consume_install_handoff(args.install_handoff)
        if not handoff_valid:
            logging.getLogger(__name__).warning("Rejected invalid or expired install handoff; startup refused")
            raise SystemExit(2)
    if handoff_valid:
        # Bypass is accepted only while the owner that wrote the one-use marker
        # still holds Install; an invalid or stale token exited above.
        probe_handle, probe_status = claim_install_mutex(timeout=0)
        if probe_status == "busy":
            install_status = "acquired"
        elif probe_status == "acquired":
            install_handle, install_status = probe_handle, probe_status
    if install_status != "acquired":
        install_handle, install_status = claim_install_mutex()
    if install_status != "acquired":
        logging.getLogger(__name__).warning("Install mutex unavailable (%s); exiting without UI", install_status)
        return
    instance_handle = None
    product.set_app_user_model_id()
    try:
        instance_handle, status = claim_instance_mutex()
        if status == "busy":
            product.release_secured_mutex(install_handle)
            install_handle = None
            if not WidgetApp.notify_existing():
                show_message(product.PRODUCT, "Branchglance is already running; its control endpoint did not respond.")
            return
        if status == "failed":
            product.release_secured_mutex(install_handle)
            install_handle = None
            show_message(product.PRODUCT, "Branchglance could not check whether it is already running, "
                         "so it did not start. Try again in a moment.")
            return
        if status == "abandoned":
            recover_abandoned_instance()
        global _INSTANCE_HANDLE
        _INSTANCE_HANDLE = instance_handle  # held until the process exits
        redirected = ("unknown" if args.launcher_appdata_unknown else "not_redirected"
                      if args.launcher_appdata_ok or not product.is_frozen() else product.appdata_probe()[0])
        if redirected == "unknown":
            logging.getLogger(__name__).warning("AppData redirection probe is unknown; continuing with notice")
        app = WidgetApp(start_hidden=args.background, recenter_on_start=args.recenter)
        app._appdata_redirected = redirected
        app._startup_install_mutex = install_handle
        install_handle = None  # ownership transferred; WidgetApp releases after control bind
        app.run()
    finally:
        if install_handle is not None:
            product.release_secured_mutex(install_handle)


if __name__ == "__main__":
    main()
