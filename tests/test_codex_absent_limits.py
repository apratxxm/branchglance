"""Codex bands by reported window length: free plans (no 5-hour window) and Plus plans."""
from __future__ import annotations

import threading
import time
from datetime import datetime, timezone

import pytest

from token_tracker import limit_reset, providers, server
from token_tracker.limit_reset import CodexQuotaCache, LimitResetService, LimitSample, _read_codex_limit_sample
from token_tracker.provider_policy import load_policies

from tests.test_limit_reset import TEST_POLICIES, Clock, Sender, T0, make, provider

PLUS = {"primary": {"usedPercent": 20, "windowDurationMins": 300, "resetsAt": 1_800_000_600},
        "secondary": {"usedPercent": 46, "windowDurationMins": 10080, "resetsAt": 1_800_500_000}}
FREE = {"primary": {"usedPercent": 12, "windowDurationMins": 43200, "resetsAt": 1_802_000_000}, "secondary": None}


@pytest.fixture(autouse=True)
def codex_policies(monkeypatch):
    monkeypatch.setattr(limit_reset, "POLICIES", TEST_POLICIES)


class FakeClient:
    def __init__(self, rate):
        self.rate = rate

    def rate_limits(self):
        return {"rateLimits": self.rate}


# Providers: band objects carry `absent` only for a readable reply with lengths but no window of that band.
def test_plus_and_free_bands_in_provider_snapshot_shape():
    plus_five = providers._codex_band(providers.codex_windows(PLUS)["fiveHour"], True)
    assert plus_five == {"percent": 20, "reset": plus_five["reset"], "resetAt": 1_800_000_600}
    free = providers.codex_windows(FREE)
    five = providers._codex_band(free["fiveHour"], free["complete"])
    weekly = providers._codex_band(free["weekly"], free["complete"])
    # A 30-day window is neither band: a free plan shows no Codex limit and schedules nothing from it.
    assert five["absent"] is True and five["percent"] is None and five["resetAt"] is None
    assert weekly["absent"] is True and weekly["percent"] is None and weekly["resetAt"] is None


def test_failed_or_length_free_reply_is_not_absent():
    empty = providers.codex_windows({})
    assert "absent" not in providers._codex_band(empty["fiveHour"], empty["complete"])
    unusable = providers.codex_windows({"primary": {"usedPercent": 5, "windowDurationMins": 0}, "secondary": None})
    assert unusable["complete"] is False
    assert "absent" not in providers._codex_band(unusable["fiveHour"], unusable["complete"])


def test_local_telemetry_rate_with_snake_case_lengths_marks_missing_weekly():
    filed = providers.codex_windows({"primary": {"used_percent": 3, "window_minutes": 300, "resets_at": 1_800_000_600}, "secondary": None})
    weekly = providers._codex_band(filed["weekly"], filed["complete"])
    assert weekly["absent"] is True
    five = providers._codex_band(filed["fiveHour"], filed["complete"])
    assert five["percent"] == 3 and five["resetAt"] == 1_800_000_600 and "absent" not in five


# Limit sample for the greeter and /api/quota.
def test_free_plan_sample_flags_five_hour_absent_and_files_weekly():
    sample = _read_codex_limit_sample(FakeClient(FREE))
    assert sample.five_hour_percent is None and sample.reset_at is None
    assert sample.five_hour_absent is True and sample.weekly_absent is True
    assert sample.weekly_percent is None and sample.weekly_reset_at is None


def test_plus_sample_and_swapped_sample_have_no_absent_bands():
    plus = _read_codex_limit_sample(FakeClient(PLUS))
    assert (plus.five_hour_percent, plus.weekly_percent) == (20, 46)
    assert not plus.five_hour_absent and not plus.weekly_absent
    swapped = _read_codex_limit_sample(FakeClient({"primary": PLUS["secondary"], "secondary": PLUS["primary"]}))
    assert (swapped.five_hour_percent, swapped.weekly_percent) == (20, 46)
    assert not swapped.five_hour_absent and not swapped.weekly_absent


def test_failed_read_sample_is_not_absent():
    sample = _read_codex_limit_sample(FakeClient({}))
    assert sample.five_hour_percent is None and sample.weekly_percent is None
    assert not sample.five_hour_absent and not sample.weekly_absent


def test_api_quota_status_carries_absent_only_when_set():
    free = CodexQuotaCache._last_status(LimitSample(None, 12, 1.0, None, 1_802_000_000, five_hour_absent=True))
    assert free["five_hour_absent"] is True and "weekly_absent" not in free
    assert "five_hour_percent" not in free
    plus = CodexQuotaCache._last_status(LimitSample(20, 46, 1.0, 1_800_000_600, 1_800_500_000))
    assert "five_hour_absent" not in plus and "weekly_absent" not in plus


# Server: a newer absent band beats a saved last-known value; a failed read does not.
@pytest.mark.parametrize(("fresh_five", "expect_absent", "read_age"), [
    ({"percent": None, "resetAt": None, "absent": True}, True, 0),
    ({"percent": None, "resetAt": None}, False, 0),
    ({"percent": None, "resetAt": None, "absent": True}, False, 1800),
])
def test_absent_band_beats_saved_last_known_on_server(tmp_path, monkeypatch, fresh_five, expect_absent, read_age):
    now = time.time()
    stamp = datetime.now(timezone.utc).isoformat()
    fresh_stamp = datetime.fromtimestamp(now - read_age, timezone.utc).isoformat() if read_age else None

    def snapshot(five, weekly, stamp=stamp):
        return {"generatedAt": stamp, "enabledProviders": ["Codex"], "limitProviders": [],
                "providers": [{"name": "Codex", "connected": True, "chats": [],
                               "fiveHour": five, "weekly": weekly, "limitsUpdatedAt": stamp}]}

    path = tmp_path / "stats-snapshot.json"
    monkeypatch.setattr(server.SnapshotCache, "_shown_provider_names", staticmethod(lambda: {"Codex"}))
    monkeypatch.setattr(server, "_record_insights_peaks", lambda value: None)
    monkeypatch.setattr(server, "build_snapshot", lambda: snapshot({"percent": 0, "resetAt": now + 3600}, {"percent": 46, "resetAt": now + 7200}))
    server.SnapshotCache(persist_path=path, compatibility="test").get()
    started, release = threading.Event(), threading.Event()

    def build():
        started.set()
        assert release.wait(10)
        return snapshot(fresh_five, {"percent": 12, "resetAt": now + 7200}, fresh_stamp or datetime.now(timezone.utc).isoformat())

    monkeypatch.setattr(server, "build_snapshot", build)
    cache = server.SnapshotCache(persist_path=path, compatibility="test")
    cache.get_background()
    assert started.wait(2)
    release.set()
    with cache.condition:
        assert cache.condition.wait_for(lambda: not cache.building, timeout=10)
    five = cache.get_background()["providers"][0]["fiveHour"]
    if expect_absent:
        assert five.get("absent") is True and five["percent"] is None and "lastKnown" not in five
    else:
        assert five["percent"] == 0 and five.get("lastKnown") is True


def test_restored_codex_reset_beyond_window_length_is_unknown():
    now = time.time()
    stamp = datetime.now(timezone.utc).isoformat()
    snapshot = {"providers": [{"name": "Codex", "chats": [], "limitsUpdatedAt": stamp,
                               "fiveHour": {"percent": 30, "resetAt": now + 7 * 3600},
                               "weekly": {"percent": 55, "resetAt": now + 9 * 86400}}]}
    result = server.SnapshotCache._egress(snapshot, {}, restored=True)["providers"][0]
    assert result["fiveHour"]["percent"] is None
    assert result["weekly"]["percent"] is None
    kept = {"providers": [{"name": "Codex", "chats": [], "limitsUpdatedAt": stamp,
                           "fiveHour": {"percent": 30, "resetAt": now + 3600},
                           "weekly": {"percent": 55, "resetAt": now + 7 * 86400}}]}
    result = server.SnapshotCache._egress(kept, {}, restored=True)["providers"][0]
    assert result["fiveHour"]["percent"] == 30 and result["weekly"]["percent"] == 55


# Keepalive: an empty Codex reading drops far schedule values; Plus returning rebuilds the schedule.
FAR = 20 * 86400


def _seed_far_schedule(watcher: LimitResetService) -> None:
    state = watcher._state["providers"]["Codex"]
    state.update({"nextGreetingAt": T0 + FAR, "retryAfter": T0 + FAR, "awaitingVerification": True,
                  "verificationDeadline": T0 + 3600, "preSendResetAt": T0 + FAR, "preSendPercent": 0})
    watcher._state["resetAction"]["frozenDeadline"] = T0 + FAR


def test_free_plan_empty_reading_clears_far_codex_schedule(tmp_path):
    watcher = make(tmp_path, Clock(), Codex=Sender())
    _seed_far_schedule(watcher)
    watcher.check_provider("Codex", LimitSample(None, 12, T0, None, T0 + 86400, five_hour_absent=True))
    state = watcher._state["providers"]["Codex"]
    assert state["nextGreetingAt"] is None and state["retryAfter"] == 0
    assert watcher._state["resetAction"]["frozenDeadline"] is None
    assert state["awaitingVerification"] is False
    assert state["verificationDeadline"] is None and state["preSendResetAt"] is None and state["preSendPercent"] is None


def test_plus_returning_after_free_restores_greeting_schedule(tmp_path):
    clock = Clock()
    watcher = make(tmp_path, clock, Codex=Sender())
    _seed_far_schedule(watcher)
    watcher.check_provider("Codex", LimitSample(None, 12, T0, None, T0 + 86400, five_hour_absent=True))
    deadline = T0 + 5 * 3600
    watcher.check_provider("Codex", LimitSample(20, 12, T0 + 2, deadline))
    assert provider(watcher, "Codex")["nextGreetingAt"] == deadline


def test_ordinary_retry_delay_survives_empty_codex_reading(tmp_path):
    watcher = make(tmp_path, Clock(), Codex=Sender())
    state = watcher._state["providers"]["Codex"]
    state["retryAfter"] = T0 + 3600
    state["nextGreetingAt"] = T0 + 3600
    watcher.check_provider("Codex", LimitSample(None, 12, T0, None, T0 + 86400, five_hour_absent=False))
    assert state["retryAfter"] == T0 + 3600 and state["nextGreetingAt"] == T0 + 3600


def test_a_far_deadline_without_lengths_is_never_scheduled_or_sent(tmp_path):
    clock, sender = Clock(), Sender()
    watcher = make(tmp_path, clock, Codex=sender)
    _seed_far_schedule(watcher)
    watcher.check_provider("Codex", LimitSample(25, None, T0, T0 + FAR))
    assert provider(watcher, "Codex")["nextGreetingAt"] is None
    assert sender.calls == 0


def test_first_plus_reading_after_an_update_is_not_blocked_by_an_old_far_retry(tmp_path):
    clock, sender = Clock(), Sender()
    watcher = make(tmp_path, clock, Codex=sender)
    _seed_far_schedule(watcher)
    state = watcher._state["providers"]["Codex"]
    state["awaitingVerification"] = False
    deadline = T0 + 3600
    watcher.check_provider("Codex", LimitSample(20, 12, T0, deadline, five_hour_length_known=True))
    assert state["retryAfter"] == 0 and state["nextGreetingAt"] == deadline
    clock.now = deadline + 1
    watcher.check_provider("Codex", LimitSample(0, 12, clock.now, clock.now + 5 * 3600, five_hour_length_known=True))
    assert sender.calls == 1


def test_absent_plan_clears_a_far_retry_even_with_nothing_scheduled(tmp_path):
    watcher = make(tmp_path, Clock(), Codex=Sender())
    state = watcher._state["providers"]["Codex"]
    state["retryAfter"] = T0 + FAR
    watcher.check_provider("Codex", LimitSample(None, None, T0, five_hour_absent=True, weekly_absent=True))
    assert state["retryAfter"] == 0


def test_a_slow_clock_does_not_stop_a_known_five_hour_window(tmp_path):
    clock, sender = Clock(), Sender()
    watcher = make(tmp_path, clock, Codex=sender)
    deadline = T0 + 7 * 3600  # this PC's clock is two hours behind
    for step in (0, 2):
        watcher.check_provider("Codex", LimitSample(20, 12, T0 + step, deadline, five_hour_length_known=True))
    assert provider(watcher, "Codex")["nextGreetingAt"] == deadline
    clock.now = deadline + 1
    for _ in range(2):  # at 0% the reported deadline always looks 7 hours away
        watcher.check_provider("Codex", LimitSample(0, 12, clock.now, clock.now + 7 * 3600, five_hour_length_known=True))
        clock.now += 2
    assert sender.calls == 1


def test_a_far_unlabelled_deadline_ends_verification(tmp_path):
    watcher = make(tmp_path, Clock(), Codex=Sender())
    _seed_far_schedule(watcher)
    watcher.check_provider("Codex", LimitSample(25, None, T0, T0 + FAR))
    assert provider(watcher, "Codex")["awaitingVerification"] is False


def test_not_installed_is_told_apart_from_a_failed_read(monkeypatch):
    from token_tracker.codex_client import CodexAppServer, CodexNotInstalled, CodexUnavailable
    client = CodexAppServer.__new__(CodexAppServer)
    client.executable = None
    with pytest.raises(CodexNotInstalled):
        client.snapshot()
    assert issubclass(CodexNotInstalled, CodexUnavailable)
    for error, expected in ((CodexNotInstalled("x"), True), (CodexUnavailable("x"), None)):
        codex = providers.CodexProvider()

        def fail(error=error, **_):
            raise error

        monkeypatch.setattr(codex.client, "snapshot", fail)
        monkeypatch.setattr(codex, "_local_threads", lambda **_: [])
        monkeypatch.setattr(codex, "_with_agents", lambda chats, **_: chats)
        assert codex.snapshot().get("notInstalled") is expected
