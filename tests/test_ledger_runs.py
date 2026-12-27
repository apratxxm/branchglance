"""Agent types and agent runs in the breakdown payload."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from test_ledger_breakdown import NOW, Db, Service, call, records, utc_and_fresh_cache  # noqa: F401  (autouse fixture)
from test_ledger_labels import evidence
from test_ledger_support import HOUR_START, ledger_guard  # noqa: F401  (autouse)

from token_tracker import ledger_service, ledger_store as store, providers
from token_tracker.providers import ChatNames

DAY = 86_400


def runs(payload):
    columns = payload["runs"]["columns"]
    return [dict(zip(columns, row)) for row in payload["runs"]["rows"]]


def turn(db, key, value):
    with store.transaction(db.conn) as conn:
        conn.execute("UPDATE facts SET segment_turn=? WHERE fact_key=?", (value, key))
        db.bump(conn)


def test_untagged_use_old_tag_and_tags_are_separate_runs(tmp_path, monkeypatch):
    db = Db(tmp_path / "data")
    db.fact("Claude", "u", thread="agent-a", rule="agent-type")
    db.fact("Claude", "old", thread="agent-a", rule="tag", kind="check")
    turn(db, "old", "t1")
    for name in ("one", "two"):
        db.segment("Claude", name, "agent-a", results=[("status", "done", HOUR_START)])
        db.fact("Claude", name, thread="agent-a", segment=name, kind="build")
    db.fact("Claude", "lost", thread="agent-a", segment="no-row", rule="agent-type")  # a segment id without a row
    db.fact("Claude", "main", thread="m", segment="main-tag")
    db.segment("Claude", "main-tag", "m")
    evidence(db, "Claude", "agent-a", sub=True, agent_type="scout")
    evidence(db, "Claude", "agent-a", agent_type=None)  # a second source without a type
    payload = call(db, monkeypatch=monkeypatch)
    found = runs(payload)
    assert sorted((run["tagged"], payload["kinds"][run["kind"]], run["result"], run["tokens"]) for run in found) == [
        (False, "~none", None, 2200), (True, "build", "ok", 1100), (True, "build", "ok", 1100),
        (True, "check", None, 1100)]
    types = payload["agentTypes"]
    assert types == [["Claude", None, True], ["Claude", "scout", False]]
    assert {run["type"] for run in found} == {1}
    assert {row["type"] for row in records(payload)} == {0, 1}
    assert [row[-1] for row in payload["agents"]] and {row[-1] for row in payload["agents"]} == {0, 1}
    assert sum(run["tokens"] for run in found) == sum(
        row["tokOut"] + row["tokNew"] + row["tokRead"] for row in records(payload) if row["type"] == 1)


def test_a_run_counts_in_the_range_it_began_in(tmp_path, monkeypatch):
    db = Db(tmp_path / "data")
    for thread, hour in (("agent-old", HOUR_START - 3 * DAY), ("agent-gap", HOUR_START - 40 * DAY)):
        db.fact("Claude", thread + "-a", thread=thread, hour=hour)
        db.fact("Claude", thread + "-b", thread=thread)
    payload = call(db, "24h", monkeypatch=monkeypatch)
    # Three days of silence is the same run, begun before the range. Forty is a new one.
    assert [run["tokens"] for run in runs(payload)] == [1100]
    assert runs(payload)[0]["h"] >= 0


def test_staged_facts_move_and_remove_runs(tmp_path, monkeypatch):
    db = Db(tmp_path / "data")
    db.fact("Claude", "a", thread="agent-a", rule="agent-type", hour=HOUR_START - 3600)
    turn(db, "a", "t1")
    db.stage("Claude", "a", thread="agent-a", rule="agent-type", merge=True, inp=2000)
    db.stage("Claude", "new", thread="agent-b", rule="agent-type")
    found = runs(call(db, monkeypatch=monkeypatch))
    assert sorted((run["tagged"], run["tokens"]) for run in found) == [(False, 1100), (True, 2100)]


def test_override_codex_agents_exec_and_hidden_providers(tmp_path, monkeypatch):
    db = Db(tmp_path / "data")
    db.fact("Codex", "s", thread="sub", rule="agent-type")
    db.fact("Codex", "n", thread="named", rule="top-level-interactive")
    db.fact("Codex", "e", thread="exec", rule="task-check")
    db.fact("Claude", "c", thread="agent-c", rule="agent-type")
    evidence(db, "Codex", "sub", sub=True)
    evidence(db, "Codex", "named", interactive=True)
    evidence(db, "Codex", "exec")
    db.override("Claude", "agent-c", "research")
    assert len(runs(call(db, monkeypatch=monkeypatch))) == 2
    names = {"Codex": ChatNames(roots={}, titles={}, agents={"named": "x"})}
    payload = call(db, names=names, monkeypatch=monkeypatch)
    assert len(runs(payload)) == 3
    assert ["Codex", "Codex exec", False] in payload["agentTypes"]
    assert ["Codex", None, True] not in payload["agentTypes"]
    claude = [run for run in runs(payload) if run["provider"] == "Claude"]
    assert payload["kinds"][claude[0]["kind"]] == "research"
    hidden = call(db, names=names, show={"Claude": False, "Codex": True}, monkeypatch=monkeypatch)
    assert {run["provider"] for run in runs(hidden)} == {"Codex"}


def test_no_runs_and_unpriced(tmp_path, monkeypatch):
    db = Db(tmp_path / "data")
    db.fact("Claude", "main", thread="m")
    assert runs(call(db, monkeypatch=monkeypatch)) == []
    db.fact("Claude", "x", thread="agent-x", model="mystery-model")
    (run,) = runs(call(db, monkeypatch=monkeypatch))
    assert run["cost"] is None and run["flags"] & 1


def previous(db, monkeypatch, observed=NOW - 90 * DAY, **kwargs):
    with store.transaction(db.conn) as conn:
        for provider in ("Claude", "Codex"):
            store.meta_set(conn, "observedFrom:" + provider, int(observed))
        db.bump(conn)
    return call(db, monkeypatch=monkeypatch, **kwargs)["previous"]


def test_the_30_days_before(tmp_path, monkeypatch):
    db = Db(tmp_path / "data")
    db.fact("Claude", "now", thread="m")
    db.fact("Claude", "then", thread="m", hour=HOUR_START - 30 * DAY, inp=4000)
    db.fact("Claude", "then2", thread="m", hour=HOUR_START - 35 * DAY)
    db.stage("Claude", "staged", thread="m", hour=HOUR_START - 35 * DAY)
    db.fact("Claude", "later-that-day", thread="m", hour=HOUR_START - 30 * DAY + 2 * DAY)
    found = previous(db, monkeypatch)
    assert found["complete"] is True and found["activeDays"] == 2
    ((provider, tokens, cost, flags),) = found["byProvider"]
    assert (provider, tokens, flags) == ("Claude", 4100 + 1100 + 1100, 0) and cost > 0
    assert previous(db, monkeypatch, observed=found["start"] + 1)["complete"] is False
    assert previous(db, monkeypatch, observed=found["start"])["complete"] is True
    assert previous(db, monkeypatch, range_name="7d") is None
    hidden = previous(db, monkeypatch, show={"Claude": False, "Codex": True})
    assert hidden["byProvider"] == [] and hidden["activeDays"] == 0


def test_the_comparison_hides_while_catching_up(tmp_path, monkeypatch):
    db = Db(tmp_path / "data")
    db.fact("Claude", "now", thread="m")
    monkeypatch.setattr(Service, "health", lambda self: {"state": "backfilling"})
    assert previous(db, monkeypatch)["complete"] is False


def test_completeness_is_not_kept_with_the_cached_figures(tmp_path, monkeypatch):
    db = Db(tmp_path / "data")
    db.fact("Claude", "now", thread="m")
    db.fact("Claude", "then", thread="m", hour=HOUR_START - 35 * DAY)
    assert previous(db, monkeypatch)["complete"] is True
    with store.transaction(db.conn) as conn:  # no new revision, so the figures come from the cache
        store.meta_set(conn, "observedFrom:Claude", int(NOW))
    assert call(db, monkeypatch=monkeypatch)["previous"]["complete"] is False


def test_past_days_use_the_offset_of_their_own_date(monkeypatch):
    system = timezone(timedelta(hours=-5))
    monkeypatch.setattr(providers, "_local_hour_at", lambda epoch: datetime.fromtimestamp(epoch, system))
    monkeypatch.setattr(providers, "_local_timezone", lambda: system)
    assert ledger_service._dated_zone(NOW) is None  # the system's own rules
    newyork = ZoneInfo("America/New_York")
    monkeypatch.setattr(ledger_service, "_dated_zone", lambda now: newyork)
    midnight = datetime(2026, 10, 20, 4, tzinfo=timezone.utc).timestamp()  # 00:00 EDT, but 23:00 at EST
    found = {"start": 0, "end": 1, "observed": True, "byProvider": {}, "hours": [midnight - 7200, midnight]}
    assert ledger_service._previous_payload(found, {"state": "live"}, {}, NOW)["activeDays"] == 2


def test_the_comparison_hides_while_bytes_are_unread(tmp_path, monkeypatch):
    db = Db(tmp_path / "data")
    db.fact("Claude", "now", thread="m")
    db.fact("Claude", "then", thread="m", hour=HOUR_START - 35 * DAY)

    def bytes_left(pending, verifying):
        with store.transaction(db.conn) as conn:
            store.meta_set(conn, "pendingBytes:Claude", pending)
            store.meta_set(conn, "verifyingBytes:Claude", verifying)
        return previous(db, monkeypatch)["complete"]

    small, large = 500, 2 * 1024 * 1024
    assert bytes_left(large, 0) is False
    assert bytes_left(large + 400, 400) is False
    assert bytes_left(small, 0) is True  # the tail of a chat being written
    assert bytes_left(large, large - small) is True
    assert bytes_left(400, 400) is True  # only being checked again, which has its own grace


def test_the_previous_window_follows_its_exact_end_within_an_hour(tmp_path, monkeypatch):
    db = Db(tmp_path / "data")
    db.fact("Claude", "now", thread="m")
    db.fact("Claude", "then", thread="m", hour=HOUR_START - 35 * DAY)
    db.fact("Claude", "edge", thread="m", hour=NOW - 30 * DAY)
    first = previous(db, monkeypatch)
    later = call(db, now=NOW + 60, monkeypatch=monkeypatch)["previous"]
    assert (first["end"], later["end"]) == (NOW - 30 * DAY, NOW - 30 * DAY + 60)
    assert (first["byProvider"][0][1], later["byProvider"][0][1]) == (2200, 2200)  # the end's own hour, both times
    assert call(db, now=NOW + 90, monkeypatch=monkeypatch)["previous"]["end"] == NOW - 30 * DAY + 90


def test_a_missing_prompt_size_before_hides_the_comparison(tmp_path, monkeypatch):
    db = Db(tmp_path / "data")
    db.fact("Claude", "now", thread="m")
    db.fact("Claude", "then", thread="m", hour=HOUR_START - 35 * DAY, prompt=None)
    found = previous(db, monkeypatch)
    assert found["byProvider"][0][3] & 16 and found["complete"] is False
    db.stage("Claude", "then", thread="m", hour=HOUR_START - 35 * DAY, prompt=1000, merge=True)  # the size arrives
    found = previous(db, monkeypatch)
    assert not found["byProvider"][0][3] & 16 and found["complete"] is True
    db.stage("Claude", "staged", thread="m", hour=HOUR_START - 35 * DAY, prompt=None)
    assert previous(db, monkeypatch)["complete"] is False


def test_an_agent_type_from_a_new_source_shows_without_a_new_revision(tmp_path, monkeypatch):
    db = Db(tmp_path / "data")
    db.fact("Claude", "x", thread="agent-x")
    before = call(db, monkeypatch=monkeypatch)
    with store.transaction(db.conn) as conn:
        store.save_source(conn, "Claude", "copy", generation=1, byte_offset=0, head_key=None,
                          state={"thread": "agent-x", "sub": True, "agent_type": "Reviewer"})
    after = call(db, monkeypatch=monkeypatch)
    assert after["ledgerRevision"] == before["ledgerRevision"]
    assert ["Claude", "Reviewer", False] in after["agentTypes"]
