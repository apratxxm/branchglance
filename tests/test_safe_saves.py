"""A save never erases saved values it could not read, and never drops another save's value."""
import json
import os
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from token_tracker import claude_statusline, features, product, statusline_connect, widget

NAMES = ("\\\\?\\DISPLAY#PANEL", "\\\\?\\DISPLAY#SECOND")
SAVED = {"inspection_hotkey": "off", "widget_locked": True, "keep_open": True,
         "monitor_names": {NAMES[0].casefold(): "Desk"}, "notch": {"monitor_id": "display-two", "manual": True, "x": 5, "y": 6}}


def lock_reads(monkeypatch, path, times=None):
    """The next ``times`` reads of ``path`` fail as they do while another program holds the file; None fails every read."""
    original, left = Path.read_bytes, [times]

    def read(self):
        if self == path and left[0] != 0:
            left[0] = None if left[0] is None else left[0] - 1
            raise PermissionError(13, "in use")
        return original(self)
    monkeypatch.setattr(Path, "read_bytes", read)
    monkeypatch.setattr(Path, "read_text", lambda self, encoding=None, **_kw: read(self).decode(encoding or "utf-8"))
    return lambda: left.__setitem__(0, 0)


@pytest.fixture
def state(tmp_path, monkeypatch):
    path = tmp_path / "window-state.json"
    path.write_text(json.dumps(SAVED), encoding="utf-8")
    monkeypatch.setattr(widget, "_window_state_path", lambda: path)
    monkeypatch.setattr(widget, "WINDOW_STATE_RETRY_SECONDS", 0, raising=False)
    return path


@pytest.fixture
def make_app(state, monkeypatch):
    apps = []
    monitors = [{"id": f"display-{word}", "stableId": stable, "gdiId": f"display-{word}", "kind": None, "label": word, "index": index,
                 "primary": index == 0, "scale": 1.0, "area": (1920 * index, 0, 1920 * (index + 1), 1080)}
                for index, (word, stable) in enumerate(zip(("one", "two"), NAMES))]
    monkeypatch.setattr(widget, "_monitor_descriptors", lambda: [dict(row) for row in monitors])

    def make(**options):
        app = widget.WidgetApp(**options)
        apps.append(app)
        return app
    yield make
    for app in apps:
        if app._bounds_timer:
            app._bounds_timer.cancel()
        app.control.close()


def saved(path):
    return json.loads(path.read_text(encoding="utf-8"))


# Window state

def test_a_locked_window_state_is_not_erased_by_a_save(state, monkeypatch):
    before = state.read_bytes()
    unlock = lock_reads(monkeypatch, state)
    with pytest.raises(OSError):
        widget._save_window_bounds(state, {"keep_open": False})
    unlock()
    assert state.read_bytes() == before
    assert sorted(item.name for item in state.parent.iterdir() if "window-state" in item.name) == ["window-state.json"]


def test_a_short_lock_only_delays_a_save(state, monkeypatch):
    lock_reads(monkeypatch, state, times=2)
    widget._save_window_bounds(state, {"keep_open": False})
    assert saved(state) == {**SAVED, "keep_open": False}


@pytest.mark.parametrize("damaged", [b"{not json", b"", b"\xff\xfe\x00"])
def test_a_damaged_window_state_is_kept_aside(state, damaged):
    bad = state.with_name("window-state.json.bad")
    bad.write_bytes(b"an older damaged copy")
    state.write_bytes(damaged)
    widget._save_window_bounds(state, {"keep_open": True})
    assert saved(state) == {"keep_open": True}
    assert bad.read_bytes() == damaged, "the newest damaged copy is the one kept"


def test_a_damaged_window_state_stays_when_it_cannot_be_kept_aside(state):
    state.write_bytes(b"{not json")
    state.with_name("window-state.json.bad").mkdir()
    with pytest.raises(OSError):
        widget._save_window_bounds(state, {"keep_open": True})
    assert state.read_bytes() == b"{not json"


def test_valid_window_state_in_another_format_is_left_alone(state):
    state.write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(OSError):
        widget._save_window_bounds(state, {"keep_open": True})
    assert state.read_text(encoding="utf-8") == "[1, 2]" and not state.with_name("window-state.json.bad").exists()


def test_a_failed_replace_keeps_the_old_window_state(state, monkeypatch):
    before = state.read_bytes()

    def fail(*_args):
        raise OSError("disk full")
    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError):
        widget._save_window_bounds(state, {"keep_open": False})
    assert state.read_bytes() == before and not list(state.parent.glob("*.tmp")) and not list(state.parent.glob(".*.tmp"))


def test_a_locked_file_fails_a_monitor_rename_and_keeps_the_other_names(state, make_app, monkeypatch):
    app = make_app()
    before = state.read_bytes()
    unlock = lock_reads(monkeypatch, state)
    with pytest.raises(OSError):
        app.set_monitor_name(NAMES[1], "Side")
    unlock()
    assert state.read_bytes() == before
    app.set_monitor_name(NAMES[1], "Side")
    assert saved(state)["monitor_names"] == {NAMES[0].casefold(): "Desk", NAMES[1].casefold(): "Side"}


def test_a_lock_that_ends_mid_rename_keeps_the_other_names(state, make_app, monkeypatch):
    app = make_app()
    lock_reads(monkeypatch, state, times=1)
    app.set_monitor_name(NAMES[1], "Side")
    assert saved(state)["monitor_names"] == {NAMES[0].casefold(): "Desk", NAMES[1].casefold(): "Side"}


def test_two_threads_saving_different_window_values_keep_both(state, make_app):
    app = make_app()
    start, errors = threading.Barrier(2), []

    def run(save):
        try:
            start.wait(5)
            for index in range(20):
                save(index)
        except Exception as exc:
            errors.append(exc)
    threads = [threading.Thread(target=run, args=(save,)) for save in (
        lambda index: app.set_monitor_name(NAMES[1], f"Side {index}"),
        lambda index: widget._save_window_bounds(state, {"x": index, "y": 2, "width": 400, "height": 700}))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(20)
    result = saved(state)
    assert not errors and result["x"] == 19 and result["inspection_hotkey"] == "off"
    assert result["monitor_names"] == {NAMES[0].casefold(): "Desk", NAMES[1].casefold(): "Side 19"}


def test_startup_waits_out_a_short_lock(state, make_app, monkeypatch):
    lock_reads(monkeypatch, state, times=3)
    app = make_app()
    assert app.widget_locked and app.keep_open and app.inspection_hotkey == "off"
    assert app.selected_monitor_id == "display-two" and app._notch_position == (5, 6)


@pytest.mark.parametrize("options", [{}, {"recenter_on_start": True}])
def test_defaults_from_an_unreadable_start_are_never_saved(state, make_app, monkeypatch, options):
    before = state.read_bytes()
    unlock = lock_reads(monkeypatch, state)
    app = make_app(**options)
    unlock()
    assert app.widget_locked is False, "the widget still opens"
    app._recenter_after_start()
    app.restore_saved_placement()
    app.bounds = {"x": 1, "y": 2, "width": 400, "height": 700, "maximized": False}
    app.save_bounds()
    with pytest.raises(OSError):
        app.set_keep_open(True)
    assert state.read_bytes() == before
    assert app.set_inspection_hotkey("off")["ok"], "a value the user just chose is safe to save"
    assert saved(state) == SAVED


def test_a_failed_lock_save_still_places_the_widget_and_reports_failure(state, make_app, monkeypatch):
    app = make_app()
    app.window, app.visible = SimpleNamespace(evaluate_js=lambda _script: None), True
    applied = []
    monkeypatch.setattr(app, "_apply_notch_bounds", lambda **_kw: applied.append(app.widget_locked))
    lock_reads(monkeypatch, state)
    with pytest.raises(OSError):
        app.set_widget_lock(False, False)
    with pytest.raises(OSError):
        app.recenter()
    assert applied == [False, False]
    app.widget_locked, app._notch_manual_position = True, False
    app.restore_saved_placement()  # startup goes on without the save
    assert app._notch_placement_ready


def test_a_failed_hotkey_save_is_not_reported_as_saved(state, make_app, monkeypatch):
    app = make_app()
    monkeypatch.setattr(app, "_start_inspection_hotkey", lambda: "registered")  # never a real global hotkey
    lock_reads(monkeypatch, state)
    result = app.set_inspection_hotkey("ctrl_alt_t")
    assert result["ok"] is False and result["status"] == "save_failed" and app.inspection_hotkey == "off"


@pytest.mark.parametrize("choice", ["ctrl_alt_t", "off"])
def test_a_failed_hotkey_save_keeps_the_old_hotkey_working(state, make_app, monkeypatch, choice):
    app = make_app()
    app.inspection_hotkey, app._inspection_hotkey_status = "ctrl_shift_t", "registered"
    calls = []

    def start():
        calls.append(f"start {app.inspection_hotkey}")
        return "registered"

    monkeypatch.setattr(app, "_stop_inspection_hotkey", lambda: calls.append("stop") or True)
    monkeypatch.setattr(app, "_start_inspection_hotkey", start)  # never a real global hotkey
    lock_reads(monkeypatch, state)
    assert app.set_inspection_hotkey(choice)["status"] == "save_failed"
    assert calls == ["stop", "start ctrl_shift_t"] and app.inspection_hotkey == "ctrl_shift_t"


# Feature switches

@pytest.fixture
def switches(tmp_path):
    features.save("ledger", True, root=tmp_path, environ={})
    return tmp_path / "features.json"


def save_live_usage(path):
    return features.save("live_usage", True, root=path.parent, environ={})


def test_switches_that_cannot_be_read_are_not_erased(switches, monkeypatch):
    before = switches.read_bytes()

    def locked(*_args, **_kwargs):
        raise PermissionError(13, "in use")
    with monkeypatch.context() as patch:
        patch.setattr(claude_statusline, "_open_checked", locked)
        features._cache.clear()
        with pytest.raises(OSError):
            save_live_usage(switches)
    assert switches.read_bytes() == before
    save_live_usage(switches)
    assert saved(switches) == {"schemaVersion": 1, "ledger": True, "live_usage": True}


@pytest.mark.parametrize("damaged", [b"{not json", b"", b"\xff\xfe\x00"])
def test_damaged_switches_are_kept_aside_and_read_as_off(switches, damaged):
    bad = switches.with_name("features.json.bad")
    bad.write_bytes(b"an older damaged copy")
    switches.write_bytes(damaged)
    assert not features.enabled("ledger", root=switches.parent, environ={})
    save_live_usage(switches)
    assert saved(switches) == {"schemaVersion": 1, "live_usage": True}
    assert bad.read_bytes() == damaged


@pytest.mark.parametrize("document", [{"schemaVersion": 2, "ledger": True}, {"schemaVersion": 1, "ledger": True, "new_switch": True},
                                      {"schemaVersion": 1, "ledger": "yes"}, [1], None])
def test_switches_in_another_format_are_left_alone(switches, document):
    switches.write_text(json.dumps(document), encoding="utf-8")
    before = switches.read_bytes()
    with pytest.raises(ValueError, match="could not be changed"):
        save_live_usage(switches)
    assert switches.read_bytes() == before and not switches.with_name("features.json.bad").exists()
    assert not features.enabled("ledger", root=switches.parent, environ={})


def test_a_same_size_rewrite_in_the_same_clock_tick_is_noticed(switches):
    assert features.enabled("ledger", root=switches.parent, environ={})
    stamp = switches.stat().st_mtime_ns
    switches.write_bytes(switches.read_bytes().replace(b'"schemaVersion": 1', b'"schemaVersion": 2'))
    os.utime(switches, ns=(stamp, stamp))
    assert not features.enabled("ledger", root=switches.parent, environ={})


def test_oversized_switches_are_left_alone(switches):
    switches.write_bytes(b" " * (64 * 1024 + 1))
    with pytest.raises(ValueError, match="could not be changed"):
        save_live_usage(switches)
    assert switches.stat().st_size == 64 * 1024 + 1 and not switches.with_name("features.json.bad").exists()


def test_two_threads_saving_different_switches_keep_both(tmp_path):
    threads = [threading.Thread(target=features.save, args=(name, True), kwargs={"root": tmp_path, "environ": {}})
               for name in ("ledger", "live_usage")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert saved(tmp_path / "features.json") == {"schemaVersion": 1, "ledger": True, "live_usage": True}


# Links

def hard_link(path, outside):
    os.link(outside, path)


def soft_link(path, outside):
    try:
        path.symlink_to(outside)
    except OSError:
        pytest.skip("this account cannot create links")


@pytest.mark.parametrize("link", [hard_link, soft_link])
@pytest.mark.parametrize("name", ["features.json", "features.json.bad", "statusline-chain.json"])
def test_a_linked_settings_file_is_refused(tmp_path, link, name):
    root, outside = tmp_path / "state", tmp_path / "outside.json"
    root.mkdir()
    outside.write_text("keep", encoding="utf-8")
    link(root / name, outside)
    if name == "features.json.bad":
        (root / "features.json").write_bytes(b"{not json")
    with pytest.raises(OSError):
        if name == "statusline-chain.json":
            statusline_connect._save_record(root, {"schemaVersion": 1})
        else:
            features.save("ledger", True, root=root, environ={})
    assert outside.read_text(encoding="utf-8") == "keep"
    if name == "features.json.bad":
        assert (root / "features.json").read_bytes() == b"{not json"


@pytest.mark.parametrize("name", ["features.json", "statusline-chain.json"])
def test_a_link_swapped_in_during_a_save_is_refused(tmp_path, monkeypatch, name):
    outside = tmp_path / "outside.json"
    outside.write_text("keep", encoding="utf-8")
    root = tmp_path / "state"
    root.mkdir()
    real = os.fsync

    def swap(descriptor):
        real(descriptor)
        if not (root / name).exists():
            os.link(outside, root / name)
    monkeypatch.setattr(product.os, "fsync", swap)
    with pytest.raises(OSError):
        if name == "features.json":
            features.save("ledger", True, root=root, environ={})
        else:
            statusline_connect._save_record(root, {"schemaVersion": 1})
    assert outside.read_text(encoding="utf-8") == "keep" and os.path.samefile(outside, root / name)
    assert [item.name for item in root.iterdir()] == [name], "no temporary file is left"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows folder junctions")
def test_a_linked_state_folder_is_refused(tmp_path):
    import _winapi
    outside, root = tmp_path / "outside", tmp_path / "state"
    outside.mkdir()
    _winapi.CreateJunction(str(outside), str(root))
    with pytest.raises(OSError):
        features.save("ledger", True, root=root, environ={})
    with pytest.raises(OSError):
        statusline_connect._save_record(root, {"schemaVersion": 1})
    assert not list(outside.iterdir())


# Status line record

def test_a_failed_status_line_save_keeps_the_old_record(tmp_path, monkeypatch):
    statusline_connect._save_record(tmp_path, {"schemaVersion": 1, "settingsPath": "old"})
    path = tmp_path / "statusline-chain.json"
    before = path.read_bytes()

    def fail(*_args):
        raise OSError("disk full")
    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError):
        statusline_connect._save_record(tmp_path, {"schemaVersion": 1, "settingsPath": "new"})
    assert path.read_bytes() == before and [item.name for item in tmp_path.iterdir()] == [path.name]


def test_a_damaged_status_line_record_is_never_set_aside(tmp_path):
    path = tmp_path / "statusline-chain.json"
    path.write_bytes(b"{not json")
    with pytest.raises(ValueError):
        statusline_connect._record(tmp_path)
    assert path.read_bytes() == b"{not json" and [item.name for item in tmp_path.iterdir()] == [path.name]


@pytest.mark.parametrize("save", [
    lambda root: features.save("ledger", True, root=root, environ={}),
    lambda root: statusline_connect._save_record(root, {"schemaVersion": 1}),
    lambda root: widget._save_window_bounds(root / "window-state.json", {"x": 1})], ids=["features", "status line", "window"])
def test_a_save_reaches_the_disk_before_it_replaces_the_file(tmp_path, monkeypatch, save):
    order, sync, replace = [], os.fsync, os.replace
    monkeypatch.setattr(os, "fsync", lambda descriptor: (order.append("flush"), sync(descriptor))[1])
    monkeypatch.setattr(os, "replace", lambda *args: (order.append("replace"), replace(*args))[1])
    save(tmp_path)
    assert order[:2] == ["flush", "replace"]
