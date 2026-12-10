"""Budgeted live_state keeps the full roster, makes progress each round, and backs off without it."""

from __future__ import annotations

import copy
import json
import logging
import os
import sqlite3
import threading
import time
import types
from datetime import datetime, timezone
from pathlib import Path

import pytest

from token_tracker import agent_links, claude_events, claude_provider, providers, server
from token_tracker.provider_policy import load_policies


@pytest.fixture
def claude_live(tmp_path, monkeypatch):
    monkeypatch.setattr(providers, "ENABLED_PROVIDERS", ("Claude",))
    monkeypatch.setattr(providers, "LIMIT_ONLY_PROVIDERS", ())
    monkeypatch.setattr(providers, "POLICIES", load_policies({
        "TOKEN_TRACKER_CLAUDE_COLLECT": "true", "TOKEN_TRACKER_CLAUDE_SHOW": "true",
    }))
    monkeypatch.setattr(providers, "_LIVE_INDEX", {})
    monkeypatch.setattr(providers, "_LIVE_DETAILED", {})
    monkeypatch.setattr(providers, "_LIVE_INDEX_POLICY_GENERATION", None)

    def add(name, age_seconds, **fields):
        path = tmp_path / f"{name}.jsonl"
        path.write_text(json.dumps({"type": "assistant", "message": {"content": []}}), encoding="utf-8")
        stamp = time.time() - age_seconds
        os.utime(path, (stamp, stamp))
        return {"id": name, "path": str(path), **fields}

    def index(chats):
        providers._index_live_paths([{"name": "Claude", "chats": chats}])

    return types.SimpleNamespace(add=add, index=index, tmp=tmp_path)


def record_transcript_reads(monkeypatch):
    real = providers._claude_transcript_state
    order = []

    def recording(path):
        order.append(path.stem)
        return real(path)

    monkeypatch.setattr(providers, "_claude_transcript_state", recording)
    return order


def test_spent_budget_keeps_recent_chats_and_defers_all_but_one_old_chat(claude_live, monkeypatch):
    order = record_transcript_reads(monkeypatch)
    claude_live.index([claude_live.add("recent", 5 * 60), claude_live.add("old-newer", 2 * 3600),
                       claude_live.add("old-older", 3 * 3600)])
    live = providers.live_state(budget_seconds=-1)
    rows = {chat["id"]: chat for chat in live["chats"]}
    assert set(rows) == {"recent", "old-newer", "old-older"}  # the roster is complete
    assert sorted(order) == ["old-newer", "recent"]  # the first awaiting chat is always read
    assert rows["old-older"]["detailPending"] is True and rows["old-older"]["status"] == "idle"
    assert rows["old-older"]["statusSource"] == "transcript" and rows["old-older"]["metricsUnavailable"] is True
    assert "detailPending" not in rows["old-newer"]
    assert live["complete"] is False and live["pendingChats"] == 1


def test_budget_is_checked_newest_first_and_counts_deferred_chats(claude_live, monkeypatch):
    clock = [1000.0]
    shim = types.SimpleNamespace(**{name: getattr(time, name) for name in dir(time) if not name.startswith("__")})
    shim.monotonic = lambda: clock[0]
    monkeypatch.setattr(providers, "time", shim)
    real = providers._claude_transcript_state
    order = []

    def costly(path):
        order.append(path.stem)
        clock[0] += 10.0  # each full read spends ten of the fifteen budgeted seconds
        return real(path)

    monkeypatch.setattr(providers, "_claude_transcript_state", costly)
    claude_live.index([claude_live.add("two-hours", 2 * 3600), claude_live.add("one-minute", 60),
                       claude_live.add("half-hour", 30 * 60), claude_live.add("three-hours", 3 * 3600)])
    live = providers.live_state(budget_seconds=15)
    assert order == ["one-minute", "half-hour"]  # newest first, then the budget runs out
    rows = {chat["id"]: chat for chat in live["chats"]}
    assert set(rows) == {"two-hours", "one-minute", "half-hour", "three-hours"}
    assert {name for name, chat in rows.items() if chat.get("detailPending")} == {"two-hours", "three-hours"}
    assert live["complete"] is False and live["pendingChats"] == 2


def test_complete_budgeted_call_reports_no_pending_chats(claude_live):
    claude_live.index([claude_live.add("a", 60), claude_live.add("b", 3 * 3600)])
    live = providers.live_state(budget_seconds=60)
    assert live["complete"] is True and live["pendingChats"] == 0
    assert {chat["id"] for chat in live["chats"]} == {"a", "b"}
    assert not any(chat.get("detailPending") for chat in live["chats"])


def test_deferred_chats_leave_the_index_and_detail_memo_untouched(claude_live, monkeypatch):
    order = record_transcript_reads(monkeypatch)
    claude_live.index([claude_live.add("recent", 60), claude_live.add("old-newer", 2 * 3600),
                       claude_live.add("old-older", 3 * 3600)])
    index_before = copy.deepcopy(providers._LIVE_INDEX)
    providers.live_state(budget_seconds=-1)
    assert "old-older" not in order
    assert providers._LIVE_INDEX == index_before
    assert all("old-older" not in key for key in providers._LIVE_DETAILED)


def test_every_budgeted_round_completes_one_more_chat(claude_live):
    claude_live.index([claude_live.add("one", 2 * 3600), claude_live.add("two", 3 * 3600),
                       claude_live.add("three", 4 * 3600)])
    pending = []
    for _ in range(5):
        live = providers.live_state(budget_seconds=-1)  # the budget is spent before any chat is reached
        pending.append(live["pendingChats"])
        if live["complete"]:
            break
    assert pending == [2, 1, 0]  # strictly fewer awaiting detail each round


def test_skipped_parent_stays_in_the_roster_so_its_child_lineage_resolves(claude_live):
    claude_live.index([
        claude_live.add("child", 60),
        claude_live.add("filler", 20 * 60),
        claude_live.add("parent", 2 * 3600),
    ])
    live = providers.live_state(budget_seconds=-1)
    rows = {chat["id"]: chat for chat in live["chats"]}
    assert rows["parent"]["detailPending"] is True  # the parent is deferred, not omitted
    assert rows["parent"]["provider"] == "Claude" and rows["parent"]["id"] == "parent"
    # Lineage is validated against the roster: a child naming the deferred parent still links to it.
    from token_tracker.agent_links import snapshot_graph
    roster = [{"provider": "Codex", "id": "child", "parentId": "parent", "parentProvider": "Claude"}]
    roster += [{"provider": chat["provider"], "id": chat["id"]} for chat in live["chats"]]
    assert snapshot_graph(roster)["edges"]["Codex:child"] == "Claude:parent"


def test_live_host_link_is_display_only_and_is_removed(claude_live, monkeypatch):
    from token_tracker import t3_projection
    claude_live.index([claude_live.add("parent", 60), claude_live.add("child", 60)])
    edges = [("Claude:child", "Claude:parent")]
    monkeypatch.setattr(t3_projection, "poll", lambda *args, **kwargs: t3_projection._publish(edges))
    live = providers.live_state()
    assert live["graph"]["edges"]["Claude:child"] is None
    assert live["hostOverlay"]["edges"]["Claude:child"] == "Claude:parent"
    assert not providers._LIVE_INDEX["Claude:child"].get("parentId")
    edges.clear()
    assert providers.live_state()["hostOverlay"]["edges"] == {}


def test_full_and_live_publish_same_overlay_with_different_rosters(claude_live, monkeypatch):
    from token_tracker import t3_projection
    candidates = [("Claude:child", "Claude:parent")]
    calls = []
    def poll(scope, **kwargs):
        calls.append(scope)
        return t3_projection._publish(candidates, scope=scope)
    monkeypatch.setattr(t3_projection, "poll", poll)
    monkeypatch.setattr(providers, "_provider_snapshot", lambda *args: {
        "name": "Claude", "connected": True, "chats": [{"id": "parent"}, {"id": "child"}], "activity": []})
    full = providers.build_snapshot()
    claude_live.index([claude_live.add("child", 60)])
    live = providers.live_state()
    assert full["hostOverlay"]["edges"] == live["hostOverlay"]["edges"] == {"Claude:child": "Claude:parent"}
    assert {row["id"] for row in live["chats"]} == {"child"}
    assert full["graph"]["edges"]["Claude:child"] is None
    assert live["graph"]["edges"]["Claude:child"] is None
    assert calls == [frozenset({"Claude"}), frozenset({"Claude"})]


def test_both_off_never_invokes_t3_reader(monkeypatch):
    from token_tracker import t3_projection
    monkeypatch.setattr(providers, "ENABLED_PROVIDERS", ("Claude", "Codex"))
    monkeypatch.setattr(providers, "LIMIT_ONLY_PROVIDERS", ())
    monkeypatch.setattr(providers, "POLICIES", load_policies({
        "TOKEN_TRACKER_CLAUDE_COLLECT": "false", "TOKEN_TRACKER_CODEX_COLLECT": "false"}))
    monkeypatch.setattr(t3_projection, "poll", lambda *args, **kwargs: pytest.fail("T3 reader invoked"))
    assert providers.build_snapshot()["hostOverlay"]["edges"] == {}
    assert providers.live_state()["hostOverlay"]["edges"] == {}


def test_collect_only_provider_is_excluded_from_both_overlays_and_stamp(claude_live, monkeypatch):
    from token_tracker import t3_projection
    monkeypatch.setattr(providers, "ENABLED_PROVIDERS", ("Claude", "Codex"))
    monkeypatch.setattr(providers, "POLICIES", load_policies({
        "TOKEN_TRACKER_CLAUDE_COLLECT": "true", "TOKEN_TRACKER_CLAUDE_SHOW": "true",
        "TOKEN_TRACKER_CODEX_COLLECT": "true", "TOKEN_TRACKER_CODEX_SHOW": "false"}))
    row = claude_live.add("visible", 60, title="Transcript")
    calls = []
    def poll(scope, **kwargs):
        calls.append(scope)
        edges = [("Codex:hidden", "Claude:visible")] if "Codex" in scope else []
        return t3_projection._publish(edges, {"visible": "Overlay"}, scope=scope)._replace(instance="test", generation=1, seq=1)
    monkeypatch.setattr(t3_projection, "poll", poll)
    monkeypatch.setattr(providers, "_provider_snapshot", lambda factory, name, accent, generation: {
        "name": name, "connected": True, "chats": [dict(row)] if name == "Claude" else [{"id": "hidden"}], "activity": []})
    full = providers.build_snapshot()
    live = providers.live_state()
    assert calls == [frozenset({"Claude"}), frozenset({"Claude"})]
    assert full["hostOverlay"] == live["hostOverlay"]
    assert full["hostOverlay"]["edges"] == {}
    assert full["hostOverlay"]["titles"] == {"Claude:visible": "Overlay"}
    assert full["providers"][0]["chats"][0]["title"] == "Transcript"
    assert full["structureStamp"] == live["structureStamp"]


def test_unbudgeted_payload_matches_today_apart_from_the_two_new_keys(claude_live):
    claude_live.index([claude_live.add("a", 60), claude_live.add("b", 3 * 3600), claude_live.add("c", 600)])
    plain = providers.live_state()
    budgeted = providers.live_state(budget_seconds=3600)
    assert plain["complete"] is True and plain["pendingChats"] == 0
    assert [chat["key"] for chat in plain["chats"]] == list(providers._LIVE_INDEX)  # payload keeps index order
    for payload in (plain, budgeted):
        for field in ("complete", "pendingChats", "generatedAt"):
            payload.pop(field)
    assert plain == budgeted


class PartialLive:
    """Fake live_state: `pending` counts down by one per call until complete."""

    def __init__(self, partial_rounds):
        self.partial_rounds = partial_rounds
        self.budgets = []

    def __call__(self, budget_seconds=None):
        self.budgets.append(budget_seconds)
        pending = max(0, self.partial_rounds - len(self.budgets) + 1)
        return {"chats": [{"key": f"Codex:{len(self.budgets)}"}], "graph": {"edges": {}},
                "complete": pending == 0, "pendingChats": pending}


def test_live_cache_publishes_partial_then_completes_without_a_caller(monkeypatch):
    fake = PartialLive(partial_rounds=2)
    monkeypatch.setattr(server, "live_state", fake)
    cache = server.LiveCache()
    cache._refresh()  # the one caller; every later round is started by the cache itself
    with cache.condition:
        assert cache.condition.wait_for(lambda: cache.value is not None and cache.value["complete"] is True
                                        and not cache.building, timeout=5)
    assert fake.budgets == [server.LIVE_BUILD_BUDGET_SECONDS] * 3
    cache._refresh()  # a complete value switches later rounds to the unbudgeted call
    assert fake.budgets[-1] is None
    assert cache.get() == cache.value


class StalledLive:
    """Fake live_state whose partial result never gets any closer to complete."""

    def __init__(self):
        self.budgets = []

    def __call__(self, budget_seconds=None):
        self.budgets.append(budget_seconds)
        return {"chats": [], "graph": {"edges": {}}, "complete": False, "pendingChats": 1}


def test_live_cache_backs_off_when_a_round_makes_no_progress(monkeypatch):
    fake = StalledLive()
    monkeypatch.setattr(server, "live_state", fake)
    cache = server.LiveCache()
    cache._refresh()
    with cache.condition:
        assert cache.condition.wait_for(lambda: not cache.building, timeout=5)
    time.sleep(0.2)
    assert len(fake.budgets) == 2  # the first round, then one round that showed no progress
    assert cache.retry_after > time.monotonic()  # backed off with the existing cooldown
    cache.completed_at = time.monotonic() - server.LIVE_REFRESH_TTL_SECONDS - 0.1
    cache.retry_after = 0.0
    cache.get()  # a later poll resumes the rounds, and that round stalls again
    with cache.condition:
        assert cache.condition.wait_for(lambda: not cache.building and len(fake.budgets) == 3, timeout=5)


def test_live_cache_snapshot_shutdown_releases_refresh_and_preserves_value(monkeypatch):
    previous = {"old": True}
    cache = server.LiveCache()
    cache.value = previous
    cache.building = True
    waiting = threading.Event()
    awakened = threading.Event()

    def wait_for_refresh():
        with cache.condition:
            waiting.set()
            if cache.condition.wait_for(lambda: not cache.building, timeout=2):
                awakened.set()

    waiter = threading.Thread(target=wait_for_refresh)
    waiter.start()
    assert waiting.wait(timeout=1)

    def cancel_live(**_kwargs):
        raise providers.SnapshotShutdown("provider snapshots are shutting down")

    monkeypatch.setattr(server, "live_state", cancel_live)
    cache._refresh()

    assert awakened.wait(timeout=0.5)
    waiter.join(timeout=1)
    assert not waiter.is_alive()
    assert cache.building is False
    assert cache.value is previous


# ------------------------------------------------------------------ lineage parity (deferred vs detailed)

LINEAGE_POLICIES = {
    "TOKEN_TRACKER_CODEX_COLLECT": "true", "TOKEN_TRACKER_CODEX_SHOW": "true",
    "TOKEN_TRACKER_CLAUDE_COLLECT": "true", "TOKEN_TRACKER_CLAUDE_SHOW": "true",
}


@pytest.fixture
def lineage_roster(tmp_path, monkeypatch):
    """Codex and Claude chats, all old enough to be deferred, plus the registry that proves an old link."""
    now = time.time()
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    monkeypatch.setattr(providers, "ENABLED_PROVIDERS", ("Codex", "Claude"))
    monkeypatch.setattr(providers, "LIMIT_ONLY_PROVIDERS", ())
    monkeypatch.setattr(providers, "POLICIES", load_policies(LINEAGE_POLICIES))
    monkeypatch.setattr(providers, "_LIVE_INDEX", {})
    monkeypatch.setattr(providers, "_LIVE_DETAILED", {})
    monkeypatch.setattr(providers, "_LIVE_INDEX_POLICY_GENERATION", None)
    sessions = tmp_path / "sessions" / "2026" / "11" / "02"
    sessions.mkdir(parents=True)

    def iso(seconds_ago):
        return datetime.fromtimestamp(now - seconds_ago, timezone.utc).isoformat().replace("+00:00", "Z")

    def write(path, records, age):
        path.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")
        os.utime(path, (now - age, now - age))
        return path

    def turn(identity, at_seconds_ago, parent=None):
        meta = {"id": identity, **({"parent_thread_id": parent} if parent else {})}
        return [{"type": "session_meta", "payload": meta},
                {"type": "event_msg", "timestamp": iso(at_seconds_ago), "payload": {"type": "task_started"}},
                {"type": "event_msg", "timestamp": iso(at_seconds_ago - 5), "payload": {"type": "task_complete"}}]

    root = write(sessions / "native-root.jsonl", turn("native-root", 3 * 3600), age=3 * 3600)
    child = write(sessions / "native-child.jsonl", turn("native-child", 3 * 3600, parent="native-root"), age=3 * 3600)
    exec_old = write(sessions / "exec-old.jsonl", turn("exec-old", 33 * 60), age=50 * 60)
    claude_old = tmp_path / "claude-old.jsonl"
    write(claude_old, [{"type": "assistant", "message": {"content": []}}], age=3 * 3600)
    filler = tmp_path / "claude-filler.jsonl"
    write(filler, [{"type": "assistant", "message": {"content": []}}], age=20 * 60)
    # A hook-backed Claude subagent and its parent session: the hook rows, not the transcript, name the parent.
    session = tmp_path / "claude-session.jsonl"
    write(session, [{"type": "assistant", "message": {"content": []}}], age=3 * 3600)
    subagent = tmp_path / "claude-session-agent.jsonl"
    write(subagent, [{"type": "assistant", "message": {"content": []}}], age=2 * 3600)
    hook_rows = [{"id": "session:agent", "parentId": "session", "title": "Explore the parser", "recordSource": "hook",
                  "status": "idle", "agentName": "explore"}]
    monkeypatch.setattr(claude_provider, "_cached_rows", lambda: [dict(row) for row in hook_rows])

    database = tmp_path / "state_5.sqlite"
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE IF NOT EXISTS threads (id, rollout_path, source, cwd, name, title, model, agent_path, archived, updated_at)")
        connection.executemany("INSERT OR REPLACE INTO threads VALUES (?,?,?,?,?,?,?,?,?,?)", [
            ("native-root", str(root), json.dumps("vscode"), str(tmp_path), "native-root", "native-root", None, None, 0, 1),
            # Native parent plus an older cached Claude parent: the native pair must win.
            ("native-child", str(child), json.dumps({"subagent": {"thread_spawn": {"parent_thread_id": "native-root"}}}),
             str(tmp_path), "native-child", "native-child", None, None, 0, 1),
            # An unparented exec run with a cached Claude parent.
            ("exec-old", str(exec_old), json.dumps("exec"), str(tmp_path), "exec-old", "exec-old", None, None, 0, 1),
        ])

    providers._index_live_paths([
        {"name": "Claude", "chats": [{"id": "old", "path": str(claude_old)}, {"id": "filler", "path": str(filler)},
                                    {"id": "session", "path": str(session)},
                                    {"id": "session:agent", "path": str(subagent), "parentId": "session"}]},
        {"name": "Codex", "chats": [
            {"id": "native-child", "path": str(child), "parentId": "old", "parentProvider": "Claude",
             "runStartedAt": iso(3 * 3600)},
            {"id": "exec-old", "path": str(exec_old), "parentId": "old", "parentProvider": "Claude",
             "runStartedAt": iso(33 * 60)},
        ]},
    ])
    runs = [{"thread_id": "exec-old", "codex_pid": 1, "codex_created": 1, "claude_session_id": "old",
             "last_seen": now - 50 * 60, "verified_at": 0, "method": "receipt"}]
    real_apply = agent_links.apply_exact_links
    monkeypatch.setattr(agent_links, "apply_exact_links", lambda grouped: real_apply(
        grouped, registry_path=tmp_path / "registry.json", registry_reader=lambda path: [dict(run) for run in runs],
        permission_check=lambda policies: True))
    return types.SimpleNamespace(index=providers._LIVE_INDEX)


def lineage(live):
    edges = live["graph"]["edges"]
    return {chat["key"]: (chat.get("parentId"), chat.get("parentProvider"), edges.get(chat["key"]))
            for chat in live["chats"]}


def test_native_parent_wins_over_older_cached_claude_parent_when_deferred(lineage_roster):
    live = providers.live_state(budget_seconds=-1)
    rows = {chat["key"]: chat for chat in live["chats"]}
    assert rows["Codex:native-child"]["detailPending"] is True
    assert (rows["Codex:native-child"]["parentId"], rows["Codex:native-child"]["parentProvider"]) == ("native-root", "Codex")
    assert live["graph"]["edges"]["Codex:native-child"] == "Codex:native-root"  # the native edge survives validation


def test_deferred_exec_with_an_old_cached_parent_matches_the_detailed_row(lineage_roster):
    # The run started 33 minutes ago, after the registry's 50-minute-old association: no parent.
    detailed = providers.live_state()
    assert lineage(detailed)["Codex:exec-old"] == (None, None, None)
    providers._LIVE_DETAILED.clear()
    deferred = providers.live_state(budget_seconds=-1)
    row = next(chat for chat in deferred["chats"] if chat["key"] == "Codex:exec-old")
    assert row.get("detailPending") is True, "the exec row must be deferred for this check to mean anything"
    assert lineage(deferred)["Codex:exec-old"] == (None, None, None)


def test_deferred_row_without_a_run_boundary_never_takes_the_historical_parent(lineage_roster):
    lineage_roster.index[("Codex:exec-old")]["identityRunStartedAt"] = None
    live = providers.live_state(budget_seconds=-1)
    row = next(chat for chat in live["chats"] if chat["key"] == "Codex:exec-old")
    assert row.get("detailPending") is True
    assert (row.get("parentId"), row.get("parentProvider")) == (None, None)


def test_deferred_and_detailed_lineage_agree_for_every_chat(lineage_roster):
    detailed = lineage(providers.live_state())
    providers._LIVE_DETAILED.clear()
    deferred_live = providers.live_state(budget_seconds=-1)
    deferred_rows = [chat["key"] for chat in deferred_live["chats"] if chat.get("detailPending")]
    assert len(deferred_rows) >= 3
    deferred = lineage(deferred_live)
    for key in deferred_rows:
        assert deferred[key] == detailed[key], key


def test_live_index_preserves_process_provenance_and_replaces_it_with_native_lineage(tmp_path, monkeypatch):
    monkeypatch.setattr(providers, "_LIVE_INDEX", {})
    monkeypatch.setattr(providers, "_LIVE_INDEX_POLICY_GENERATION", None)
    path = tmp_path / "child.jsonl"
    path.write_text("{}\n", encoding="utf-8")
    process_fields = {
        "parentId": "parent", "parentProvider": "Claude", "parentLinkMethod": "process",
        "linkSource": "process",
        "parentIncarnation": {"provider": "Claude", "id": "parent", "pid": 10, "created": 100},
        "childRunIdentity": {"provider": "Claude", "id": "child", "pid": 30, "created": 200},
    }
    providers._index_live_paths([{"name": "Claude", "chats": [
        {"id": "child", "path": str(path), **process_fields},
    ]}], "generation")
    entry = providers._LIVE_INDEX["Claude:child"]
    assert entry["linkSource"] == "process" and entry["parentIncarnation"]["pid"] == 10
    deferred = providers._deferred_live_row("Claude:child", entry, path.stat().st_mtime)
    assert deferred["linkSource"] == "process"
    assert deferred["childRunIdentity"]["pid"] == 30

    providers._index_live_paths([{"name": "Claude", "chats": [
        {"id": "child", "path": str(path)},
    ]}], "generation")
    assert providers._LIVE_INDEX["Claude:child"]["linkSource"] == "process"
    providers._sync_live_lineage_index([{"name": "Claude", "chats": [{"key": "Claude:child"}]}])
    assert "parentId" not in providers._LIVE_INDEX["Claude:child"]
    assert "linkSource" not in providers._LIVE_INDEX["Claude:child"]

    providers._index_live_paths([{"name": "Claude", "chats": [
        {"id": "child", "path": str(path), "parentId": "native-parent",
         "parentProvider": "Claude", "linkSource": "native"},
    ]}], "generation")
    native = providers._LIVE_INDEX["Claude:child"]
    assert (native["parentId"], native["parentProvider"], native["linkSource"]) == (
        "native-parent", "Claude", "native")

    codex_native = {**entry, "identityParentId": "native-root",
                    "identityParentProvider": "Codex"}
    deferred_native = providers._deferred_live_row("Codex:child", codex_native, path.stat().st_mtime)
    assert (deferred_native["parentId"], deferred_native["parentProvider"],
            deferred_native["linkSource"]) == ("native-root", "Codex", "native")
    assert deferred_native.get("parentIncarnation") is None


def test_missing_file_native_codex_parent_clears_old_process_provenance(lineage_roster):
    key = "Codex:native-child"
    indexed = lineage_roster.index[key]
    indexed.update(linkSource="process", parentLinkMethod="process",
                   parentIncarnation={"provider": "Claude", "id": "old", "pid": 10, "created": 100},
                   childRunIdentity={"provider": "Codex", "id": "native-child", "pid": 30, "created": 200})
    Path(indexed["path"]).unlink()
    live = providers.live_state()
    row = next(chat for chat in live["chats"] if chat["key"] == key)
    assert (row.get("parentId"), row.get("parentProvider"), row.get("linkSource")) == (
        "native-root", "Codex", "native")
    assert row.get("parentIncarnation") is None and row.get("childRunIdentity") is None


def test_hook_backed_claude_subagent_keeps_its_parent_when_deferred(lineage_roster):
    detailed_live = providers.live_state()
    detailed = next(chat for chat in detailed_live["chats"] if chat["key"] == "Claude:session:agent")
    assert detailed["parentId"] == "session"
    providers._LIVE_DETAILED.clear()
    deferred_live = providers.live_state(budget_seconds=-1)
    deferred = next(chat for chat in deferred_live["chats"] if chat["key"] == "Claude:session:agent")
    assert deferred.get("detailPending") is True, "the subagent must be deferred for this check to mean anything"
    assert (deferred.get("parentId"), deferred.get("parentProvider")) == (detailed.get("parentId"), detailed.get("parentProvider"))
    assert deferred_live["graph"]["edges"]["Claude:session:agent"] == detailed_live["graph"]["edges"]["Claude:session:agent"] == "Claude:session"


def test_hook_subagent_discovered_before_snapshot_has_snapshot_parent(claude_live, monkeypatch):
    now = time.time()
    projects = claude_live.tmp / "projects"
    project = projects / "project"
    child_dir = project / "session" / "subagents"
    child_dir.mkdir(parents=True)
    (project / "session.jsonl").write_text('{}\n', encoding="utf-8")
    (child_dir / "agent-child.jsonl").write_text('{}\n', encoding="utf-8")
    events = claude_live.tmp / "events"
    events.mkdir()
    records = [
        {"ts": now - 2, "event": "UserPromptSubmit", "session_id": "session", "claude_pid": 4242, "claude_pid_created": 777},
        {"ts": now - 1, "event": "SubagentStart", "session_id": "session", "claude_pid": 4242, "claude_pid_created": 777,
         "agent_id": "child", "agent_type": "explore"},
    ]
    (events / claude_events.day_names(now)[1]).write_text(
        ''.join(json.dumps(record) + '\n' for record in records), encoding="utf-8")
    snapshot_rows = claude_provider.build_rows(now, lambda *_: True, events, projects)
    child = next(row for row in snapshot_rows if row["id"] == "session:child")
    monkeypatch.setattr(claude_provider, "_cached_rows", lambda: snapshot_rows)
    monkeypatch.setattr(claude_provider, "live_discovery_rows",
                        lambda: claude_provider.public_rows(snapshot_rows, keep_path=True))

    live = providers.live_state()
    row = next(row for row in live["chats"] if row["key"] == "Claude:session:child")
    assert row["parentId"] == child["parentId"] == "session"
    assert row.get("parentProvider") is None
    assert live["graph"]["edges"][row["key"]] == "Claude:session"


def test_live_discovery_refreshes_replaced_claude_path_and_parent(claude_live, monkeypatch):
    old = claude_live.add("old-path", 3 * 3600)
    new = claude_live.add("new-path", 3 * 3600)
    filler = claude_live.add("filler-path", 2 * 3600)
    rows = [{"id": "session:child", "path": old["path"], "parentId": "session",
             "title": "old title", "agentName": "old agent", "recordSource": "hook"}]
    monkeypatch.setattr(claude_provider, "live_discovery_rows", lambda: [dict(row) for row in rows])
    monkeypatch.setattr(claude_provider, "_cached_rows", lambda: rows)
    claude_live.index([{"id": "filler", "path": filler["path"]}])
    first = providers.live_state()
    assert next(row for row in first["chats"] if row["key"] == "Claude:session:child")["parentId"] == "session"
    key = "Claude:session:child"
    assert providers._LIVE_DETAILED[key][0] == old["path"]

    # Replace the path between consecutive live polls, with no snapshot refresh.
    providers._LIVE_INDEX[key]["contextTokens"] = 123
    from pathlib import Path
    Path(old["path"]).unlink()
    rows[0].update(path=new["path"], title="new title", agentName="new agent", parentId="new-session")
    providers._LIVE_DETAILED.pop("Claude:filler")  # the newer filler takes the forced budget slot
    real_state = providers._claude_transcript_state
    reads = []

    def recording(path):
        if str(path) == new["path"]:
            assert key not in providers._LIVE_DETAILED
        reads.append(str(path))
        return real_state(path)

    monkeypatch.setattr(providers, "_claude_transcript_state", recording)
    live = providers.live_state(budget_seconds=-1)
    row = next(row for row in live["chats"] if row["key"] == key)
    assert new["path"] in reads and not row.get("detailPending")
    assert (row["parentId"], row["parentProvider"]) == ("new-session", None)
    assert providers._LIVE_INDEX[key]["path"] == new["path"]
    assert providers._LIVE_INDEX[key].get("contextTokens") is None
    assert providers._LIVE_DETAILED[key][0] == new["path"]

    # Same-path discovery refreshes identity while retaining detailed observations.
    providers._LIVE_INDEX[key]["contextTokens"] = 123
    rows[0].update(title="latest title", agentName="latest agent", parentId="latest-session")
    monkeypatch.setattr(providers, "_claude_transcript_state", real_state)
    providers.live_state()
    assert providers._LIVE_INDEX[key]["contextTokens"] == 123
    assert providers._LIVE_INDEX[key]["title"] == "latest title"
    assert providers._LIVE_INDEX[key]["agentName"] == "latest agent"
    assert providers._LIVE_INDEX[key]["parentId"] == "latest-session"


def test_live_overlay_sends_explicit_nulls_for_cleared_execution_fields(lineage_roster):
    # Absent means "no change" to the client; only an explicit null clears a stale value.
    live = providers.live_state(budget_seconds=-1)
    codex = [chat for chat in live["chats"] if chat["key"].startswith("Codex:")]
    assert codex
    for chat in codex:
        for field in ("retainedRun", "stoppedAt", "runPid", "runBindingUnresolved", "parentId", "parentProvider"):
            assert field in chat, (chat["key"], field)
        assert chat["retainedRun"] is None and chat["stoppedAt"] is None


def test_a_linking_failure_is_recorded_by_type_only(lineage_roster, monkeypatch, caplog):
    from token_tracker import debug_report

    def fail(grouped):
        raise KeyError(r"C:\Users\someone\private chat")
    monkeypatch.setattr(agent_links, "apply_exact_links", fail)
    monkeypatch.setattr(providers, "_provider_snapshot", lambda factory, name, *args: {
        "name": name, "connected": True, "chats": [], "activity": []})
    monkeypatch.setattr(providers, "_LINK_FAILURE_LOGGED_AT", {})
    report, logger = debug_report.ReportLogHandler(), logging.getLogger(providers.__name__)
    logger.addHandler(report)
    try:
        for _ in range(2):  # repeats stay quiet
            assert providers.live_state()["chats"]
            assert len(providers.build_snapshot()["providers"]) == 2
        started = min(providers._LINK_FAILURE_LOGGED_AT.values())
        monkeypatch.setattr(providers.time, "monotonic", lambda: started + 599)
        providers._log_link_failure("live update", KeyError())
        providers._log_link_failure("full refresh", KeyError())
    finally:
        logger.removeHandler(report)
    assert [record.getMessage() for record in caplog.records if record.name == providers.__name__] == [
        "Exact chat linking failed in live update (KeyError)", "Exact chat linking failed in full refresh (KeyError)"]
    assert "private" not in caplog.text and "Traceback" not in caplog.text
    assert [(row[0], row[3]) for row in report.records] == [("token_tracker.providers", "KeyError")] * 2
    monkeypatch.setattr(providers.time, "monotonic", lambda: started + 700)
    providers._log_link_failure("live update", KeyError())
    assert len([record for record in caplog.records if record.name == providers.__name__]) == 3, "it still shows after ten minutes"
