"""Bounded, content-free Claude Code quota status-line projection."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import stat
import threading
import queue
from contextlib import contextmanager
from pathlib import Path

from . import product
from .product import is_finite_number as _number
from .timeutil import parse_iso_epoch

MAX_BYTES = 65536
FILENAME = "claude-statusline.json"
CLI_FILENAME = "claude-cli-limits.json"
WINDOWS = ("five_hour", "seven_day")
DURATIONS = {"five_hour": 18000, "seven_day": 604800}
SKEW = 300
DEADLINE_SECONDS = 1.5



def _check_path(path, *, allow_missing=False, directory=None):
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        if allow_missing:
            return None
        raise
    if product.info_is_reparse(info):
        raise OSError("reparse point refused")
    if directory is True and not stat.S_ISDIR(info.st_mode):
        raise OSError("not a directory")
    if directory is False and (not stat.S_ISREG(info.st_mode) or getattr(info, "st_nlink", 1) != 1):
        raise OSError("not a safe regular file")
    return info


_WINDOWS_FILE_API = None
_WINDOWS_FILE_API_LOCK = threading.Lock()


def _windows_file_api():
    """Build the kernel32 bindings and the file-information struct once per process.

    ctypes.POINTER caches every struct class it sees for the life of the process, so
    defining the struct per call retained a new class on each guarded open.
    """
    global _WINDOWS_FILE_API
    with _WINDOWS_FILE_API_LOCK:
        if _WINDOWS_FILE_API is None:
            import ctypes
            from ctypes import wintypes

            class Info(ctypes.Structure):
                _fields_ = [("attributes", wintypes.DWORD), ("creation", wintypes.FILETIME),
                            ("access", wintypes.FILETIME), ("write", wintypes.FILETIME),
                            ("volume", wintypes.DWORD), ("size_high", wintypes.DWORD),
                            ("size_low", wintypes.DWORD), ("links", wintypes.DWORD),
                            ("index_high", wintypes.DWORD), ("index_low", wintypes.DWORD)]

            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                           wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
            kernel.CreateFileW.restype = wintypes.HANDLE
            kernel.GetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.POINTER(Info)]
            kernel.GetFileInformationByHandle.restype = wintypes.BOOL
            kernel.CloseHandle.argtypes = [wintypes.HANDLE]
            _WINDOWS_FILE_API = (kernel, Info)
        return _WINDOWS_FILE_API


def _windows_open(path, access, share, disposition, directory=False):
    import ctypes
    from ctypes import wintypes
    kernel, Info = _windows_file_api()
    flags = 0x00200000 | (0x02000000 if directory else 0)  # OPEN_REPARSE_POINT, BACKUP_SEMANTICS
    handle = kernel.CreateFileW(str(path), access, share, None, disposition, flags, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    info = Info()
    if not kernel.GetFileInformationByHandle(handle, ctypes.byref(info)):
        error = ctypes.get_last_error(); kernel.CloseHandle(handle); raise ctypes.WinError(error)
    if info.attributes & 0x400 or bool(info.attributes & 0x10) != directory or (not directory and info.links != 1):
        kernel.CloseHandle(handle)
        raise OSError("unsafe file handle")
    return handle


@contextmanager
def _guard_directories(path, create=False):
    path = Path(os.path.abspath(path))
    chain = list(reversed((path, *path.parents)))
    handles = []
    try:
        for part in chain:
            info = _check_path(part, allow_missing=create, directory=True)
            if info is None:
                part.mkdir()
                _check_path(part, directory=True)
            if os.name == "nt":
                # Denying delete sharing pins each ancestor until the operation ends.
                handles.append(_windows_open(part, 0x81, 3, 3, directory=True))
                _check_path(part, directory=True)
        yield
    finally:
        if os.name == "nt":
            import ctypes
            for handle in reversed(handles):
                ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(handle))


@contextmanager
def _open_checked(path, *, write=False, create=False):
    path = Path(path)
    _check_path(path, allow_missing=create, directory=False)
    if os.name == "nt":
        import msvcrt
        access = 0x80000000 | (0x40000000 if write else 0)
        handle = _windows_open(path, access, 3, 4 if create else 3)
        try:
            fd = msvcrt.open_osfhandle(handle, os.O_BINARY | (os.O_RDWR if write else os.O_RDONLY))
        except Exception:
            import ctypes
            ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(handle))
            raise
    else:
        flags = (os.O_RDWR if write else os.O_RDONLY) | getattr(os, "O_NOFOLLOW", 0)
        if create:
            flags |= os.O_CREAT
        fd = os.open(path, flags, 0o600)
    with os.fdopen(fd, "r+b" if write else "rb") as stream:
        path_info = _check_path(path, directory=False)
        handle_info = os.fstat(stream.fileno())
        if handle_info.st_nlink != 1 or not os.path.samestat(path_info, handle_info):
            raise OSError("file identity changed")
        yield stream

def _reset(value):
    if _number(value):
        return float(value) if value > 0 else None
    if not isinstance(value, str):
        return None
    return parse_iso_epoch(value, naive="reject")


def parse(payload, now=None):
    if not isinstance(payload, dict) or not isinstance(payload.get("rate_limits"), dict):
        return {}
    result = {}
    now = time.time() if now is None else now
    for name in WINDOWS:
        value = payload["rate_limits"].get(name)
        if not isinstance(value, dict):
            continue
        used, reset = value.get("used_percentage"), _reset(value.get("resets_at"))
        if _number(used) and 0 <= used <= 100 and reset is not None and now - SKEW <= reset <= now + DURATIONS[name] + SKEW:
            result[name] = {"used_percentage": used, "resets_at": reset, "receivedAt": now}
    return result


def parse_live_usage(payload, *, observed_at):
    """Normalize an offline live-usage response without assigning identity.

    The caller must bind the result to a verified credential generation before
    publication or use for actions. A missing or contradictory limit never
    becomes zero usage.
    """
    if not isinstance(payload, dict) or not _number(observed_at):
        return {}
    limits = payload.get("limits")
    malformed_limits = limits is not None and not isinstance(limits, list)
    result = {}
    for name, kind in (("five_hour", "session"), ("seven_day", "weekly_all")):
        item = payload.get(name)
        if not isinstance(item, dict):
            continue
        used = item.get("utilization")
        raw_reset = item.get("resets_at")
        if used is not None and (not _number(used) or not 0 <= used <= 100):
            continue
        reset = _reset(raw_reset) if isinstance(raw_reset, str) else None
        if raw_reset is not None and (reset is None or not observed_at - SKEW <= reset <= observed_at + DURATIONS[name] + SKEW):
            continue
        # 0% with no reset time is a window that has not started (as after a reset); any other
        # figure without one is unusable.
        unstarted = used == 0 and raw_reset is None
        usable = used is not None and (reset is not None or unstarted) and not malformed_limits
        for limit in limits if isinstance(limits, list) else ():
            if not isinstance(limit, dict) or limit.get("kind") != kind:
                continue
            limit_used, limit_reset = limit.get("percent"), limit.get("resets_at")
            checked_reset = _reset(limit_reset) if isinstance(limit_reset, str) else None
            agrees = (limit_reset is None if unstarted else
                      checked_reset is not None and reset is not None and abs(checked_reset - reset) <= 60)
            if not _number(limit_used) or used is None or limit_used != used or not agrees:
                usable = False
        result[name] = {"used_percentage": used, "resets_at": reset,
                        "receivedAt": observed_at, "source": "claude-live-usage",
                        "crossCheckPassed": usable, "actionUsable": False}
    return result


def read(path, now=None, max_age=None, *, source="claude-statusline", include_org=False):
    path = Path(os.path.abspath(path))
    now = time.time() if now is None else now
    try:
        with _guard_directories(Path(path).parent), _open_checked(Path(path), write=False) as file:
            raw = file.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            return {}
        data = json.loads(raw)
        if not isinstance(data, dict) or data.get("source") != source:
            return {}
        if source == "claude-cli":
            fingerprint = data.get("identityFingerprint")
            if (not isinstance(fingerprint, str) or len(fingerprint) != 64
                    or any(c not in "0123456789abcdef" for c in fingerprint)):
                return {}  # Legacy generation-free samples cannot be rebound safely.
        result = {}
        for name in WINDOWS:
            window = data.get(name)
            if not isinstance(window, dict):
                continue
            used, reset, received = window.get("used_percentage"), window.get("resets_at"), window.get("receivedAt")
            if not (_number(used) and 0 <= used <= 100 and _number(reset) and reset > 0 and _number(received) and received - SKEW <= reset <= received + DURATIONS[name] + SKEW):
                continue
            if received > now + 60 or (max_age is not None and now - received > max_age):
                continue
            result[name] = {"used_percentage": used, "resets_at": reset, "receivedAt": received, "src": source}
        if include_org and source == "claude-cli" and result:
            result["identityFingerprint"] = data["identityFingerprint"]
            result["identityGeneration"] = data.get("identityGeneration")
        return result
    except (OSError, ValueError, TypeError, OverflowError, RecursionError):
        return {}


def write(windows, root=None, now=None, deadline=None, *, filename=FILENAME, source="claude-statusline", org_id=None, identity_generation=None, identity_fingerprint=None):
    """Serialize writers using a verified, non-following lock handle."""
    if (filename, source) not in ((FILENAME, "claude-statusline"), (CLI_FILENAME, "claude-cli")):
        raise ValueError("unsupported Claude sample store")
    if source == "claude-cli" and (not isinstance(org_id, str) or not org_id.strip()):
        raise ValueError("CLI sample requires an organization")
    if source == "claude-cli" and (not isinstance(identity_fingerprint, str) or len(identity_fingerprint) != 64
                                    or any(c not in "0123456789abcdef" for c in identity_fingerprint)):
        raise ValueError("CLI sample requires an account fingerprint")
    root = Path(os.path.abspath(root if root is not None else product.state_root()))
    now = time.time() if now is None else now
    checked = {}
    for name in WINDOWS:
        value = windows.get(name) if isinstance(windows, dict) else None
        if not isinstance(value, dict):
            continue
        used, reset, received = value.get("used_percentage"), value.get("resets_at"), value.get("receivedAt")
        if (_number(used) and 0 <= used <= 100 and _number(reset) and _number(received)
                and received <= now + 60 and received - SKEW <= reset <= received + DURATIONS[name] + SKEW):
            checked[name] = {"used_percentage": used, "resets_at": reset, "receivedAt": received}
    if not checked:
        return
    windows = checked
    deadline = time.monotonic() + DEADLINE_SECONDS if deadline is None else deadline
    with _guard_directories(root, create=True):
        with _open_checked(root / ("claude-cli-limits.lock" if source == "claude-cli" else "claude-statusline.lock"), write=True, create=True) as lock:
            while True:
                if time.monotonic() >= deadline:
                    raise TimeoutError("statusline deadline")
                try:
                    if os.name == "nt":
                        import msvcrt
                        lock.seek(0)
                        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    time.sleep(min(0.02, max(0, deadline - time.monotonic())))
            try:
                if time.monotonic() >= deadline:
                    raise TimeoutError("statusline deadline")
                _write_locked(windows, root, now, filename=filename, source=source, org_id=org_id, identity_generation=identity_generation, identity_fingerprint=identity_fingerprint)
            finally:
                if os.name == "nt":
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(lock, fcntl.LOCK_UN)


def _write_locked(windows, root=None, now=None, *, filename=FILENAME, source="claude-statusline", org_id=None, identity_generation=None, identity_fingerprint=None):
    now = time.time() if now is None else now
    root = Path(root) if root is not None else product.state_root()
    path = root / filename
    previous = read(path, now, source=source, include_org=source == "claude-cli")
    if source == "claude-cli":
        old_fingerprint = previous.pop("identityFingerprint", None)
        previous.pop("identityGeneration", None)
        if old_fingerprint != identity_fingerprint:
            previous = {}
    windows = {name: dict(value) for name, value in windows.items() if name in WINDOWS}
    for name, old in previous.items():
        windows.setdefault(name, old)
    for name, current in windows.items():
        old = previous.get(name)
        if source == "claude-cli":
            continue
        if old and abs(old["resets_at"] - current["resets_at"]) <= 60:
            if old["used_percentage"] >= current["used_percentage"]:
                windows[name] = old
        elif old and old["resets_at"] > current["resets_at"] and old["resets_at"] > now:
            windows[name] = old
    _check_path(path, allow_missing=True, directory=False)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=root, prefix=".claude-statusline-", delete=False) as file:
            temp = file.name
            _check_path(Path(temp), directory=False)
            if not os.path.samestat(os.fstat(file.fileno()), os.lstat(temp)):
                raise OSError("temporary file changed")
            json.dump({"source": source, **({"identityFingerprint": identity_fingerprint} if source == "claude-cli" else {}), **windows}, file, separators=(",", ":"), allow_nan=False)
        _check_path(path, allow_missing=True, directory=False)
        _check_path(Path(temp), directory=False)
        os.replace(temp, path)
        temp = None
    finally:
        if temp:
            try:
                os.unlink(temp)
            except OSError:
                pass


def _read_stdin(deadline):
    result = queue.Queue(maxsize=1)
    def read_input():
        try:
            chunks, remaining = [], MAX_BYTES + 1
            while remaining:
                chunk = os.read(sys.stdin.fileno(), remaining)
                if not chunk:
                    break
                chunks.append(chunk)
                remaining -= len(chunk)
            result.put_nowait(b"".join(chunks))
        except Exception:
            result.put_nowait(None)
    threading.Thread(target=read_input, daemon=True).start()
    try:
        return result.get(timeout=max(0, deadline - time.monotonic()))
    except queue.Empty:
        return None


def main():
    deadline = time.monotonic() + DEADLINE_SECONDS
    line = ""
    try:
        raw = _read_stdin(deadline)
        if raw is None or time.monotonic() >= deadline:
            return 0
        windows = parse(json.loads(raw)) if len(raw) <= MAX_BYTES else {}
        if windows:
            write(windows, deadline=deadline)
            parts = [("5h" if name == "five_hour" else "wk") + " " + str(round(windows[name]["used_percentage"])) + "%" for name in WINDOWS if name in windows]
            line = "  ".join(parts)
    except TimeoutError:
        return 0
    except Exception:
        pass
    try:
        print(line)
    except Exception:
        pass
    return 0



def sample_paths(root=None, environ=None):
    """Real state path and the equivalent Claude MSIX redirected path."""
    env = os.environ if environ is None else environ
    root = Path(root) if root is not None else product.state_root()
    paths = [root / FILENAME]
    local = Path(env.get("LOCALAPPDATA") or product.local_app_data(env))
    try:
        relative = root.relative_to(local)
    except ValueError:
        return paths
    paths.append(local / "Packages" / "Claude_pzs8sxrjxfjjc" / "LocalCache" / "Local" / relative / FILENAME)
    return paths


def choose(a, b, now):
    """Select by window identity, usage, and observation time."""
    if not a:
        return b
    if not b:
        return a
    if abs(a["resets_at"] - b["resets_at"]) <= 60:
        av, bv = a["used_percentage"], b["used_percentage"]
        if av is None: return b if bv is not None else a
        if bv is None: return a
        if av == bv:
            return b if b["receivedAt"] > a["receivedAt"] else a
        return a if av >= bv else b
    return a if a["resets_at"] > b["resets_at"] else b


# The newest account-bound reading seen this run, per (account fingerprint, window). After a
# limit drops (a used reset), it stops an older reading from bringing the old number back.
_BOUND_SEEN = {}
_BOUND_LOCK = threading.Lock()


def select(name, other, bound, now, account=None):
    """The reading to show for one window.

    bound readings are usage responses tied to the current account (Claude Code's cache, the live
    API): in one window the newest observation wins, even when it is lower. The other sources
    (status line, greeting output) carry no trustworthy server time, so they can only raise it,
    and only when observed later. Without a bound reading the higher usage wins, as in choose().
    A bound reading with no reset time (0%, window not started) clears every older reading.
    """
    with _BOUND_LOCK:
        seen = _BOUND_SEEN.get((account, name))
        cleared = set(seen.get("cleared", ())) if seen else set()
        clear = max((s for s in (*bound, seen) if s and s["resets_at"] is None), key=lambda s: s["receivedAt"], default=None)
        if clear:
            # The windows it cleared stay cleared, even when an idle session reports one again later.
            cleared = {r for s in (clear, seen) if s for r in s.get("cleared", ())}
            cleared.update(s["resets_at"] for s in (*other, *bound, seen)
                           if s and s["resets_at"] is not None and s["receivedAt"] < clear["receivedAt"])
            def newer(s):
                return bool(s) and s["resets_at"] is not None and s["receivedAt"] >= clear["receivedAt"]
            other = [s for s in other if newer(s) and not any(abs(s["resets_at"] - r) <= 60 for r in cleared)]
            bound = [s for s in bound if newer(s)]
            seen = seen if newer(seen) else None
            clear = {**clear, "cleared": tuple(cleared)}
            if account and not seen:
                _BOUND_SEEN[(account, name)] = clear
        samples = [sample for sample in (*other, *bound) if sample]
        if not samples and not seen:
            return clear
        window = max(sample["resets_at"] for sample in (*samples, seen) if sample)
        def same(sample):
            return bool(sample) and abs(window - sample["resets_at"]) <= 60 and sample["used_percentage"] is not None
        trusted = [sample for sample in (*bound, seen) if same(sample)]
        anchor = max(trusted, key=lambda s: (s["receivedAt"], s["used_percentage"]), default=None)
        if anchor and account:
            _BOUND_SEEN[(account, name)] = {**anchor, "cleared": tuple(r for r in cleared if r > now)}
    if anchor is None:
        best = None
        for sample in samples:
            best = choose(best, sample, now)
        return best
    raised = [sample for sample in other if same(sample) and sample["receivedAt"] > anchor["receivedAt"]
              and sample["used_percentage"] >= anchor["used_percentage"]]
    return max(raised, key=lambda s: (s["used_percentage"], s["receivedAt"]), default=anchor)


def merge_usage(desktop, paths=None, now=None, max_age=600, *, org_id=None, cli_path=None, identity_generation=None, identity_fingerprint=None, extra_samples=None):
    """extra_samples are windows the caller has already bound to the current account."""
    now = time.time() if now is None else now
    result = dict(desktop)
    samples = [read(path, now=now) for path in (sample_paths() if paths is None else paths)]
    bound = [sample for sample in extra_samples or () if sample]
    cli = read(cli_path or product.state_root() / CLI_FILENAME, now=now, source="claude-cli", include_org=True)
    if (cli and isinstance(org_id, str) and org_id.strip() and isinstance(identity_generation, str)
            and identity_generation and isinstance(identity_fingerprint, str)
            and cli.get("identityFingerprint") == identity_fingerprint):
        samples.append(cli)
    selected_times = []
    readings = {}
    for name, key in (("five_hour", "fiveHour"), ("seven_day", "weekly")):
        reset, used, observed = desktop.get(key), desktop.get(key + "Percent"), desktop.get("observedAt")
        best = None
        if _number(reset) and _number(observed) and observed <= now + 60 and (used is None or _number(used)):
            best = {"resets_at": reset, "used_percentage": used, "receivedAt": observed}
        best = select(name, [best, *(sample.get(name) for sample in samples)],
                      [sample.get(name) for sample in bound], now, identity_fingerprint)
        if best:
            result["_" + key + "Selected"] = True
            if "src" in best:
                # Raw values of the chosen sample, for limit_readings only; callers must remove _readings.
                readings["5h" if name == "five_hour" else "week"] = {
                    "used": best["used_percentage"], "resets_at": best["resets_at"],
                    "receivedAt": best["receivedAt"], "src": best["src"]}
            open_window = best["resets_at"] is None or best["resets_at"] > now
            result[key] = best["resets_at"] if open_window else None
            result[key + "Percent"] = (best["used_percentage"] if best["used_percentage"] is not None and open_window
                                        and now - best["receivedAt"] <= max_age else None)
            if best["resets_at"] is None:
                result.pop("lastKnown" + key[0].upper() + key[1:], None)
            elif not open_window:
                result["lastKnown" + key[0].upper() + key[1:]] = best["resets_at"]
            if result[key + "Percent"] is not None:
                selected_times.append(best["receivedAt"])
        elif result.get("lastKnown" + key[0].upper() + key[1:]):
            result[key + "Percent"] = None
    if selected_times:
        # A shared timestamp must not make an older selected window appear fresher.
        result["observedAt"] = min(selected_times)
    if readings:
        result["_readings"] = readings
    return result

if __name__ == "__main__":
    raise SystemExit(main())
