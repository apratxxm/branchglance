"""Saved limit readings: what is stored, prev, order and clock, failing writes, files, account code, permission and delete."""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import threading
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from token_tracker import limit_readings as lr
from token_tracker.limit_readings import LimitReadings, Reading, read_lines

NOW = 1_800_000_000.0  # 2027-01-15 08:00 UTC
RESET = {"5h": NOW + 18000, "week": NOW + 3 * 86400}  # fixed resets, valid for readings near NOW
DAY = 86400


class Clock:
    def __init__(self, t: float) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


class Acct:
    """Account callable: counts calls; raises when the value is an exception."""

    def __init__(self, value) -> None:
        self.value = value
        self.calls = 0

    def __call__(self):
        self.calls += 1
        if isinstance(self.value, BaseException):
            raise self.value
        return self.value


def epoch(*parts: int) -> float:
    return datetime(*parts, tzinfo=timezone.utc).timestamp()


def rd(used, at, *, window="5h", reset="fixed", src="claude-code", plan=None, absent=False) -> Reading:
    if reset == "fixed":
        reset = None if not used else RESET[window]
    return Reading(window=window, used=used, reset=reset, at=at, src=src, plan=plan, absent=absent)


def make_store(e) -> LimitReadings:
    return LimitReadings(e.root, clock=e.clock, may_write=lambda: e.state["may"],
                         history_on=lambda _provider: e.state["history"])


@pytest.fixture
def env(tmp_path):
    e = SimpleNamespace(root=tmp_path, clock=Clock(NOW), state={"may": True, "history": True})
    e.store = make_store(e)
    return e


@pytest.fixture
def append_fails(monkeypatch):
    state = {"fail": True}
    real = lr._append_bytes

    def fake(path, data):
        if state["fail"]:
            raise OSError("disk busy")
        real(path, data)

    monkeypatch.setattr(lr, "_append_bytes", fake)
    return state


def rec(e, t, *items, provider="Claude", account=None) -> None:
    e.clock.t = t
    e.store.record(provider, list(items), account=account)


def lines(e, provider="Claude", window=None):
    return [line for line in read_lines(e.root, provider) if window is None or line["w"] == window]


def ldir(e):
    return e.root / "limit-readings"


def write_file(e, name, *raw: bytes) -> None:
    ldir(e).mkdir(parents=True, exist_ok=True)
    (ldir(e) / name).write_bytes(b"".join(raw))


def raw_line(**over) -> bytes:
    d = {"v": 1, "w": "5h", "used": 10.0, "reset": RESET["5h"], "at": NOW, "prev": None,
         "src": "claude-code", "acct": None, "plan": None}
    d.update(over)
    return (json.dumps(d, separators=(",", ":")) + "\n").encode()


# ---------- 1. Lines ----------

def test_first_line_has_null_prev(env):
    rec(env, NOW, rd(10, NOW))
    [line] = lines(env)
    assert line["prev"] is None
    assert line["used"] == 10.0 and line["w"] == "5h" and line["src"] == "claude-code"


def test_used_change_writes_line_with_prev(env):
    rec(env, NOW, rd(10, NOW))
    rec(env, NOW + 60, rd(11, NOW + 60))
    ls = lines(env)
    assert [line["used"] for line in ls] == [10.0, 11.0]
    assert ls[1]["prev"] == NOW


def test_one_second_reset_jitter_writes_nothing(env):
    rec(env, NOW, rd(10, NOW))
    rec(env, NOW + 60, rd(10, NOW + 60, reset=RESET["5h"] + 1))
    assert len(lines(env)) == 1


def test_slow_reset_drift_past_120s_in_total_writes_one_line(env):
    rec(env, NOW, rd(10, NOW))
    rec(env, NOW + 60, rd(10, NOW + 60, reset=RESET["5h"] + 60))  # 60 s from the last line: no line
    assert len(lines(env)) == 1
    rec(env, NOW + 120, rd(10, NOW + 120, reset=RESET["5h"] + 130))  # 130 s from the last line: a line
    ls = lines(env)
    assert len(ls) == 2 and ls[1]["reset"] == RESET["5h"] + 130


def test_absent_there_and_back_writes_one_line_each(env):
    rec(env, NOW, rd(5, NOW, window="week", src="codex-app"), provider="Codex")
    rec(env, NOW + 60, rd(None, NOW + 60, window="week", src="codex-app", absent=True, reset=None),
        provider="Codex")
    rec(env, NOW + 120, rd(5, NOW + 120, window="week", src="codex-app"), provider="Codex")
    ls = lines(env, "Codex")
    assert [line["absent"] for line in ls] == [False, True, False]
    assert ls[1]["used"] is None


def test_plan_change_writes_but_null_plan_does_not(env):
    rec(env, NOW, rd(10, NOW, plan="pro"))
    rec(env, NOW + 60, rd(10, NOW + 60, plan="max"))
    rec(env, NOW + 120, rd(10, NOW + 120, plan=None))
    ls = lines(env)
    assert len(ls) == 2 and ls[1]["plan"] == "max"


def test_odd_plan_name_is_saved_as_null(env):
    rec(env, NOW, rd(10, NOW, plan="pro plan!"))
    [line] = lines(env)
    assert line["plan"] is None


def test_claude_account_change_writes_a_line(env):
    # The account is only read when another trigger makes a line due, so the change rides on a used change.
    # A changed code is saved as null first (group 6 rule).
    acct = Acct("acct-A")
    rec(env, NOW, rd(10, NOW), account=acct)
    acct.value = "acct-B"
    rec(env, NOW + 60, rd(11, NOW + 60), account=acct)
    ls = lines(env)
    assert len(ls) == 2
    assert ls[1]["acct"] is None and ls[1]["used"] == 11.0


def test_same_value_writes_once_per_30_minutes(env):
    rec(env, NOW, rd(10, NOW))
    rec(env, NOW + 1799, rd(10, NOW + 1799))
    assert len(lines(env)) == 1
    rec(env, NOW + 1800, rd(10, NOW + 1800))
    assert len(lines(env)) == 2


def test_source_change_alone_writes_nothing(env):
    rec(env, NOW, rd(10, NOW))
    rec(env, NOW + 60, rd(10, NOW + 60, src="claude-api"))
    assert len(lines(env)) == 1


def test_zero_percent_with_moving_reset_writes_nothing(env):
    rec(env, NOW, rd(0, NOW))
    rec(env, NOW + 60, rd(0, NOW + 60, reset=NOW + 9000))
    assert len(lines(env)) == 1


def test_above_100_is_saved_as_100(env):
    rec(env, NOW, rd(150, NOW))
    [line] = lines(env)
    assert line["used"] == 100.0


def test_decimals_are_kept_to_four_places(env):
    rec(env, NOW, rd(12.3456, NOW))
    [line] = lines(env)
    assert line["used"] == 12.3456


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -1.0])
def test_bad_used_is_refused(env, bad):
    rec(env, NOW, rd(bad, NOW))
    assert lines(env) == []


def test_nan_reset_is_refused(env):
    rec(env, NOW, rd(10, NOW, reset=float("nan")))
    assert lines(env) == []


# ---------- 2. prev ----------

def test_prev_moves_on_every_accepted_reading_string_account(env):
    rec(env, NOW, rd(10, NOW), account="acct-A")
    rec(env, NOW + 60, rd(10, NOW + 60), account="acct-A")  # no line
    rec(env, NOW + 120, rd(11, NOW + 120), account="acct-A")
    ls = lines(env)
    assert len(ls) == 2 and ls[1]["prev"] == NOW + 60


def test_prev_moves_on_every_accepted_reading_callable_account(env):
    acct = Acct("acct-A")
    rec(env, NOW, rd(10, NOW), account=acct)
    rec(env, NOW + 60, rd(10, NOW + 60), account=acct)  # no line, no call
    rec(env, NOW + 120, rd(11, NOW + 120), account=acct)
    ls = lines(env)
    assert len(ls) == 2 and ls[1]["prev"] == NOW + 60
    assert acct.calls == 2


def test_prev_restored_from_last_line_after_new_instance(env):
    rec(env, NOW, rd(10, NOW), account="acct-A")
    rec(env, NOW + 60, rd(10, NOW + 60), account="acct-A")  # moves last seen, writes nothing
    env.store = make_store(env)
    rec(env, NOW + 120, rd(11, NOW + 120), account="acct-A")
    ls = lines(env)
    assert len(ls) == 2 and ls[1]["prev"] == NOW  # restored from the last line's at, not the last seen


def test_pause_gives_a_wide_range(env):
    rec(env, NOW, rd(10, NOW))
    rec(env, NOW + 3 * 3600, rd(11, NOW + 3 * 3600))  # three hours with no reading
    ls = lines(env)
    assert ls[1]["prev"] == NOW
    assert ls[1]["at"] - ls[1]["prev"] >= 3 * 3600


def test_delete_codex_before_any_record_keeps_claude_restored_state(env):
    rec(env, NOW, rd(10, NOW))
    env.store = make_store(env)
    env.store.delete("Codex")
    rec(env, NOW + 60, rd(11, NOW + 60))
    ls = lines(env)
    assert len(ls) == 2 and ls[1]["prev"] == NOW


# ---------- 3. Order and clock ----------

def test_older_or_equal_at_is_dropped(env):
    rec(env, NOW, rd(10, NOW))
    rec(env, NOW, rd(11, NOW))
    rec(env, NOW, rd(12, NOW - 1))
    assert len(lines(env)) == 1


def test_more_than_10_minutes_old_is_refused_and_600_s_is_kept(env):
    rec(env, NOW, rd(10, NOW - 601, reset=NOW - 601 + 18000))
    assert lines(env) == []
    rec(env, NOW, rd(10, NOW - 600, reset=NOW - 600 + 18000))
    assert len(lines(env)) == 1


def test_more_than_60_seconds_ahead_is_refused_and_60_s_is_kept(env):
    rec(env, NOW, rd(10, NOW + 61))
    assert lines(env) == []
    rec(env, NOW, rd(10, NOW + 60))
    assert len(lines(env)) == 1


def test_clock_years_ahead_saves_nothing_and_deletes_nothing(env):
    old = ldir(env) / "Claude-2024-01.jsonl"
    write_file(env, "Claude-2024-01.jsonl", raw_line(at=epoch(2024, 1, 5), reset=epoch(2024, 1, 5) + 3600))
    env.clock.t = NOW + 3 * 365 * DAY
    env.store.record("Claude", [rd(10, NOW)])  # real reset, real time: stale for this clock
    assert old.exists()
    assert {p.name for p in ldir(env).iterdir()} == {"Claude-2024-01.jsonl"}


def test_future_dated_lines_are_dropped_and_new_prev_is_before_at(env):
    write_file(env, "Claude-2027-01.jsonl",
               raw_line(at=NOW - 300, used=5.0),
               raw_line(at=NOW + 1000, used=6.0),
               raw_line(at=NOW + 2000, used=7.0))
    rec(env, NOW, rd(20, NOW))
    ls = lines(env)
    assert [line["at"] for line in ls] == [NOW - 300, NOW]
    assert ls[1]["prev"] == NOW - 300 and ls[1]["prev"] < ls[1]["at"]


# ---------- 4. Failing appends ----------

@pytest.mark.parametrize("kind", ["string", "callable"])
def test_failed_write_leaves_one_line_with_original_at_and_prev(env, append_fails, kind):
    acct = "acct-A" if kind == "string" else Acct("acct-A")
    append_fails["fail"] = False
    rec(env, NOW - 100, rd(10, NOW - 100), account=acct)
    append_fails["fail"] = True
    rec(env, NOW, rd(11, NOW), account=acct)
    for t in [NOW + k for k in range(2, 61, 2)]:  # 2 s polls for 60 s at the same new value
        rec(env, t, rd(11, t), account=acct)
    assert len(lines(env)) == 1
    append_fails["fail"] = False
    rec(env, NOW + 62, rd(11, NOW + 62), account=acct)  # nothing new is due; the queue still lands
    ls = lines(env)
    assert len(ls) == 2
    assert ls[1]["at"] == NOW and ls[1]["prev"] == NOW - 100 and ls[1]["used"] == 11.0
    assert ls[1]["acct"] is not None


def test_queue_overflow_with_both_windows_keeps_each_windows_prev(env, append_fails):
    append_fails["fail"] = True
    count = 25
    for i in range(count):
        t = NOW + 10 * i
        rec(env, t, rd(i + 1, t), rd(i + 1, t, window="week"))
    append_fails["fail"] = False
    rec(env, NOW + 10 * count, rd(count, NOW + 10 * count), rd(count, NOW + 10 * count, window="week"))
    kept = count - lr.QUEUE_LIMIT
    for window in ("5h", "week"):
        ls = lines(env, window=window)
        assert len(ls) == lr.QUEUE_LIMIT
        assert [line["used"] for line in ls] == [float(i + 1) for i in range(kept, count)]
        assert ls[0]["prev"] is None  # the first dropped line's prev was None; the next line takes it
        for before, after in zip(ls, ls[1:]):
            assert after["prev"] == before["at"]


def test_size_cap_drops_lines_and_does_not_queue(env, monkeypatch):
    rec(env, NOW, rd(10, NOW))
    path = ldir(env) / "Claude-2027-01.jsonl"
    size = path.stat().st_size
    monkeypatch.setattr(lr, "MAX_FILE_BYTES", size + 10)
    rec(env, NOW + 60, rd(11, NOW + 60))
    rec(env, NOW + 120, rd(12, NOW + 120))
    assert path.stat().st_size == size
    monkeypatch.setattr(lr, "MAX_FILE_BYTES", 8 * 1024 * 1024)
    rec(env, NOW + 180, rd(12, NOW + 180))  # same as the dropped value: nothing queued to come back
    assert len(lines(env)) == 1
    rec(env, NOW + 240, rd(13, NOW + 240))
    ls = lines(env)
    assert [line["used"] for line in ls] == [10.0, 13.0]
    assert ls[1]["prev"] == NOW  # the last saved line says 10; 11 and 12 were never saved


# ---------- 5. Files ----------

def test_torn_last_line_is_skipped_and_next_append_is_intact(env):
    write_file(env, "Claude-2027-01.jsonl", raw_line(at=NOW - 100, used=10.0), b'{"v":1,"w":"5h","us')
    rec(env, NOW + 60, rd(20, NOW + 60))
    ls = lines(env)
    assert [line["used"] for line in ls] == [10.0, 20.0]
    assert ls[1]["prev"] == NOW - 100


def test_oversized_line_is_skipped_and_next_append_is_intact(env):
    write_file(env, "Claude-2027-01.jsonl", raw_line(at=NOW - 100, used=10.0),
               raw_line(at=NOW - 50, used=11.0, pad="x" * 600))
    assert [line["used"] for line in lines(env)] == [10.0]
    rec(env, NOW + 60, rd(20, NOW + 60))
    assert [line["used"] for line in lines(env)] == [10.0, 20.0]


BAD_LINES = [
    pytest.param(raw_line(v=2), id="unknown-v"),
    pytest.param(raw_line(used=150.0), id="used-out-of-range"),
    pytest.param(raw_line(w="month"), id="unknown-window"),
    pytest.param(raw_line(src="other"), id="unknown-source"),
    pytest.param(raw_line(acct="NOT-HEX"), id="bad-account-code"),
    pytest.param(raw_line(absent=True), id="absent-with-used"),
    pytest.param(b"not json\n", id="not-json"),
    pytest.param(raw_line(w=["5h"]), id="window-is-a-list"),
    pytest.param(raw_line(src={}), id="source-is-an-object"),
    pytest.param(raw_line(at=10 ** 400), id="huge-number"),
    pytest.param(b"[" * 500 + b"\n", id="deeply-nested"),
]


@pytest.mark.parametrize("bad", BAD_LINES)
def test_bad_lines_are_skipped_and_next_append_is_intact(env, bad):
    write_file(env, "Claude-2027-01.jsonl", raw_line(at=NOW - 100, used=10.0), bad)
    assert [line["used"] for line in lines(env)] == [10.0]
    rec(env, NOW + 60, rd(20, NOW + 60))
    ls = lines(env)
    assert [line["used"] for line in ls] == [10.0, 20.0]
    assert ls[1]["prev"] == NOW - 100


def test_month_change_keeps_both_windows_state(env):
    t = epoch(2027, 1, 31, 23, 59, 50)
    rec(env, t, rd(10, t, reset=t + 3600), rd(20, t, window="week", reset=t + 3 * DAY))
    t2 = t + 30  # 2027-02-01 00:00:20 UTC
    rec(env, t2, rd(10, t2, reset=t + 3600), rd(20, t2, window="week", reset=t + 3 * DAY))
    rec(env, t2 + 1, rd(11, t2 + 1, reset=t + 3600))
    assert len(lines(env, window="week")) == 1
    jan = read_lines(env.root, "Claude")[:2]
    assert {line["w"] for line in jan} == {"5h", "week"}
    feb = [line for line in lines(env) if line["at"] > t + 10]
    assert len(feb) == 1 and feb[0]["used"] == 11.0 and feb[0]["prev"] == t2
    assert (ldir(env) / "Claude-2027-02.jsonl").exists()


def _retention_names():
    gone = ["Claude-2026-05.jsonl", "Codex-2026-04.jsonl", "Codex-2025-12.jsonl"]
    kept = ["Claude-2026-06.jsonl", "Codex-2027-06.jsonl", "Claude-2026-05.jsonl.bak", "notes.txt",
            "Claude-2026-13.jsonl"]
    return gone, kept


def test_retention_removes_only_exact_old_names_for_both_providers(env):
    t = epoch(2027, 6, 15, 12)
    gone, kept = _retention_names()
    write_file(env, "Claude-2026-05.jsonl", b"")
    for name in gone[1:] + kept:
        write_file(env, name, b"")
    rec(env, t, rd(10, t, reset=t + 3600))
    present = {p.name for p in ldir(env).iterdir()}
    assert not (set(gone) & present)
    assert set(kept) <= present and "Claude-2027-06.jsonl" in present


def test_retention_runs_with_history_off(env):
    t = epoch(2027, 6, 15, 12)
    gone, kept = _retention_names()
    for name in gone + kept:
        write_file(env, name, b"")
    env.state["history"] = False
    rec(env, t, rd(10, t, reset=t + 3600))
    present = {p.name for p in ldir(env).iterdir()}
    assert not (set(gone) & present) and set(kept) <= present
    assert lines(env) == [] or all(line["at"] != t for line in lines(env))


def test_retention_runs_at_most_once_a_day(env):
    t = epoch(2027, 6, 15, 12)
    write_file(env, "Claude-2026-03.jsonl", b"")
    rec(env, t, rd(10, t, reset=t + 3600))
    assert not (ldir(env) / "Claude-2026-03.jsonl").exists()
    write_file(env, "Claude-2026-02.jsonl", b"")
    rec(env, t + 3600, rd(11, t + 3600, reset=t + 7200))
    assert (ldir(env) / "Claude-2026-02.jsonl").exists()
    rec(env, t + DAY + 10, rd(12, t + DAY + 10, reset=t + DAY + 3610))
    assert not (ldir(env) / "Claude-2026-02.jsonl").exists()


# ---------- 6. Account and secret ----------

def test_callable_called_only_when_a_line_is_due(env):
    acct = Acct("acct-A")
    rec(env, NOW, rd(10, NOW), account=acct)
    assert acct.calls == 1
    rec(env, NOW + 60, rd(10, NOW + 60), account=acct)
    assert acct.calls == 1
    rec(env, NOW + 120, rd(11, NOW + 120), account=acct)
    assert acct.calls == 2


def test_callable_runs_with_the_lock_free(env):
    seen: dict = {}

    def account():
        if "spawned" not in seen:
            seen["spawned"] = True
            errors: list = []

            def other():
                try:
                    env.store.record("Claude", [rd(50, NOW - 1)], account="other-acct")
                    env.store.delete("Codex")
                except Exception as exc:  # pragma: no cover - reported through the assert below
                    errors.append(exc)

            worker = threading.Thread(target=other)
            worker.start()
            worker.join(5)
            seen["alive"] = worker.is_alive()
            seen["errors"] = errors
        return "acct-A"

    rec(env, NOW, rd(10, NOW), account=account)
    assert seen["alive"] is False and seen["errors"] == []
    assert [line["used"] for line in lines(env)] == [50.0, 10.0]


def test_history_switched_off_during_the_call_writes_nothing(env):
    def account():
        env.state["history"] = False
        return "acct-A"

    rec(env, NOW, rd(10, NOW), account=account)
    assert lines(env) == []


def test_failure_gives_null_and_no_new_call_for_10_minutes(env):
    acct = Acct(RuntimeError("provider down"))
    rec(env, NOW, rd(10, NOW), account=acct)
    assert acct.calls == 1 and lines(env)[0]["acct"] is None
    rec(env, NOW + 60, rd(11, NOW + 60), account=acct)
    assert acct.calls == 1 and lines(env)[1]["acct"] is None
    acct.value = "acct-A"
    rec(env, NOW + 601, rd(12, NOW + 601), account=acct)
    assert acct.calls == 2 and lines(env)[2]["acct"] is not None


def test_changed_code_gives_null_then_the_new_code(env):
    acct = Acct("acct-A")
    rec(env, NOW, rd(10, NOW), account=acct)
    acct.value = "acct-B"
    rec(env, NOW + 60, rd(11, NOW + 60), account=acct)
    rec(env, NOW + 120, rd(12, NOW + 120), account=acct)
    a, b, c = (line["acct"] for line in lines(env))
    assert a is not None and b is None and c is not None and c != a


def test_empty_secret_file_is_replaced(env):
    ldir(env).mkdir(parents=True)
    (ldir(env) / "secret").write_bytes(b"")
    rec(env, NOW, rd(10, NOW), account=Acct("acct-A"))
    assert len((ldir(env) / "secret").read_bytes()) == 32
    assert lines(env)[0]["acct"] is not None


def test_missing_secret_gets_a_new_one(env):
    rec(env, NOW, rd(10, NOW), account=Acct("acct-A"))
    assert len((ldir(env) / "secret").read_bytes()) == 32
    assert lines(env)[0]["acct"] is not None


def test_saved_file_never_contains_the_raw_account_key(env):
    raw_key = "RAW-ACCOUNT-KEY-9f3a"
    rec(env, NOW, rd(10, NOW), account=Acct(raw_key))
    rec(env, NOW + 120, rd(11, NOW + 120), account=Acct("another-key"))
    secret = (ldir(env) / "secret").read_bytes()
    data = b"".join(p.read_bytes() for p in ldir(env).glob("*.jsonl"))
    assert raw_key.encode() not in data and secret not in data
    code = lines(env)[0]["acct"]
    expected = hmac.new(secret, f"Claude\n{raw_key}".encode(), hashlib.sha256).hexdigest()[:12]
    assert code == expected


# ---------- 7. Permission and delete ----------

def test_no_mutex_writes_nothing(env):
    env.state["may"] = False
    rec(env, NOW, rd(10, NOW), account="acct-A")
    assert not ldir(env).exists()


def test_history_off_writes_nothing(env):
    env.state["history"] = False
    rec(env, NOW, rd(10, NOW), account="acct-A")
    assert lines(env) == []


def test_delete_leaves_the_other_provider_alone(env):
    rec(env, NOW, rd(10, NOW))
    rec(env, NOW, rd(5, NOW, src="codex-app"), provider="Codex")
    env.store.delete("Codex")
    assert not any(p.name.startswith("Codex") for p in ldir(env).iterdir())
    assert len(lines(env, "Claude")) == 1


def test_delete_clears_in_memory_state(env):
    rec(env, NOW, rd(5, NOW, src="codex-app"), provider="Codex")
    env.store.delete("Codex")
    rec(env, NOW + 60, rd(5, NOW + 60, src="codex-app"), provider="Codex")
    ls = lines(env, "Codex")
    assert len(ls) == 1 and ls[0]["prev"] is None and ls[0]["at"] == NOW + 60


def test_delete_raises_for_a_locked_file_after_trying_the_rest_then_retry_succeeds(env, monkeypatch):
    write_file(env, "Codex-2027-01.jsonl", raw_line(src="codex-app", w="5h"))
    write_file(env, "Codex-2027-02.jsonl", raw_line(src="codex-app", w="5h", at=NOW + 10))
    real = lr._remove_file

    def locked(path):
        if path.name == "Codex-2027-01.jsonl":
            raise PermissionError("file is locked")
        real(path)

    monkeypatch.setattr(lr, "_remove_file", locked)
    with pytest.raises(OSError):
        env.store.delete("Codex")
    assert not (ldir(env) / "Codex-2027-02.jsonl").exists()
    assert (ldir(env) / "Codex-2027-01.jsonl").exists()
    monkeypatch.setattr(lr, "_remove_file", real)
    env.store.delete("Codex")
    assert not any(p.name.startswith("Codex") for p in ldir(env).iterdir())


def test_secret_is_removed_with_the_last_file(env):
    rec(env, NOW, rd(10, NOW), account=Acct("acct-A"))
    rec(env, NOW, rd(5, NOW, src="codex-app"), provider="Codex")
    env.store.delete("Claude")
    assert (ldir(env) / "secret").exists()
    env.store.delete("Codex")
    assert not (ldir(env) / "secret").exists()


def test_record_never_raises(env, monkeypatch):
    env.store.record("Claude", None)  # bad input

    def boom(self):
        raise RuntimeError("broken state")

    monkeypatch.setattr(LimitReadings, "_load_locked", boom)
    env.store.record("Claude", [rd(10, NOW)])
    assert lines(env) == []


# ---------- Errors that must not pass as "nothing there" ----------


def test_delete_reports_a_folder_it_cannot_list_and_keeps_the_secret(env, monkeypatch):
    rec(env, NOW, rd(10, NOW), account="acct-a")
    secret = ldir(env) / lr.SECRET_NAME
    assert secret.exists()

    def refuse(_path):
        raise PermissionError("no listing")

    with monkeypatch.context() as patch:
        patch.setattr(type(secret), "iterdir", refuse)
        with pytest.raises(OSError):
            env.store.delete("Claude")
    assert secret.exists() and len(lines(env)) == 1
    env.store.delete("Claude")
    assert not secret.exists() and lines(env) == []


def test_delete_removes_a_leftover_temporary_secret_with_the_last_file(env):
    rec(env, NOW, rd(10, NOW), account="acct-a")
    env.store.record("Codex", [rd(10, NOW, src="codex-app")], account=None)
    left = ldir(env) / f".{lr.SECRET_NAME}.123.abcd.tmp"
    left.write_bytes(b"x")
    env.store.delete("Codex")
    assert left.exists()
    env.store.delete("Claude")
    assert list(ldir(env).iterdir()) == []


def test_a_failed_first_load_saves_nothing_until_the_file_reads(env, monkeypatch):
    write_file(env, "Claude-2027-01.jsonl", raw_line(at=NOW - 100, used=10.0))

    def busy(_path):
        raise PermissionError("in use")

    with monkeypatch.context() as patch:
        patch.setattr(lr, "_tail_lines", busy)
        rec(env, NOW, rd(20, NOW))
    assert len(lines(env)) == 1
    rec(env, NOW + 60, rd(20, NOW + 60))
    assert lines(env)[-1]["prev"] == NOW - 100


def test_a_line_dropped_at_the_size_cap_widens_the_next_prev(env, monkeypatch):
    rec(env, NOW, rd(10, NOW))
    with monkeypatch.context() as patch:
        patch.setattr(lr, "MAX_FILE_BYTES", 1)
        rec(env, NOW + 60, rd(20, NOW + 60))
        rec(env, NOW + 120, rd(30, NOW + 120))
    rec(env, NOW + 180, rd(30, NOW + 180))  # same value: nothing due, the wide bound has to survive it
    rec(env, NOW + 240, rd(40, NOW + 240))
    assert [(line["used"], line["prev"]) for line in lines(env)] == [(10.0, None), (40.0, NOW)]


def test_retention_retries_after_a_failure_and_after_the_clock_moves_back(env, monkeypatch):
    t = epoch(2027, 6, 15, 12)
    old = "Claude-2026-05.jsonl"
    write_file(env, old, b"")

    def locked(_path):
        raise PermissionError("in use")

    with monkeypatch.context() as patch:
        patch.setattr(lr, "_remove_file", locked)
        rec(env, t, rd(10, t, reset=t + 3600))
    assert (ldir(env) / old).exists()
    rec(env, t + 60, rd(11, t + 60, reset=t + 3600))
    assert not (ldir(env) / old).exists()
    write_file(env, old, b"")
    rec(env, t - 3600, rd(12, t - 3600, window="week", reset=t + 3600))
    assert not (ldir(env) / old).exists()


def test_an_unreadable_file_of_one_provider_does_not_stop_the_other(env, monkeypatch):
    write_file(env, "Codex-2027-01.jsonl", raw_line(at=NOW - 100, src="codex-app"))
    real = lr._tail_lines

    def busy(path):
        if path.name.startswith("Codex"):
            raise PermissionError("in use")
        return real(path)

    monkeypatch.setattr(lr, "_tail_lines", busy)
    rec(env, NOW, rd(20, NOW, src="codex-app"), provider="Codex")
    rec(env, NOW, rd(20, NOW))
    assert len(lines(env, "Codex")) == 1 and [line["used"] for line in lines(env)] == [20.0]


def test_a_dropped_line_and_a_clock_set_back_never_give_prev_after_at(env, monkeypatch):
    rec(env, NOW, rd(10, NOW))
    with monkeypatch.context() as patch:
        patch.setattr(lr, "MAX_FILE_BYTES", 1)
        rec(env, NOW + 60, rd(20, NOW + 60))
    back = NOW - 3600
    rec(env, back, rd(30, back, reset=NOW + 3600))
    line = lines(env)[-1]
    assert line["at"] == back and line["prev"] is None
