"""Insights labels come from evidence, never from a guessed kind."""

from __future__ import annotations

import json

import pytest

from test_ledger_breakdown import Db, call, records, utc_and_fresh_cache  # noqa: F401  (autouse fixture)
from test_ledger_support import ledger_guard  # noqa: F401  (autouse)

from token_tracker import ledger_ingest
from token_tracker import ledger_store as store
from token_tracker.providers import ChatNames


def evidence(db, provider, thread, **state):
    with store.transaction(db.conn) as conn:
        store.save_source(conn, provider, f"{provider}/{thread}/{len(state)}", generation=1, byte_offset=0,
                          head_key=None, state={"thread": thread, **state})
        db.bump(conn)


def kinds_by_chat(payload):
    return {payload["chats"][item["chat"]]["id"]: item["kindName"] for item in records(payload)}


@pytest.mark.parametrize("provider,thread,rule,state,expected", [
    ("Claude", "main", "sandbox-read-only", {}, "~own"),
    ("Claude", "main", "tag", {}, "research"),
    ("Claude", "agent-a", "agent-type", {"sub": True}, "~none"),
    ("Claude", "agent-reset", "agent-type", {}, "~none"),
    ("Claude", "agent-a", "tag", {"sub": True}, "research"),
    ("Codex", "cx", "sandbox-read-only", {"interactive": True}, "~own"),
    ("Codex", "cx", "top-level-interactive", {}, "~own"),
    ("Codex", "cx", "sandbox-read-only", {}, "~none"),
    ("Codex", "cx", "task-check", {}, "~none"),
    ("Codex", "cx", "unclassified", {}, "~none"),
    ("Codex", "cx", "exec-review", {"sub": True}, "review"),
    ("Codex", "cx", "task-check", {"exec_review": True}, "review"),
    ("Codex", "cx", "agent-type", {"sub": True, "interactive": True}, "~none"),
])
def test_label_of_each_rule(tmp_path, monkeypatch, provider, thread, rule, state, expected):
    db = Db(tmp_path / "data")
    db.fact(provider, "a", thread=thread, rule=rule, kind="research")
    evidence(db, provider, thread, **state)
    assert kinds_by_chat(call(db, monkeypatch=monkeypatch)) == {
        (None if thread.startswith("agent-") else thread): expected}
    db.override(provider, thread, "chore")
    assert set(kinds_by_chat(call(db, monkeypatch=monkeypatch)).values()) == {"chore"}


def test_a_name_arriving_without_a_new_revision_relabels(tmp_path, monkeypatch):
    db = Db(tmp_path / "data")
    db.fact("Codex", "a", thread="cx", rule="top-level-interactive", kind="lead")
    assert call(db, monkeypatch=monkeypatch)["kinds"] == ["~own"]
    names = {"Codex": ChatNames(roots={}, titles={}, agents={"cx": "x"})}
    assert call(db, names=names, monkeypatch=monkeypatch)["kinds"] == ["~none"]


def test_tag_then_untagged_use_breaks_and_totals(tmp_path, monkeypatch):
    db = Db(tmp_path / "data")
    db.fact("Claude", "a", thread="s", rule="tag", kind="lead")
    db.fact("Claude", "b", thread="s", rule="top-level-interactive", kind="lead", inp=5000)
    db.fact("Claude", "c", thread="s", rule="sandbox-read-only", kind="research", inp=7000)
    db.stage("Claude", "c", thread="s", rule="tag", kind="check", inp=7000, merge=True)  # a re-read keeps its label
    db.stage("Claude", "d", thread="s", rule="tag", kind="check", inp=3000)
    with store.transaction(db.conn) as conn:
        conn.execute("UPDATE facts SET break_reload=400")
        db.bump(conn)
    payload = call(db, monkeypatch=monkeypatch)
    assert sorted(payload["kinds"]) == ["check", "lead", "~own"]
    fresh = {}
    for row in records(payload):
        fresh[row["kind"]] = fresh.get(row["kind"], 0) + row["tokNew"]
    for row in payload["breaks"]["rows"]:
        item = dict(zip(payload["breaks"]["columns"], row))
        assert item["tokens"] <= fresh[item["kind"]]
    tokens = sum(row["tokOut"] + row["tokNew"] + row["tokRead"] for row in records(payload))
    assert tokens == (1000 + 100) + (5000 + 100) + (7000 + 100) + (3000 + 100)  # the stored totals, unchanged by the labels


def test_replay_keeps_what_the_path_is():
    old = {"thread": "t", "sub": True, "agent_type": "scout", "interactive": False, "exec_review": True,
           "slug": "gone"}
    state = ledger_ingest._replay_state(10, old)
    assert (state["thread"], state["sub"], state["agent_type"], state["exec_review"], state["slug"]) == (
        "t", True, "scout", True, None)
    assert ledger_ingest._replay_state(10)["thread"] is None
