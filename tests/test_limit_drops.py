"""A limit that drops inside its window (a used limit reset) shows at once and stays down."""
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from token_tracker import claude_identity, claude_statusline as sl, claude_usage_api, limit_reset as lr, product, providers
from token_tracker.provider_policy import load_policies

NOW = 1800000000.0
RESET = NOW + 86400
POLICIES = load_policies({"TOKEN_TRACKER_CLAUDE_COLLECT": "1", "TOKEN_TRACKER_CLAUDE_SHOW": "1"})


def reading(used, at, reset=RESET):
    return {"used_percentage": used, "resets_at": reset, "receivedAt": at}


def merge(bound=(), other=(), account="a" * 64, now=NOW, monkeypatch=None):
    """merge_usage with account-bound readings (bound) and status-line style ones (other)."""
    files = [{"seven_day": item} for item in other]
    if monkeypatch is not None:
        monkeypatch.setattr(sl, "read", lambda path, **kw: files[path] if isinstance(path, int) else {})
    empty = {"fiveHour": None, "weekly": None, "fiveHourPercent": None, "weeklyPercent": None, "observedAt": None}
    return sl.merge_usage(empty, paths=list(range(len(files))), now=now, identity_fingerprint=account,
                          extra_samples=[{"seven_day": item} for item in bound])["weeklyPercent"]


def test_a_newer_account_bound_drop_wins_in_either_order():
    high, low = reading(100, NOW - 300), reading(1, NOW - 30)
    assert merge([high, low]) == 1
    sl._BOUND_SEEN.clear()
    assert merge([low, high]) == 1


def test_equal_observation_times_keep_the_higher():
    assert merge([reading(1, NOW - 30), reading(100, NOW - 30)]) == 100


def test_an_older_reading_cannot_bring_the_old_number_back(monkeypatch):
    assert merge([reading(1, NOW - 30)]) == 1
    # Claude Code's cache is briefly unreadable and only older readings are left.
    assert merge([reading(100, NOW - 120)], monkeypatch=monkeypatch) == 1
    assert merge(other=[reading(100, NOW - 120)], monkeypatch=monkeypatch) == 1
    # The same number confirmed by a newer account response is a real rise.
    assert merge([reading(100, NOW - 5)]) == 100


def test_another_account_is_not_held_to_the_first_one(monkeypatch):
    assert merge([reading(1, NOW - 30)]) == 1
    assert merge([reading(100, NOW - 120)], account="b" * 64) == 100
    assert merge([reading(100, NOW - 120)]) == 1  # switching back keeps the drop


def test_weaker_sources_raise_but_never_lower(monkeypatch):
    bound = reading(40, NOW - 100)
    assert merge([bound], [reading(55, NOW - 10)], monkeypatch=monkeypatch) == 55
    sl._BOUND_SEEN.clear()
    assert merge([bound], [reading(2, NOW - 10)], monkeypatch=monkeypatch) == 40
    sl._BOUND_SEEN.clear()
    assert merge([bound], [reading(100, NOW - 200)], monkeypatch=monkeypatch) == 40


def test_a_later_window_still_wins():
    assert merge([reading(90, NOW - 10), reading(5, NOW - 100, RESET + 3600)]) == 5


def iso(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat()


def reset_scenario(tmp_path, monkeypatch, now):
    """The greeting's file and an earlier live response say 100%, Claude Code's cache now says 1%."""
    reset = int(now) + 86400
    identity = claude_identity.Identity("account-a", "org-a", "epoch-a", "", claude_identity.account_fingerprint("account-a", "org-a"), 0)
    monkeypatch.setattr(claude_identity, "current_identity", lambda: identity)
    monkeypatch.setattr(product, "state_root", lambda: tmp_path)
    monkeypatch.setattr(sl, "sample_paths", lambda: [])
    monkeypatch.setattr(claude_usage_api, "read", lambda identity: {"seven_day": reading(100, now - 120, reset)})
    sl.write({"seven_day": reading(100, now - 300, reset)}, tmp_path, now=now, filename=sl.CLI_FILENAME,
             source="claude-cli", org_id="org-a", identity_fingerprint=identity.fingerprint)
    config = Path(os.environ["CLAUDE_CONFIG_DIR"])
    config.mkdir(parents=True, exist_ok=True)
    (config / ".claude.json").write_text(json.dumps({
        "oauthAccount": {"accountUuid": "account-a", "organizationUuid": "org-a"},
        "cachedUsageUtilization": {"fetchedAtMs": (now - 30) * 1000, "accountUuid": "account-a",
                                   "utilization": {"seven_day": {"utilization": 1, "resets_at": iso(reset)}}},
    }), encoding="utf-8")


def test_the_meter_the_keepalive_and_the_reset_watcher_all_see_the_drop(tmp_path, monkeypatch):
    import time
    now = time.time()
    reset_scenario(tmp_path, monkeypatch, now)
    assert providers.ClaudeLimitsProvider(str(tmp_path)).snapshot()["weekly"]["percent"] == 1
    assert lr.claude_limit_sample().weekly_percent == 1
    service = lr.LimitResetService(sources={}, senders={}, state_path=tmp_path / "state.json", policies=POLICIES)
    assert service._claude_account_sample("org-a", now).weekly_percent == 1
