"""Hooks that call limit_readings from the limit reads and the history delete. Temp folders and fakes only."""

from __future__ import annotations

import dataclasses
import json
import types

import pytest

from token_tracker import claude_identity, claude_statusline, claude_usage_api, codex_client, product
from token_tracker import ledger_service, limit_readings, limit_reset

NOW = 1_800_000_000.0


@pytest.fixture(autouse=True)
def isolated_state(tmp_path, monkeypatch):
    """Every state path points at a temp folder; the shared limit_readings instance is reset.

    Claude Code's account file points at a missing temp file unless a test writes its own.
    """
    monkeypatch.setattr(product, "state_root", lambda: tmp_path / "state")
    monkeypatch.setattr(limit_readings, "_DEFAULT", None)
    monkeypatch.setattr(claude_identity, "account_path", lambda: tmp_path / "home" / ".claude.json")
    return tmp_path


class Recorder:
    def __init__(self):
        self.calls = []

    def __call__(self, provider, readings, *, account=None):
        self.calls.append((provider, list(readings), account))


@pytest.fixture
def recorder(monkeypatch):
    fake = Recorder()
    monkeypatch.setattr(limit_readings, "record", fake)
    return fake


def identity(generation="g1", fingerprint="fp", account_uuid="acct", org_id="org"):
    return claude_identity.Identity(account_uuid=account_uuid, org_id=org_id, generation=generation,
                                    fingerprint=fingerprint)


def write_account(path, tier_key="userRateLimitTier", tier="max_5x", account_uuid="acct", org_id="org"):
    path.parent.mkdir(parents=True, exist_ok=True)
    account = {"accountUuid": account_uuid, "organizationUuid": org_id}
    if tier_key is not None:
        account[tier_key] = tier
    path.write_text(json.dumps({"oauthAccount": account}), encoding="utf-8")
    return path


class FakeCodexClient:
    def __init__(self, rate=None, plan="plus", account_reply=None, account_error=None):
        self.rate = rate if rate is not None else {
            "primary": {"usedPercent": 12.345, "resetsAt": NOW + 3600, "windowDurationMins": 300},
            "secondary": {"usedPercent": 40.5, "resetsAt": NOW + 86400, "windowDurationMins": 10080},
        }
        self.plan = plan
        self.account_reply = account_reply if account_reply is not None else {
            "result": {"account": {"type": "chatgpt", "email": "a@example.com"}}}
        self.account_error = account_error
        self.account_calls = []

    def rate_limits(self):
        return {"rateLimits": dict(self.rate, planType=self.plan)}

    def request_once(self, method, params, timeout):
        self.account_calls.append((method, dict(params), timeout))
        if self.account_error is not None:
            raise self.account_error
        return self.account_reply


def make_cache(client):
    cache = limit_reset.CodexQuotaCache(client=client)
    cache.refreshing = True
    cache._attempt = 1
    return cache


def test_quota_refresh_records_raw_decimals_and_codex_account_call(recorder):
    client = FakeCodexClient()
    cache = make_cache(client)
    cache._refresh(1)
    assert cache.sample is not None and cache.generation == 1
    provider, readings, account = recorder.calls[0]
    assert provider == "Codex"
    by_window = {r.window: r for r in readings}
    assert by_window["5h"].used == 12.345 and by_window["5h"].src == "codex-app"
    assert by_window["5h"].reset == NOW + 3600 and by_window["5h"].length == 300 * 60.0
    assert by_window["week"].used == 40.5 and by_window["week"].plan == "plus"
    key = account()
    assert key and len(key) == 64
    assert client.account_calls == [("account/read", {"refreshToken": False}, 2)]


def test_slow_codex_snapshot_records_nothing_while_quota_refresh_records(recorder):
    """The snapshot reader (no refresh) saves nothing; only the single-flight refresh saves its reply."""
    limit_reset._read_codex_limit_sample(FakeCodexClient())
    assert recorder.calls == []
    cache = make_cache(FakeCodexClient())
    cache._refresh(1)
    assert len(recorder.calls) == 1 and recorder.calls[0][0] == "Codex"


def test_limit_sample_keys_and_values_unchanged(recorder):
    sample = limit_reset._read_codex_limit_sample(FakeCodexClient())
    wrapped, raw = limit_reset._read_codex_limit_sample_with_readings(FakeCodexClient())
    expected_keys = {"five_hour_percent", "weekly_percent", "observed_at", "reset_at", "weekly_reset_at",
                     "identity_generation", "five_hour_absent", "weekly_absent", "five_hour_length_known"}
    assert set(dataclasses.asdict(sample)) == set(dataclasses.asdict(wrapped)) == expected_keys
    assert sample.five_hour_percent == 12 and sample.weekly_percent == 40  # whole percents, as before
    assert sample.reset_at == NOW + 3600 and sample.five_hour_length_known is True
    assert raw["windows"]["5h"]["used"] == 12.345 and raw["plan"] == "plus"
    assert "_readings" not in dataclasses.asdict(wrapped)


def test_last_status_keys_unchanged():
    sample = limit_reset.LimitSample(12.3, 40.5, NOW, NOW + 3600, NOW + 86400,
                                     five_hour_absent=True, weekly_absent=True)
    status = limit_reset.CodexQuotaCache._last_status(sample)
    assert set(status) == {"observed_at", "checkedAt", "five_hour_percent", "weekly_percent", "reset_at",
                           "weekly_reset_at", "five_hour_absent", "weekly_absent"}
    assert limit_reset.CodexQuotaCache._last_status(None) is None


def test_absent_window_is_recorded_as_absent(recorder):
    cache = make_cache(FakeCodexClient(rate={"primary": {"usedPercent": 3, "resetsAt": NOW + 60,
                                                         "windowDurationMins": 300}}))
    cache._refresh(1)
    readings = {r.window: r for r in recorder.calls[0][1]}
    assert readings["week"].absent is True and readings["week"].used is None


def test_failing_account_call_does_not_change_refresh_result(recorder):
    cache = make_cache(FakeCodexClient(account_error=RuntimeError("boom")))
    cache._refresh(1)
    assert cache.sample is not None and cache.generation == 1 and cache._last_error is None
    assert cache.error_category is None
    assert limit_readings._call_account(recorder.calls[0][2]) is None


def test_recorder_that_raises_changes_nothing(monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("disk")
    monkeypatch.setattr(limit_readings, "record", boom)
    cache = make_cache(FakeCodexClient())
    cache._refresh(1)
    assert cache.sample is not None and cache.generation == 1 and cache._last_error is None


def test_claude_recorder_that_raises_changes_nothing(monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("disk")
    monkeypatch.setattr(limit_readings, "record", boom)
    limit_reset.record_claude_readings(
        {"5h": {"used": 7.0, "resets_at": NOW + 60, "receivedAt": NOW, "src": "claude-code"}}, identity())


class FakeAppServer(codex_client.CodexAppServer):
    def __init__(self, fail):
        super().__init__(timeout=10)
        self.executable = "codex"
        self.fail = fail
        self.seen_timeouts = []
        self.reply = {"result": {}}
        self.discards = 0

    def _ensure_persistent(self):
        return None

    def _initialize_persistent(self):
        return None

    def _discard_persistent(self):
        self.discards += 1

    def _persistent_request(self, method, params):
        self.seen_timeouts.append(self.timeout)
        if self.fail:
            raise RuntimeError("no reply")
        return self.reply


def test_request_once_keeps_the_connection_after_an_error_reply():
    client = FakeAppServer(fail=False)
    client.reply = {"error": {"code": -32601, "message": "unknown method"}}
    assert client.request_once("account/read", {}, 2) == client.reply
    assert client.discards == 0


def test_request_once_restores_timeout_after_exception():
    client = FakeAppServer(fail=True)
    with pytest.raises(RuntimeError):
        client.request_once("account/read", {"refreshToken": False}, 2)
    assert client.seen_timeouts == [2] and client.timeout == 10


def test_request_once_restores_timeout_after_success():
    client = FakeAppServer(fail=False)
    assert client.request_once("account/read", {}, 2) == {"result": {}}
    assert client.seen_timeouts == [2] and client.timeout == 10


def test_claude_windows_keep_their_own_time_and_src(tmp_path):
    fresh = {"used_percentage": 12.5, "resets_at": NOW + 3600, "receivedAt": NOW - 10, "src": "claude-code"}
    api = {"used_percentage": 30.0, "resets_at": NOW + 86400, "receivedAt": NOW - 300, "src": "claude-api"}
    usage = claude_statusline.merge_usage(
        {"fiveHour": None, "weekly": None, "fiveHourPercent": None, "weeklyPercent": None, "observedAt": None},
        paths=[], now=NOW, org_id="org", cli_path=tmp_path / "missing.json",
        extra_samples=[{"five_hour": fresh}, {"seven_day": api}])
    readings = usage["_readings"]
    assert readings["5h"]["receivedAt"] == NOW - 10 and readings["5h"]["src"] == "claude-code"
    assert readings["week"]["receivedAt"] == NOW - 300 and readings["week"]["src"] == "claude-api"
    assert "plan" not in readings["5h"] and "plan" not in readings["week"]


def test_plan_name_right_account_returns_tier(tmp_path):
    path = write_account(tmp_path / ".claude.json", tier_key="userRateLimitTier", tier="max_5x")
    assert claude_identity.plan_name(identity(), path=path) == "max_5x"


def test_plan_name_falls_back_to_organization_tier(tmp_path):
    path = write_account(tmp_path / ".claude.json", tier_key="organizationRateLimitTier", tier="team")
    assert claude_identity.plan_name(identity(), path=path) == "team"


def test_plan_name_other_account_returns_none(tmp_path):
    path = write_account(tmp_path / ".claude.json", account_uuid="someone-else")
    assert claude_identity.plan_name(identity(), path=path) is None
    path = write_account(tmp_path / "other-org.json", org_id="other-org")
    assert claude_identity.plan_name(identity(), path=path) is None


def test_plan_name_no_tiers_returns_none(tmp_path):
    path = write_account(tmp_path / ".claude.json", tier_key=None)
    assert claude_identity.plan_name(identity(), path=path) is None


def test_plan_name_no_file_returns_none(tmp_path):
    assert claude_identity.plan_name(identity(), path=tmp_path / "missing" / ".claude.json") is None
    assert claude_identity.plan_name(None, path=tmp_path / "missing.json") is None


def test_claude_recording_uses_identity_and_plan_from_account_file(tmp_path, recorder, monkeypatch):
    path = write_account(tmp_path / "home" / ".claude.json", tier="max_5x")
    monkeypatch.setattr(claude_identity, "account_path", lambda: path)
    limit_reset.record_claude_readings(
        {"5h": {"used": 7.0, "resets_at": NOW + 60, "receivedAt": NOW - 5, "src": "claude-code"}},
        identity(fingerprint="fp"))
    provider, readings, account = recorder.calls[0]
    assert provider == "Claude" and account == "fp"
    assert readings[0].at == NOW - 5 and readings[0].plan == "max_5x" and readings[0].src == "claude-code"


def test_claude_recording_other_account_saves_without_plan(tmp_path, recorder, monkeypatch):
    path = write_account(tmp_path / "home" / ".claude.json", account_uuid="someone-else", tier="max_5x")
    monkeypatch.setattr(claude_identity, "account_path", lambda: path)
    limit_reset.record_claude_readings(
        {"5h": {"used": 7.0, "resets_at": NOW + 60, "receivedAt": NOW - 5, "src": "claude-code"}}, identity())
    assert recorder.calls[0][1][0].plan is None


def test_claude_cli_window_is_not_recorded(recorder):
    limit_reset.record_claude_readings(
        {"5h": {"used": 5.0, "resets_at": NOW + 60, "receivedAt": NOW, "src": "claude-cli"},
         "week": {"used": None, "resets_at": NOW + 60, "receivedAt": NOW, "src": "claude-code"}},
        identity())
    assert recorder.calls == []


def test_claude_sample_records_once_and_strips_readings(monkeypatch, recorder):
    current = identity(generation="g1", fingerprint="fp")
    monkeypatch.setattr(claude_identity, "current_identity", lambda: current)
    monkeypatch.setattr(claude_identity, "read_claude_code_usage", lambda identity: {
        "five_hour": {"used_percentage": 9.0, "resets_at": NOW + 600, "receivedAt": NOW - 1, "src": "claude-code"}})
    monkeypatch.setattr(claude_usage_api, "read", lambda identity: {})
    sample = limit_reset.claude_limit_sample()
    assert "_readings" not in dataclasses.asdict(sample)
    assert len(recorder.calls) == 1 and recorder.calls[0][0] == "Claude"
    assert recorder.calls[0][2] == "fp"


def test_claude_account_change_during_read_records_nothing(monkeypatch, recorder):
    states = iter([identity(generation="g1", fingerprint="fp"), identity(generation="g2", fingerprint="fp2")])
    monkeypatch.setattr(claude_identity, "current_identity", lambda: next(states))
    monkeypatch.setattr(claude_identity, "read_claude_code_usage", lambda identity: {
        "five_hour": {"used_percentage": 9.0, "resets_at": NOW + 600, "receivedAt": NOW - 1, "src": "claude-code"}})
    monkeypatch.setattr(claude_usage_api, "read", lambda identity: {})
    limit_reset.claude_limit_sample()
    assert recorder.calls == []


def test_purge_database_fails_still_deletes_readings_and_fails_ticket(tmp_path, monkeypatch):
    readings_dir = tmp_path / "state" / "limit-readings"
    readings_dir.mkdir(parents=True)
    (readings_dir / "Claude-2026-12.jsonl").write_text("{}\n", encoding="utf-8")

    def factory(*args, **kwargs):
        raise OSError("database locked")

    service = ledger_service.LedgerService(data_dir=tmp_path / "data", claude_root=tmp_path / "c",
                                           codex_root=tmp_path / "x", ledger_factory=factory)
    ticket = ledger_service.PurgeTicket("Claude")
    service._tickets["Claude"] = ticket
    service._queue.append("Claude")
    service._run_purges()
    assert ticket.status == "failed" and ticket.error == "OSError"
    assert not (readings_dir / "Claude-2026-12.jsonl").exists()


def test_purge_locked_readings_file_fails_ticket_and_still_purges_database(tmp_path, monkeypatch):
    purged = []

    class FakeLedger:
        def purge(self, provider):
            purged.append(provider)

    readings_dir = tmp_path / "state" / "limit-readings"
    readings_dir.mkdir(parents=True)
    (readings_dir / "Claude-2026-12.jsonl").write_text("{}\n", encoding="utf-8")

    def locked(path):
        raise PermissionError("locked by another process")

    monkeypatch.setattr(limit_readings, "_remove_file", locked)
    service = ledger_service.LedgerService(data_dir=tmp_path / "data", claude_root=tmp_path / "c",
                                           codex_root=tmp_path / "x", ledger_factory=lambda *a, **k: FakeLedger())
    ticket = ledger_service.PurgeTicket("Claude")
    service._tickets["Claude"] = ticket
    service._queue.append("Claude")
    service._run_purges()
    assert purged == ["Claude"]
    assert ticket.status == "failed" and ticket.error == "OSError"
    assert (readings_dir / "Claude-2026-12.jsonl").exists()


def test_purge_second_try_succeeds(tmp_path, monkeypatch):
    purged = []

    class FakeLedger:
        def purge(self, provider):
            purged.append(provider)

    readings_dir = tmp_path / "state" / "limit-readings"
    readings_dir.mkdir(parents=True)
    (readings_dir / "Claude-2026-12.jsonl").write_text("{}\n", encoding="utf-8")
    real_remove = limit_readings._remove_file
    locked = {"on": True}

    def flaky(path):
        if locked["on"]:
            raise PermissionError("locked by another process")
        real_remove(path)

    monkeypatch.setattr(limit_readings, "_remove_file", flaky)
    service = ledger_service.LedgerService(data_dir=tmp_path / "data", claude_root=tmp_path / "c",
                                           codex_root=tmp_path / "x", ledger_factory=lambda *a, **k: FakeLedger())
    first = ledger_service.PurgeTicket("Claude")
    service._tickets["Claude"] = first
    service._queue.append("Claude")
    service._run_purges()
    assert first.status == "failed" and (readings_dir / "Claude-2026-12.jsonl").exists()

    locked["on"] = False
    second = ledger_service.PurgeTicket("Claude")
    service._tickets["Claude"] = second
    service._queue.append("Claude")
    service._run_purges()
    assert second.status == "done" and purged == ["Claude", "Claude"]
    assert not (readings_dir / "Claude-2026-12.jsonl").exists()
