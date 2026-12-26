"""GET /api/ledger/breakdown: totals against /api/ledger, chat names and roll-up, cache, privacy and states."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from test_ledger_support import HOUR_START, ledger_guard, write_jsonl  # ledger_guard is autouse
from test_ledger_endpoints import get, served  # noqa: F401  (served is a fixture)

from token_tracker import claude_provider, insights, ledger, ledger_model, ledger_service, providers, server
from token_tracker import ledger_store as store
from token_tracker.providers import ChatNames, CodexProvider

NOW = HOUR_START + 10 * 3600
ALL = {"Claude": True, "Codex": True}


@pytest.fixture(autouse=True)
def utc_and_fresh_cache(monkeypatch):
    monkeypatch.setattr(providers, "_local_timezone", lambda: timezone.utc)
    monkeypatch.setattr(ledger, "BREAKDOWN_CACHE", ledger.BreakdownCache())


class Service:
    def __init__(self, data_dir, show=None):
        self.data_dir, self.show = data_dir, dict(ALL if show is None else show)

    def health(self):
        return {"state": "live"}


class Db:
    """A synthetic ledger written through the store's own functions."""

    def __init__(self, data_dir: Path):
        data_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir = data_dir
        self.conn = store.connect(data_dir / store.DB_NAME)
        store.migrate(self.conn)

    def bump(self, conn):
        store.meta_set(conn, "revision", int(store.meta_value(conn, "revision") or 0) + 1)

    @staticmethod
    def observation(provider, key, *, thread="t", model=None, hour=HOUR_START, kind="build", rule="tag",
                    inp=1000, out=100, cached=500, w5=0, w1=0, wu=0, prompt=1000, tier="standard", segment=None,
                    merge=False):
        claude = provider == "Claude"
        fields = {"input_total": inp, "output_total": out, "total": inp + out, "cached_read": cached,
                  "cache_write_5m": w5 if claude else None, "cache_write_1h": w1 if claude else None,
                  "cache_write_unknown": wu if claude else None, "reasoning_output": None}
        return {"provider": provider, "fact_key": key, "thread_id": thread,
                "model": model or ("claude-haiku-5-5" if claude else "gpt-6.1-terra"), "price_tier": tier,
                "prompt_evidence": prompt if claude else None, "hour": hour, "kind": kind, "rule": rule,
                "slug": None, "classification_version": 1, "segment_turn": None, "segment_id": segment,
                "merge": merge, "fields": fields}

    def fact(self, provider, key, **kwargs):
        with store.transaction(self.conn) as conn:
            store.upsert_fact(conn, self.observation(provider, key, **kwargs), merge=False,
                              overrides=store.load_overrides(conn))
            self.bump(conn)

    def stage(self, provider, key, *, source="src", **kwargs):
        with store.transaction(self.conn) as conn:
            store.stage_observation(conn, source, 1, 0, self.observation(provider, key, **kwargs))
            self.bump(conn)

    def override(self, provider, thread, kind):
        with store.transaction(self.conn) as conn:
            conn.execute("INSERT INTO overrides VALUES(?,?,?)", (provider, thread, kind))
            store.rebuild_rollups(conn, store.load_overrides(conn))
            self.bump(conn)

    def segment(self, provider, segment, thread, *, kind="build", epoch=HOUR_START, results=()):
        with store.transaction(self.conn) as conn:
            conn.execute("INSERT INTO segments VALUES(?,?,?,?,?,'src',1,0)", (provider, segment, thread, kind, epoch))
            for index, (type_, value, at) in enumerate(results):
                findings = (1, 2, 3) if type_ == "verdict" else (None, None, None)
                conn.execute("INSERT INTO outcomes VALUES(?,?,?,?,?,?,?,?,?,'src',1,0)",
                             (provider, f"{segment}-{index}", segment, type_, value, *findings, at))
            self.bump(conn)


def mixed_db(tmp_path) -> Db:
    """Every case the totals invariant names."""
    db = Db(tmp_path / "data")
    opus = "claude-opus-5-6"
    db.fact("Claude", "plain", thread="c1", model=opus, segment="s1")
    db.fact("Claude", "past", thread="c1", model=opus, inp=200_000, prompt=200_000, segment="s1")
    db.fact("Claude", "long-tier", thread="c2", inp=150_000, prompt=150_000, w5=1000, w1=2000)
    db.fact("Claude", "ttl", thread="c2", wu=300, hour=HOUR_START + 3600)
    db.fact("Claude", "no-cache", thread="c2", cached=None)
    db.fact("Claude", "no-size", thread="c3", prompt=None)
    db.fact("Claude", "base-rate", thread="c3", model="gpt-6.1-sol")
    db.fact("Claude", "unpriced", thread="c4", model="mystery-model", kind="check")
    db.fact("Codex", "x-standard", thread="x1", segment="s2", kind="review")
    db.fact("Codex", "x-long", thread="x1", inp=300_000, cached=1000, tier=ledger_model.LONG_CONTEXT_TIER,
            kind="review")
    db.fact("Codex", "overridden", thread="x2", rule="default", kind="other")
    db.fact("Claude", "merge-crossing", thread="c5", inp=1000, prompt=1000)
    db.fact("Claude", "merge-null", thread="c6", cached=None)
    db.stage("Claude", "merge-crossing", thread="c5", inp=150_000, prompt=150_000, merge=True)
    db.stage("Claude", "merge-null", thread="c6", cached=700, merge=True)
    db.stage("Claude", "staged-new", thread="c7", inp=160_000, prompt=160_000)
    db.stage("Codex", "staged-codex", thread="x3", out=999)
    db.override("Codex", "x2", "research")
    db.segment("Claude", "s1", "c1", results=[("status", "partial", HOUR_START + 5), ("status", "done", HOUR_START + 9),
                                              ("near_miss", None, HOUR_START + 9)])
    db.segment("Codex", "s2", "x1", kind="review", results=[("verdict", "changes_needed", HOUR_START + 7)])
    db.segment("Codex", "empty", "x9", kind="lead")
    return db


def call(db_or_dir, range_name="30d", *, names=None, show=None, now=NOW, monkeypatch=None):
    data_dir = getattr(db_or_dir, "data_dir", db_or_dir)
    monkeypatch.setattr(ledger_service, "_CURRENT", Service(data_dir, show))
    status, _headers, body = ledger_service.breakdown_response({"range": [range_name]}, names or {}, now=now)
    assert status == 200, body
    return json.loads(body)


def records(payload):
    result = []
    for row in payload["rows"]:
        item = dict(zip(payload["columns"], row))
        item["provider"], item["modelId"] = payload["models"][item["model"]]
        item["kindName"] = payload["kinds"][item["kind"]]
        result.append(item)
    return result


def cost_of(item):
    return sum(item[name] or 0 for name in ("costOut", "costNew", "costRead"))


def assert_matches_ledger(payload, range_name="30d", now=NOW):
    status, _headers, body = ledger_service.http_response("/api/ledger", {"range": [range_name]}, now=now)
    assert status == 200
    summary = json.loads(body)
    groups = {}
    for item in records(payload):
        groups.setdefault((item["provider"], item["modelId"], item["kindName"]), []).append(item)
    assert set(groups) == {(row["provider"], row["modelId"], row["kind"]) for row in summary["rows"]}
    for row in summary["rows"]:
        items = groups[(row["provider"], row["modelId"], row["kind"])]

        def total(name):
            return sum(item[name] for item in items)

        assert total("requests") == row["requests"], row
        assert total("tokOut") == row["outputTotal"], row
        assert total("tokNew") + total("tokRead") == row["inputTotal"], row
        assert total("tokRead") == (row["cachedRead"] or 0), row
        assert total("tokOut") + total("tokNew") + total("tokRead") == row["totalTokens"], row
        priced = [item for item in items if item["costOut"] is not None]
        if row["knownCostUsd"] is None:
            assert not priced
        else:
            assert abs(sum(map(cost_of, priced)) - row["knownCostUsd"] * 1e6) <= len(items) + 1, row
        unpriced = sum(item["tokOut"] + item["tokNew"] + item["tokRead"] for item in items if item["flags"] & 1)
        assert unpriced == row["unpricedTokens"], row
        assert (not any(item["flags"] & 15 for item in items)) == row["costComplete"], row
    jobs = {}
    for job in payload["jobs"]:
        item = dict(zip(payload["jobColumns"], job))
        key = (item["provider"], payload["kinds"][item["kind"]])
        jobs[key] = jobs.get(key, 0) + 1
    assert jobs == {(row["provider"], row["kind"]): row["outcomes"]["segments"] for row in summary["outcomeRows"]}
    return summary


# ------------------------------------------------------------------ totals

@pytest.mark.parametrize("show", [None, {"Claude": True, "Codex": False}, {"Claude": False, "Codex": True},
                                  {"Claude": False, "Codex": False}])
def test_totals_match_api_ledger(tmp_path, monkeypatch, show):
    db = mixed_db(tmp_path)
    payload = call(db, show=show, monkeypatch=monkeypatch)
    assert_matches_ledger(payload)
    if show:
        assert {provider for provider, _model in payload["models"]} == {name for name in show if show[name]}
        assert {job[1] for job in payload["jobs"]} <= {name for name in show if show[name]}


def test_totals_survive_the_chat_cap(tmp_path, monkeypatch):
    db = mixed_db(tmp_path)
    full = call(db, monkeypatch=monkeypatch)
    assert len(full["chats"]) > 3
    monkeypatch.setattr(ledger, "CHAT_CAP", 1)
    capped = call(db, monkeypatch=monkeypatch)
    # Top 1 by cost plus top 1 by tokens, then the remainder entry.
    assert 2 <= len(capped["chats"]) <= 3
    assert capped["chats"][0] == {"id": None, "provider": None, "title": None, "group": "other"}
    assert any(item["chat"] == 0 for item in records(capped))
    assert_matches_ledger(capped)


def test_flags_past_and_tagged(tmp_path, monkeypatch):
    db = Db(tmp_path / "data")
    cases = {"unpriced": {"model": "mystery-model"}, "base": {"model": "gpt-6.1-sol"}, "cache": {"cached": None},
             "ttl": {"wu": 5}, "size": {"prompt": None}, "fine": {}, "over": {"prompt": 100_001},
             "edge": {"prompt": 100_000}}
    for index, (thread, kwargs) in enumerate(cases.items()):
        db.fact("Claude", thread, thread=thread, hour=HOUR_START + index * 3600, rule="default", **kwargs)
    db.fact("Codex", "cx", thread="cx", hour=HOUR_START + 9 * 3600, rule="default")
    payload = call(db, monkeypatch=monkeypatch)
    by_thread = {payload["chats"][item["chat"]]["id"]: item for item in records(payload)}
    assert payload["tagged"] is False
    assert {thread: item["flags"] for thread, item in by_thread.items()} == {
        "unpriced": 1, "base": 2, "cache": 4, "ttl": 8, "size": 16, "fine": 0, "over": 0, "edge": 0, "cx": 0}
    assert {thread: item["past"] for thread, item in by_thread.items() if thread in {"size", "over", "edge", "cx"}} == {
        "size": -1, "over": 1, "edge": 0, "cx": -1}
    assert by_thread["unpriced"]["costOut"] is by_thread["unpriced"]["costNew"] is by_thread["unpriced"]["costRead"] is None
    assert cost_of(by_thread["fine"]) > 0


def test_staged_only_claude_fact_resolves_prompt_size(tmp_path, monkeypatch):
    db = Db(tmp_path / "data")
    db.stage("Claude", "new", thread="s", inp=150_000, prompt=150_000)
    item, = records(call(db, monkeypatch=monkeypatch))
    assert item["past"] == 1 and not item["flags"] & 16


def test_tagged_when_the_tagged_segment_started_before_the_range(tmp_path, monkeypatch):
    db = Db(tmp_path / "data")
    db.fact("Claude", "a", thread="s", rule="default")
    db.fact("Claude", "b", thread="s", rule="tag", segment="old")
    db.segment("Claude", "old", "s", epoch=HOUR_START - 40 * 86400)
    payload = call(db, monkeypatch=monkeypatch)
    assert payload["jobs"] == [] and payload["tagged"] is True


def test_staged_changes_leave_yielded_facts_unchanged(tmp_path):
    db = Db(tmp_path / "data")
    db.fact("Claude", "k", inp=1000, prompt=1000)
    db.stage("Claude", "k", inp=150_000, prompt=150_000, merge=True)
    (minus_sign, minus), (plus_sign, plus) = list(store.staged_changes(db.conn))
    assert (minus_sign, plus_sign) == (-1, 1)
    assert minus["fields"]["input_total"] == 1000 and plus["fields"]["input_total"] == 150_000
    assert minus["prompt_peak"] == 1000 and plus["prompt_peak"] == 150_000
    assert minus["fields"] is not plus["fields"]


def test_price_parts_sum_to_price_usd():
    sums = dict.fromkeys(store.VALUE_COLUMNS, 0)
    sums.update(input_total=123_457, output_total=7_891, cached_read=1_001, cache_write_5m=13,
                cache_write_1h=17, cache_write_unknown=19)
    for provider, model, tier in (("Claude", "claude-opus-5-6", "standard"),
                                  ("Claude", "claude-haiku-5-5", ledger_model.LONG_CONTEXT_TIER),
                                  ("Codex", "gpt-6.1-terra", ledger_model.LONG_CONTEXT_TIER)):
        total = ledger_model.price_usd(provider, model, tier, sums)
        assert sum(ledger_model.price_parts(provider, model, tier, sums)) == pytest.approx(total, rel=1e-12)
    assert ledger_model.price_parts("Codex", "mystery", "standard", sums) is None


def test_jobs(tmp_path, monkeypatch):
    db = Db(tmp_path / "data")
    db.fact("Claude", "a", thread="c", model="claude-opus-5-6", out=10, segment="big")
    db.fact("Claude", "b", thread="c", model="claude-haiku-5-5", inp=50_000, segment="big")
    db.segment("Claude", "big", "c", results=[("status", "blocked", HOUR_START + 1),
                                              ("status", "done", HOUR_START + 2)])
    db.segment("Claude", "near", "c", epoch=HOUR_START + 3600, results=[("near_miss", None, HOUR_START + 3601)])
    db.segment("Codex", "review", "r", kind="review", results=[("verdict", "no_material_issues", HOUR_START)])
    payload = call(db, monkeypatch=monkeypatch)
    jobs = {(job["provider"], job["result"]): job for job in
            (dict(zip(payload["jobColumns"], row)) for row in payload["jobs"])}
    done = jobs[("Claude", "ok")]
    assert payload["models"][done["model"]] == ["Claude", "claude-haiku-5-5"]
    assert (done["high"], done["medium"], done["low"]) == (None, None, None)
    assert jobs[("Claude", None)]["model"] is None and jobs[("Claude", None)]["h"] == done["h"] + 1
    assert jobs[("Codex", "ok")]["high"] == 1 and jobs[("Codex", "ok")]["model"] is None
    assert_matches_ledger(payload)
    only_codex = call(db, show={"Claude": False, "Codex": True}, monkeypatch=monkeypatch)
    assert [job[1] for job in only_codex["jobs"]] == ["Codex"]


# ------------------------------------------------------------------ chat names and roll-up

def test_roll_up_titles_and_unresolved_agents(tmp_path, monkeypatch):
    db = Db(tmp_path / "data")
    for thread in ("root", "agent-kid", "agent-lost", "untitled"):
        db.fact("Claude", thread, thread=thread)
    for thread in ("cx-root", "cx-kid", "cx-orphan"):
        db.fact("Codex", thread, thread=thread)
    db.segment("Claude", "s", "agent-kid")
    names = {"Claude": ChatNames(roots={"root": "root", "agent-kid": "root"}, titles={"root": "Fix login"},
                                 agents={}),
             "Codex": ChatNames(roots={"cx-kid": "cx-root"}, titles={"cx-root": "Ship it"},
                                agents={"cx-kid": True, "cx-orphan": True})}
    payload = call(db, names=names, monkeypatch=monkeypatch)
    chats = payload["chats"]
    listed = {(chat["provider"], chat["id"], chat["title"], chat["group"]) for chat in chats[1:]}
    assert listed == {("Claude", "root", "Fix login", None), ("Claude", "untitled", None, None),
                      ("Claude", None, None, "agents"), ("Codex", "cx-root", "Ship it", None),
                      ("Codex", None, None, "agents")}
    totals = {}
    for item in records(payload):
        chat = chats[item["chat"]]
        totals[(chat["provider"], chat["id"])] = totals.get((chat["provider"], chat["id"]), 0) + item["requests"]
    assert totals == {("Claude", "root"): 2, ("Claude", "untitled"): 1, ("Claude", None): 1,
                      ("Codex", "cx-root"): 2, ("Codex", None): 1}
    assert chats[payload["jobs"][0][payload["jobColumns"].index("chat")]]["id"] == "root"


def test_real_claude_provider_maps_old_chat_and_its_subagent(tmp_path, monkeypatch):
    home = tmp_path / "claude-home"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home))
    claude_provider.reset_memo()
    project = home / "projects" / "-tmp-project"
    old = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()

    def records_for(title=None):
        items = [{"type": "assistant", "timestamp": old, "message": {
            "id": f"m{title}", "model": "claude-haiku-5-5", "usage": {"input_tokens": 1, "output_tokens": 1}}}]
        if title:
            items.append({"type": "custom-title", "customTitle": title})
        return items

    write_jsonl(project / "session-1.jsonl", records_for(r"Fix C:\Users\someone\secret.py " + "x" * 200))
    write_jsonl(project / "session-1" / "subagents" / "agent-abc.jsonl", records_for())
    write_jsonl(project / "session-1" / "subagents" / "workflows" / "w" / "agent-deep.jsonl", records_for())
    snapshot = claude_provider.ClaudeCodeProvider().snapshot()
    names = snapshot["_chatNames"]
    assert names["roots"] == {"session-1": "session-1", "agent-abc": "session-1", "agent-deep": "session-1"}
    title = names["titles"]["session-1"]
    assert title.startswith("Fix x") and len(title) <= 80 and "secret" not in title


def codex_home(tmp_path, monkeypatch, threads, rollouts=()):
    home = tmp_path / "cx-home"
    sessions = home / "sessions" / "2026" / "11" / "02"
    sessions.mkdir(parents=True)
    monkeypatch.setenv("CODEX_HOME", str(home))
    paths = []
    for identity, parent in rollouts:
        payload = {"id": identity, "parent_thread_id": parent, "source": "cli"}
        paths.append(write_jsonl(sessions / f"rollout-{identity}.jsonl", [{"type": "session_meta", "payload": payload}]))
    with sqlite3.connect(home / "state_5.sqlite") as connection:
        connection.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, rollout_path TEXT, source TEXT, cwd TEXT, "
                           "name TEXT, title TEXT, agent_path TEXT, archived INTEGER, updated_at INTEGER)")
        for identity, source, title, archived in threads:
            connection.execute("INSERT INTO threads VALUES (?,?,?,?,?,?,?,?,?)",
                               (identity, str(sessions / f"rollout-{identity}.jsonl"), source, "A:/private/folder",
                                None, title, None, archived, int(time.time())))
    return tuple(paths)


def spawned(parent):
    return json.dumps({"subagent": {"thread_spawn": {"parent_thread_id": parent}}})


def test_real_codex_provider_rolls_up_and_caps_titles(tmp_path, monkeypatch):
    paths = codex_home(tmp_path, monkeypatch, [
        ("root", "vscode", "Long title " + "y" * 300, 0),
        ("idle-child", spawned("root"), "child", 0),
        ("gone-child", spawned("root"), "deleted rollout", 0),
        ("gone-archived-child", spawned("root"), "deleted and archived", 1),
        ("orphan", json.dumps({"subagent": "compact"}), "orphan", 0),
        ("old", "vscode", "archived root", 1),
        ("a", spawned("b"), "cycle", 0),
        ("b", spawned("a"), "cycle", 0),
    ], rollouts=[("root", None), ("idle-child", "root")])
    provider = CodexProvider()
    provider._with_agents([{"id": "root"}], session_paths=paths)
    names = provider._chat_names
    assert names["roots"] == {"idle-child": "root", "gone-child": "root", "gone-archived-child": "root"}
    assert {"idle-child", "gone-child", "gone-archived-child", "orphan", "a", "b"} <= set(names["agents"])
    assert set(names["titles"]) == {"root"}
    assert len(names["titles"]["root"]) == 72 and names["titles"]["root"].endswith("…")


def test_codex_subagent_query_is_bounded_and_survives_a_missing_index(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "nowhere"))
    assert providers._codex_subagent_rows() == []
    codex_home(tmp_path, monkeypatch, [(f"k{index}", spawned("root"), "k", 0) for index in range(5)]
               + [("plain", "vscode", "p", 0)])
    assert len(providers._codex_subagent_rows(limit=3)) == 3
    assert {identity for identity, _parent in providers._codex_subagent_rows()} == {f"k{i}" for i in range(5)}


def test_codex_subagent_rows_are_reread_only_when_the_index_changes(tmp_path, monkeypatch):
    codex_home(tmp_path, monkeypatch, [("first", spawned("root"), "a", 0)])
    database = tmp_path / "cx-home" / "state_5.sqlite"
    connects = []
    real = sqlite3.connect
    monkeypatch.setattr(providers.sqlite3, "connect", lambda *a, **k: connects.append(1) or real(*a, **k))
    assert providers._codex_subagent_rows() == [("first", "root")]
    assert providers._codex_subagent_rows() == [("first", "root")]
    assert len(connects) == 1
    writer = real(database)
    try:
        writer.execute("PRAGMA journal_mode=WAL")
        for identity, updated in (("second", 2_000_000_000), ("third", 2_000_000_001)):
            with writer:
                writer.execute("INSERT INTO threads (id, source, updated_at) VALUES (?,?,?)",
                               (identity, spawned("root"), updated))
            assert providers._codex_subagent_rows()[0] == (identity, "root")
    finally:
        writer.close()


def test_names_never_leave_through_snapshot_outputs(tmp_path, monkeypatch, served):  # noqa: F811
    secret = "SecretChatTitle"
    names = ChatNames(roots={"t": "t"}, titles={"t": secret}, agents={})
    assert __import__("copy").deepcopy({"a": names})["a"] is names
    value = {"generatedAt": "2026-11-02T10:00:00Z", "providers": [
        {"name": "Claude", "connected": True, "chats": [], "_chatNames": names, "_insightsData": {}}]}
    cache = server.SnapshotCache(persist_path=tmp_path / "snapshot.json", compatibility="test")
    cache._write_persisted(value, 1, "2026-11-02T10:00:00Z")
    assert (tmp_path / "snapshot.json").is_file()
    assert secret not in (tmp_path / "snapshot.json").read_text(encoding="utf-8")
    assert value["providers"][0]["_chatNames"] is names
    monkeypatch.setattr(server.CACHE, "get", lambda *args, **kwargs: __import__("copy").deepcopy(value))
    for path in ("/api/stats", "/api/debug-report", "/api/debug-report.json"):
        status, _headers, body = get(served, path)
        assert status == 200, path
        assert secret.encode() not in body and b"_chatNames" not in body, path


def test_peek_never_restores_builds_or_waits(monkeypatch):
    cache = server.SnapshotCache()
    for name in ("_ensure_restored", "_build", "get"):
        monkeypatch.setattr(cache, name, lambda *a, **k: pytest.fail("peek touched the snapshot"))
    assert cache.peek_chat_names() == {}
    cache.building = True
    started = time.monotonic()
    assert cache.peek_chat_names() == {}
    assert time.monotonic() - started < 1
    names = ChatNames(roots={}, titles={}, agents={})
    cache._value = {"providers": [{"name": "Codex", "_chatNames": names}, {"name": "Claude"}]}
    assert cache.peek_chat_names() == {"Codex": names}


# ------------------------------------------------------------------ cache

def test_cache_rebuilds_only_when_its_inputs_change(tmp_path, monkeypatch):
    db = mixed_db(tmp_path)
    builds = []
    real = ledger._breakdown_aggregate
    monkeypatch.setattr(ledger, "_breakdown_aggregate", lambda *a: builds.append(1) or real(*a))
    names = {"Claude": ChatNames(roots={}, titles={"c1": "First"}, agents={})}
    first = call(db, names=names, monkeypatch=monkeypatch)
    renamed = {"Claude": ChatNames(roots={}, titles={"c1": "Renamed"}, agents={})}
    second = call(db, names=renamed, now=NOW + 60, monkeypatch=monkeypatch)
    assert len(builds) == 1 and second["rows"] == first["rows"] and second["generatedAt"] != first["generatedAt"]
    assert "Renamed" in [chat["title"] for chat in second["chats"]]

    # Coverage changes without a revision bump.
    with store.transaction(db.conn) as conn:
        store.add_gap(conn, "Claude", "test-gap", NOW, 0)
    third = call(db, monkeypatch=monkeypatch)
    assert len(builds) == 1 and third["coverage"] != first["coverage"]

    for change in (lambda: db.fact("Claude", "more", thread="c1"),
                   lambda: db.stage("Claude", "more-staged", thread="c1"),
                   lambda: db.override("Claude", "c1", "research")):
        before = len(builds)
        change()
        assert_matches_ledger(call(db, monkeypatch=monkeypatch))
        assert len(builds) == before + 1
    before = len(builds)
    hidden = call(db, show={"Claude": False, "Codex": True}, monkeypatch=monkeypatch)
    assert len(builds) == before + 1 and {provider for provider, _ in hidden["models"]} == {"Codex"}
    with store.transaction(db.conn) as conn:
        store.purge_provider(conn, "Claude")
        db.bump(conn)
    purged = call(db, monkeypatch=monkeypatch)
    assert {provider for provider, _ in purged["models"]} == {"Codex"}


@pytest.mark.parametrize("zone, day", [("Asia/Kolkata", (2026, 11, 3)), ("America/New_York", (2026, 3, 8)),
                                       ("America/New_York", (2026, 11, 1))])
def test_range_rolls_over_at_local_midnight(tmp_path, monkeypatch, zone, day):
    tz = ZoneInfo(zone)
    monkeypatch.setattr(providers, "_local_timezone", lambda: tz)
    db = Db(tmp_path / "data")
    midnight = datetime(*day, tzinfo=tz)
    before = call(db, "7d", now=midnight.timestamp() - 1, monkeypatch=monkeypatch)["range"]
    after = call(db, "7d", now=midnight.timestamp(), monkeypatch=monkeypatch)["range"]
    for result in (before, after):
        assert datetime.fromtimestamp(result["localStart"], tz).hour == 0
        assert result["start"] % 3600 == 0 and 0 <= result["localStart"] - result["start"] < 3600
    assert datetime.fromtimestamp(after["localStart"], tz).date() == datetime.fromtimestamp(
        before["localStart"], tz).date() + timedelta(days=1)
    # The day after a clock change, the range still starts at a local midnight six days back.
    later = call(db, "7d", now=(midnight + timedelta(days=1, hours=12)).timestamp(), monkeypatch=monkeypatch)
    assert datetime.fromtimestamp(later["range"]["localStart"], tz).hour == 0


def test_rows_are_hours_from_the_floored_start(tmp_path, monkeypatch):
    db = Db(tmp_path / "data")
    db.fact("Claude", "a", hour=HOUR_START)
    db.fact("Claude", "old", thread="old", hour=NOW - 25 * 3600)
    db.fact("Claude", "future", thread="f", hour=NOW)
    payload = call(db, "24h", monkeypatch=monkeypatch)
    assert [item["h"] for item in records(payload)] == [(HOUR_START - payload["range"]["start"]) // 3600]
    assert payload["range"]["end"] == NOW


# ------------------------------------------------------------------ endpoint

def test_endpoint_states_validation_and_privacy(tmp_path, monkeypatch, served):  # noqa: F811
    monkeypatch.setattr(ledger_service, "_CURRENT", None)
    monkeypatch.setattr(server, "CACHE", server.SnapshotCache())
    for query in ("range=all", "range=1y", "", "range=7d&range=30d"):
        assert get(served, f"/api/ledger/breakdown?{query}")[0] == 400, query
    status, _headers, body = get(served, "/api/ledger/breakdown?range=30d")
    assert status == 503 and json.loads(body)["error"] == "Ledger is off."
    data = tmp_path / "data"
    monkeypatch.setattr(ledger_service, "_CURRENT", Service(data))
    status, _headers, body = get(served, "/api/ledger/breakdown?range=30d")
    assert status == 503 and json.loads(body)["error"] == "Ledger is starting."
    assert not data.exists()

    db = mixed_db(tmp_path)
    before = (db.data_dir / store.DB_NAME).read_bytes()
    status, headers, body = get(served, "/api/ledger/breakdown?range=30d")
    assert status == 200 and headers["Cache-Control"] == "no-store"
    assert (db.data_dir / store.DB_NAME).read_bytes() == before
    payload = json.loads(body)
    assert set(payload) == {"schemaVersion", "ledgerRevision", "generatedAt", "range", "coverage", "pricingVersion",
                            "service", "agents", "tagged", "models", "kinds", "chats", "columns", "rows", "jobColumns", "jobs", "breaks",
                            "agentTypes", "runs", "previous"}
    for forbidden in (b"cwd", b"path", b"slug", b"segment", b"branch", str(tmp_path.name).encode()):
        assert forbidden not in body, forbidden


def test_newer_schema_is_starting(tmp_path, monkeypatch):
    db = Db(tmp_path / "data")
    with store.transaction(db.conn) as conn:
        store.meta_set(conn, ledger.LEDGER_SCHEMA_VERSION_KEY, max(store.MIGRATIONS) + 1)
    monkeypatch.setattr(ledger_service, "_CURRENT", Service(db.data_dir))
    status, _headers, body = ledger_service.breakdown_response({"range": ["30d"]}, {}, now=NOW)
    assert status == 503 and json.loads(body)["error"] == "Ledger is starting."


@pytest.mark.parametrize("headers", [{"Origin": "http://evil.example"}, {"Host": "evil.example"},
                                     {"Sec-Fetch-Site": "cross-site"}])
def test_cross_origin_and_bad_host_are_refused(served, monkeypatch, headers):  # noqa: F811
    import urllib.error
    import urllib.request
    from test_ledger_endpoints import OPENER
    monkeypatch.setattr(server.CACHE, "peek_chat_names", lambda: pytest.fail("read names for a refused request"))
    request = urllib.request.Request(served + "/api/ledger/breakdown?range=30d", headers=headers)
    with pytest.raises(urllib.error.HTTPError) as refused:
        OPENER.open(request)
    assert refused.value.code == 403


def test_a_clock_set_back_does_not_reuse_later_hours(tmp_path):
    db = Db(tmp_path / "data")
    db.fact("Claude", "k1", hour=HOUR_START)
    cache = ledger.BreakdownCache()

    def rows(end):
        return ledger.read_breakdown(db.data_dir, "7d", HOUR_START - 86400, HOUR_START - 86400, end, show=None,
                                     clock=lambda: end, cache=cache)[2]["rows"]

    assert len(rows(HOUR_START + 1800)) == 1
    assert rows(HOUR_START + 1800) is rows(HOUR_START + 2400), "the same hour is still cached"
    assert len(rows(HOUR_START - 1800)) == 0


def test_one_build_at_a_time():
    cache = ledger.BreakdownCache()
    builds, release = [], threading.Event()

    def build():
        builds.append(1)
        release.wait(2)
        return {}

    threads = [threading.Thread(target=cache.get, args=("30d", ("k",), build)) for _ in range(4)]
    for thread in threads:
        thread.start()
    time.sleep(.1)
    release.set()
    for thread in threads:
        thread.join(5)
    assert len(builds) == 1


# ------------------------------------------------------------------ limit days

def limit_days(tmp_path, lines, providers_shown=("Claude", "Codex"), dates=None):
    path = tmp_path / "peaks.jsonl"
    path.write_text("\n".join(line if isinstance(line, str) else json.dumps(line) for line in lines) + "\n",
                    encoding="utf-8")
    dates = dates or {line["date"] for line in lines if isinstance(line, dict)}
    return insights.LimitPeakStore(path, owner_check=lambda: False).days(list(providers_shown), dates)


def peak(day, provider="Claude", five=None, weekly=None):
    return {"provider": provider, "date": f"2026-10-{day:02d}", "fiveHour": five, "weekly": weekly}


def hits(days):
    return [item["date"][-2:] for item in days if item["hit"]]


def test_limit_hits(tmp_path):
    assert hits(limit_days(tmp_path, [peak(1, five=100), peak(2, five=99.9)])) == ["01"]
    assert hits(limit_days(tmp_path, [peak(1, weekly=100), peak(2, weekly=100), peak(3, weekly=40),
                                      peak(4, weekly=100)])) == ["01", "04"]
    # A day without a weekly reading doesn't count as the previous one.
    assert hits(limit_days(tmp_path, [peak(1, weekly=100), peak(2, five=1), peak(3, weekly=100)])) == ["01"]
    # Missing days carry over, seven or more don't.
    assert hits(limit_days(tmp_path, [peak(1, weekly=100), peak(7, weekly=100), peak(14, weekly=100)])) == ["01", "14"]
    # Carry-over from before the range, with a corrupt line in the file.
    days = limit_days(tmp_path, [peak(1, weekly=100), "{not json", peak(2, weekly=100), peak(3, "Codex", weekly=100)],
                      dates={"2026-10-02", "2026-10-03"})
    assert [(item["provider"], item["hit"]) for item in days] == [("Claude", False), ("Codex", True)]
    assert [item["provider"] for item in limit_days(tmp_path, [peak(1, five=100), peak(1, "Codex", five=100)],
                                                    providers_shown=("Codex",))] == ["Codex"]


def test_insights_carries_limit_days(tmp_path):
    now = datetime(2026, 10, 10, 12, tzinfo=timezone.utc)
    path = tmp_path / "peaks.jsonl"
    write_jsonl(path, [peak(9, five=100), peak(1, weekly=50)])
    peaks = insights.LimitPeakStore(path, owner_check=lambda: False)
    result = insights.build_insights({"providers": [{"name": "Claude"}]}, "7d", now=now, peak_store=peaks)
    assert result["limitDays"] == [{"date": "2026-10-09", "provider": "Claude", "fiveHour": 100.0, "weekly": None,
                                    "hit": True}]


# ------------------------------------------------------------------ agents

def agents_of(payload):
    """agent -> {(chat id, model, kind): hours}."""
    result = {}
    for agent, chat, model, kind, hours, _type in payload["agents"]:
        key = (payload["chats"][chat]["id"], payload["models"][model][1], payload["kinds"][kind])
        result.setdefault(agent, {})[key] = hours
    return result


def test_agents_count_threads_not_rows(tmp_path, monkeypatch):
    db = Db(tmp_path / "data")
    opus, haiku = "claude-opus-5-6", "claude-haiku-5-5"
    db.fact("Claude", "lead", thread="root-1", model=opus, kind="lead")
    # One thread with two models, two kinds and a "past" split, over two hours.
    db.fact("Claude", "a1", thread="agent-zzz", model=opus, kind="review")
    db.fact("Claude", "a2", thread="agent-zzz", model=opus, kind="review", inp=200_000, prompt=200_000,
            hour=HOUR_START + 3600)
    db.fact("Claude", "a3", thread="agent-zzz", model=haiku, kind="review")
    db.fact("Claude", "a4", thread="agent-zzz", model=opus, kind="build")
    db.fact("Claude", "lost", thread="agent-lost", model=haiku, kind="build")
    db.fact("Codex", "cx", thread="codex-thread", kind="check")
    names = {"Claude": ChatNames(roots={"agent-zzz": "root-1", "root-1": "root-1"}, titles={}, agents={})}
    payload = call(db, names=names, monkeypatch=monkeypatch)
    agents = agents_of(payload)
    assert sorted(agents) == [0, 1, 2, 3]
    found = sorted(agents.values(), key=repr)
    assert {("root-1", opus, "review"): [0, 1], ("root-1", haiku, "review"): [0],
            ("root-1", opus, "build"): [0]} in [
                {key: [hour - min(hours_of(payload)) for hour in hours] for key, hours in entry.items()}
                for entry in found]
    assert [key[0] for entry in found for key in entry if key[0] is None]  # the agent with no known parent
    body = json.dumps(payload)
    for thread in ("agent-zzz", "agent-lost"):
        assert thread not in body
    assert all(isinstance(value, int) for row in payload["agents"] for value in [*row[:4], *row[4]])

    only_claude = call(db, names=names, show={"Claude": True, "Codex": False}, monkeypatch=monkeypatch)
    assert len(agents_of(only_claude)) == 3
    assert all(only_claude["models"][row[2]][0] == "Claude" for row in only_claude["agents"])
    assert "codex-thread" not in json.dumps(only_claude)

    monkeypatch.setattr(ledger, "CHAT_CAP", 0)
    capped = call(db, names=names, monkeypatch=monkeypatch)
    assert {row[1] for row in capped["agents"]} == {0} == {item["chat"] for item in records(capped)}
    assert len(agents_of(capped)) == 4


def hours_of(payload):
    return [row[0] for row in payload["rows"]]


def test_agent_numbers_do_not_follow_thread_ids(tmp_path, monkeypatch):
    def build(folder, first, second):
        db = Db(tmp_path / folder)
        db.fact("Claude", "k1", thread=first, kind="review")
        db.fact("Claude", "k2", thread=second, kind="build")
        monkeypatch.setattr(ledger, "BREAKDOWN_CACHE", ledger.BreakdownCache())
        names = {"Claude": ChatNames(roots={first: "r", second: "r"}, titles={}, agents={})}
        return call(db, names=names, monkeypatch=monkeypatch)["agents"]

    assert build("one", "agent-a", "agent-b") == build("two", "agent-b", "agent-a")
