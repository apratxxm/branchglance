"""Docked Settings child: when it may dock, how it is created, when it closes, and the close-race paths."""
from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from token_tracker import server as server_module
from token_tracker import widget

TRUSTED = "http://127.0.0.1:8765/runway.html"
SETTINGS_URL = "http://127.0.0.1:8765/reset_actions.html"


_GUI = SimpleNamespace(create_window=lambda child: None)  # guilib present: the Window-model path runs


class _Stop(Exception):
    """Ends a widget method early once the branch under test has been reached."""


class _Event:
    """Stands in for pywebview's event slot: `+=` attaches a handler."""

    def __init__(self):
        self.handlers = []

    def __iadd__(self, handler):
        self.handlers.append(handler)
        return self


class _FakeWindow:
    created = []

    def __init__(self, uid, title, url, **kwargs):
        self.uid, self.title, self.url, self.kwargs = uid, title, url, kwargs
        self.events = SimpleNamespace(before_show=_Event(), closing=_Event(), closed=_Event())
        self.destroyed = False
        _FakeWindow.created.append(self)

    def _initialize(self, gui=None, server=None):
        return True

    def hide(self):
        pass

    def destroy(self):
        self.destroyed = True


class _FakeTimer:
    started = []

    def __init__(self, interval, fn, args=()):
        self.interval, self.fn, self.args, self.daemon = interval, fn, args, False

    def start(self):
        _FakeTimer.started.append(self)


def _app():
    app = widget.WidgetApp.__new__(widget.WidgetApp)
    app._lifecycle = threading.RLock()
    app._reset_actions_lock = threading.Lock()
    app._shutdown_requested = threading.Event()
    app.quitting = False
    app.notch_mode = True
    app.visible = True
    app.minimized = False
    app._compact_notch_mode = "dashboard"
    app.reset_actions_window = None
    app._docked_settings_child = None
    app._reset_actions_token = None
    app._settings_bridge_authority = None
    app._settings_child_reservation = None
    app._settings_dialog_open = False
    app._settings_close_pending = None
    app._notch_lock = threading.RLock()
    app.window = None
    app.server = SimpleNamespace(server_address=("127.0.0.1", 8765))
    return app


def _guards_installed(monkeypatch):
    # Test seam: the native edge guards are covered by test_widget_bridge_authority.py.
    monkeypatch.setattr(widget.BridgeAuthority, "guards_installed", lambda self, child: True)


def _bound_main_authority():
    authority = widget.BridgeAuthority({"/runway.html"})
    window = SimpleNamespace()
    assert authority.install(window) is False
    authority.enable(8765)
    assert authority.install(window)
    assert authority.activate(window, None, TRUSTED)
    assert authority.begin_navigation(TRUSTED, 1) is True
    assert authority.complete_navigation(1, True, TRUSTED)
    return authority, window


# --- docking eligibility -------------------------------------------------------

def test_settings_dock_only_in_docking_modes_on_a_visible_widget_on_windows(monkeypatch):
    app = _app()
    monkeypatch.setattr(widget, "os", SimpleNamespace(name="nt", path=widget.os.path))
    monkeypatch.setattr(app, "_native_rect", lambda: (0, 0, 300, 200))
    assert app._settings_can_dock() is True
    assert widget.SETTINGS_DOCK_MODES == frozenset({"dashboard", "settings"})
    app._compact_notch_mode = "settings"
    assert app._settings_can_dock() is True
    for name, change in [
        ("not notch mode", lambda: setattr(app, "notch_mode", False)),
        ("idle mode", lambda: setattr(app, "_compact_notch_mode", "idle")),
        ("no mode", lambda: setattr(app, "_compact_notch_mode", None)),
        ("hidden widget", lambda: setattr(app, "visible", False)),
        ("minimized widget", lambda: setattr(app, "minimized", True)),
        ("no native rect", lambda: monkeypatch.setattr(app, "_native_rect", lambda: None)),
    ]:
        app = _app()
        monkeypatch.setattr(app, "_native_rect", lambda: (0, 0, 300, 200))
        change()
        assert app._settings_can_dock() is False, name


def test_settings_never_dock_off_windows(monkeypatch):
    app = _app()
    monkeypatch.setattr(app, "_native_rect", lambda: (0, 0, 300, 200))
    monkeypatch.setattr(widget, "os", SimpleNamespace(name="posix", path=widget.os.path))
    assert app._settings_can_dock() is False


# --- child creation: docked versus undocked -------------------------------------

def _create_child(monkeypatch, app, docked):
    _FakeWindow.created = []
    _FakeTimer.started = []
    monkeypatch.setattr(widget.webview, "Window", _FakeWindow)
    monkeypatch.setattr(widget.webview, "windows", [], raising=False)
    monkeypatch.setattr(widget.webview, "guilib", _GUI, raising=False)
    monkeypatch.setattr(widget.threading, "Timer", _FakeTimer)
    monkeypatch.setattr(app, "_install_native_authority", lambda *a, **k: None)
    monkeypatch.setattr(app, "_settings_can_dock", lambda: docked)
    authority = SimpleNamespace(document_ready=lambda child: True)
    child = app._create_settings_native_window(
        object(), authority, lambda *a: None, lambda *a: None,
        lambda created, create_native=None: True, "tok")
    return child


def test_docked_child_is_frameless_and_carries_the_docked_flag(monkeypatch):
    app = _app()
    child = _create_child(monkeypatch, app, docked=True)
    assert child is not None
    assert child.url == f"{widget.RESET_ACTIONS_URL}#t=tok&docked=1"
    assert child.kwargs["frameless"] is True
    assert child.kwargs["easy_drag"] is False
    assert child.kwargs["shadow"] is False
    assert app._docked_settings_child is child
    assert len(_FakeTimer.started) == 1, "a docked page that never loads is watched"


def test_undocked_child_has_no_docked_flag_and_no_frame_options(monkeypatch):
    app = _app()
    child = _create_child(monkeypatch, app, docked=False)
    assert child is not None
    assert child.url == f"{widget.RESET_ACTIONS_URL}#t=tok"
    for key in ("frameless", "easy_drag", "shadow"):
        assert key not in child.kwargs
    assert app._docked_settings_child is None
    assert _FakeTimer.started == []


def test_docking_lost_during_creation_closes_the_docked_child(monkeypatch):
    app = _app()
    _FakeWindow.created = []
    destroyed = []
    monkeypatch.setattr(widget.webview, "Window", _FakeWindow)
    monkeypatch.setattr(widget.webview, "windows", [], raising=False)
    monkeypatch.setattr(widget.webview, "guilib", _GUI, raising=False)
    monkeypatch.setattr(app, "_install_native_authority", lambda *a, **k: None)
    monkeypatch.setattr(app, "_destroy_settings_child", lambda child: destroyed.append(child))
    answers = iter([True, False])  # docked at creation, not docked once created
    monkeypatch.setattr(app, "_settings_can_dock", lambda: next(answers))
    authority = SimpleNamespace(document_ready=lambda child: True)
    child = app._create_settings_native_window(
        object(), authority, lambda *a: None, lambda *a: None,
        lambda created, create_native=None: True, "tok")
    assert child is not None
    assert destroyed == [child], "the child is closed once docking is gone"
    assert app._docked_settings_child is None


# --- closing a docked child ---------------------------------------------------

def test_non_docking_mode_closes_a_docked_child_and_docking_modes_keep_it(monkeypatch):
    app = _app()
    app.window = SimpleNamespace()
    child = SimpleNamespace(name="docked")
    app._docked_settings_child = child
    closed = []

    def record_close():
        closed.append(True)
        raise _Stop

    monkeypatch.setattr(app, "_close_settings_child", record_close)
    monkeypatch.setattr(app, "sync_window_state", lambda: (_ for _ in ()).throw(_Stop()))
    with pytest.raises(_Stop):
        app.set_notch(mode="idle")
    assert closed == [True], "switching to a non-docking mode closes the docked child"

    app._docked_settings_child = child
    closed.clear()
    with pytest.raises(_Stop):
        app.set_notch(mode="dashboard")
    assert closed == [], "a docking mode keeps the docked child"


@pytest.mark.parametrize("action", ["hide", "minimize"])
def test_hide_and_minimize_close_only_a_docked_child(monkeypatch, action):
    app = _app()
    app.window = None
    closed = []
    monkeypatch.setattr(app, "_close_settings_child", lambda: closed.append(True))
    undocked = SimpleNamespace(name="undocked")
    app.reset_actions_window = undocked
    getattr(app, action)()
    assert closed == [], "an undocked settings window is not closed by the widget"
    app._docked_settings_child = SimpleNamespace(name="docked")
    getattr(app, action)()
    assert closed == [True], "a docked child closes with the widget"


def test_close_settings_is_a_settings_bridge_operation_only():
    assert "close_settings" in widget._SETTINGS_BRIDGE_OPERATIONS
    assert "close_settings" not in widget._MAIN_BRIDGE_OPERATIONS
    assert not hasattr(widget.WindowApi, "close_settings")
    calls = []
    api = widget.SettingsWindowApi(lambda *_args: None, lambda: calls.append(True))
    assert api.close_settings() is None
    assert calls == [True], "the settings bridge accepts close_settings"


# --- close races -----------------------------------------------------------------

def _dialog_setup(app, monkeypatch, window):
    authority = widget.BridgeAuthority({"/reset_actions.html"})
    authority.enable(8765)
    adapter = object()
    authority.install(window, adapter)
    authority.activate(window, adapter, SETTINGS_URL)
    authority.begin_navigation(SETTINGS_URL, 1)
    authority.complete_navigation(1, True, SETTINGS_URL)
    app._settings_bridge_authority = authority
    app._reset_actions_token = "tok"
    authority.settings_token = "tok"
    server_module.set_settings_token("tok")
    app.reset_actions_window = window
    window.authority = authority
    receipt = authority.receive(window, "save_ledger_csv", SETTINGS_URL, SETTINGS_URL,
                                widget._SETTINGS_BRIDGE_OPERATIONS)
    destroyed = []
    monkeypatch.setattr(app, "_destroy_settings_child", lambda child: destroyed.append(child))
    return authority, receipt, destroyed


def test_close_during_file_dialog_revokes_now_and_destroys_once_after_it_returns(monkeypatch):
    app = _app()
    seen = {}

    class DialogWindow:
        authority = None

        def create_file_dialog(self, dialog_type, **kwargs):
            seen["dialog_open"] = app._settings_dialog_open
            app._close_settings_child()
            seen["token_after_close"] = server_module._SETTINGS_TOKEN
            seen["destroyed_during_dialog"] = list(destroyed)
            return None

    window = DialogWindow()
    authority, receipt, destroyed = _dialog_setup(app, monkeypatch, window)
    selected, error = app._launch_settings_file_dialog(window, authority, receipt)
    assert seen["dialog_open"] is True, "the modal dialog is flagged while it is open"
    assert seen["token_after_close"] is None, "the capability is revoked at once, not after the dialog"
    assert seen["destroyed_during_dialog"] == [], "the child is not destroyed while the dialog is open"
    assert destroyed == [window], "the child is destroyed exactly once when the dialog returns"
    assert app._settings_dialog_open is False


def test_close_during_file_dialog_still_destroys_once_when_the_dialog_raises(monkeypatch):
    app = _app()

    class RaisingWindow:
        authority = None

        def create_file_dialog(self, dialog_type, **kwargs):
            app._close_settings_child()
            raise RuntimeError("dialog failed")

    window = RaisingWindow()
    authority, receipt, destroyed = _dialog_setup(app, monkeypatch, window)
    selected, error = app._launch_settings_file_dialog(window, authority, receipt)
    assert error is not None and selected is None
    assert destroyed == [window], "a dialog that raises still closes the child exactly once"
    assert server_module._SETTINGS_TOKEN is None
    assert app._settings_dialog_open is False


def test_hide_before_native_creation_revokes_refuses_registration_and_leaves_nothing_recorded(monkeypatch):
    _guards_installed(monkeypatch)
    app = _app()
    authority, window = _bound_main_authority()
    app.window = window
    app._bridge_authority = authority
    receipt = authority.receive(window, "open_reset_actions", TRUSTED, TRUSTED,
                                widget._MAIN_BRIDGE_OPERATIONS)
    created_natively = []
    outcome = {}
    # The widget-side hide steps are not under test here; only the close and the registration are.
    monkeypatch.setattr(app, "save_bounds", lambda: None)
    monkeypatch.setattr(app, "_cancel_active_compact_drag", lambda: None)
    monkeypatch.setattr(app, "_cancel_notch_transition", lambda: None)
    window.hide = lambda: None

    def create_then_hide(settings_api, child_authority, revoke_on_closing, clear_on_closed,
                         register_child, token):
        child = SimpleNamespace(native_adapter=object(), name="docked")
        app._docked_settings_child = child
        app.hide()  # the widget hides after the docked child is recorded, before its native window exists
        outcome["registered"] = register_child(child, lambda: created_natively.append(child))
        return None

    monkeypatch.setattr(app, "_create_settings_native_window", create_then_hide)
    result = app._open_settings_with_receipt(receipt, window)
    assert result is False
    assert outcome["registered"] is False, "registration is refused once the widget has closed the child"
    assert created_natively == [], "no native window is created"
    assert app._docked_settings_child is None, "no docked child remains recorded"
    assert server_module._SETTINGS_TOKEN is None, "the capability is revoked"
    assert app._reset_actions_token is None and app._settings_child_reservation is None


def test_closing_a_settings_child_revokes_its_token_and_the_next_open_makes_a_new_child(monkeypatch):
    _guards_installed(monkeypatch)
    app = _app()
    authority, window = _bound_main_authority()
    app.window = window
    app._bridge_authority = authority
    destroyed = []
    monkeypatch.setattr(app, "_destroy_settings_child", lambda child: destroyed.append(child))
    children = []

    def create_child(settings_api, child_authority, revoke_on_closing, clear_on_closed,
                     register_child, token):
        child = SimpleNamespace(native_adapter=object(), name=f"child-{len(children)}")
        children.append(child)
        if not register_child(child):
            return None
        return child

    monkeypatch.setattr(app, "_create_settings_native_window", create_child)
    first = authority.receive(window, "open_reset_actions", TRUSTED, TRUSTED, widget._MAIN_BRIDGE_OPERATIONS)
    assert app._open_settings_with_receipt(first, window) is True
    old_token = server_module._SETTINGS_TOKEN
    assert old_token
    app._close_settings_child()
    assert server_module._SETTINGS_TOKEN is None and server_module._SETTINGS_TOKEN != old_token
    second = authority.receive(window, "open_reset_actions", TRUSTED, TRUSTED, widget._MAIN_BRIDGE_OPERATIONS)
    assert app._open_settings_with_receipt(second, window) is True
    assert len(children) == 2, "a following open creates a new child instead of reusing the old one"
    assert app.reset_actions_window is children[1]
    assert server_module._SETTINGS_TOKEN not in (None, old_token)


def test_a_destroy_that_raises_still_leaves_the_token_revoked(monkeypatch):
    _guards_installed(monkeypatch)
    app = _app()
    authority, window = _bound_main_authority()
    app.window = window
    app._bridge_authority = authority
    destroy_called = threading.Event()

    class BrokenChild:
        def hide(self):
            pass

        def destroy(self):
            destroy_called.set()
            raise RuntimeError("destroy failed")

    child = BrokenChild()

    def create_child(settings_api, child_authority, revoke_on_closing, clear_on_closed,
                     register_child, token):
        return child if register_child(child) else None

    monkeypatch.setattr(app, "_create_settings_native_window", create_child)
    receipt = authority.receive(window, "open_reset_actions", TRUSTED, TRUSTED, widget._MAIN_BRIDGE_OPERATIONS)
    assert app._open_settings_with_receipt(receipt, window) is True
    app._close_settings_child()
    assert server_module._SETTINGS_TOKEN is None and app._reset_actions_token is None
    assert destroy_called.wait(2), "the close thread ran destroy()"
    assert server_module._SETTINGS_TOKEN is None, "the failed destroy does not restore the capability"
    assert app.reset_actions_window is None


def test_a_docked_child_that_never_loads_is_closed_and_a_ready_one_is_left_alone(monkeypatch):
    app = _app()
    destroyed = []
    monkeypatch.setattr(app, "_destroy_settings_child", lambda child: destroyed.append(child))
    child = SimpleNamespace(name="docked")
    app._docked_settings_child = child
    not_ready = SimpleNamespace(document_ready=lambda _child: False)
    app._close_settings_if_blank(child, not_ready)
    assert destroyed == [child], "a docked page whose document never became ready is closed"
    assert app._docked_settings_child is None

    destroyed.clear()
    ready_child = SimpleNamespace(name="ready")
    app._docked_settings_child = ready_child
    ready = SimpleNamespace(document_ready=lambda _child: True)
    app._close_settings_if_blank(ready_child, ready)
    assert destroyed == [], "a ready document is left open"
    assert app._docked_settings_child is ready_child
