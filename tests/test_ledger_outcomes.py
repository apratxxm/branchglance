"""Job outcomes: segment rows, outcome lines, own-history rules, provisional lifecycle and migration 5.

Failure scenarios F1-F13 come from the reviewed design (A:/pisha/notes/outcome-recording-design.md).
F5 (payload range) and F6 (override movement) are phase 2 and are not covered here.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from test_ledger_support import (  # ledger_guard is autouse
    DAY_END, HOUR_START, claude_file, claude_response, clock_at, codex_count, codex_file, make_roots,
    stamp, write_jsonl,
)

from token_tracker import ledger_ingest, ledger_model, ledger_store as store
from token_tracker import ledger_classify as classify_mod
from token_tracker.ledger import Ledger

ALL = {"Claude": True, "Codex": True}
CLAUDE, CODEX = ledger_model.CLAUDE, ledger_model.CODEX


def open_ledger(tmp_path):
    data, claude, codex = make_roots(tmp_path)
    return Ledger(data, claude_root=claude, codex_root=codex, clock=clock_at(3600)), claude, codex


# ----------------------------------------------------------------- item builders

def cl_user(seconds, text, uuid, *, timestamp=True):
    item = {"type": "user", "uuid": uuid, "message": {"role": "user", "content": text}}
    if timestamp:
        item["timestamp"] = stamp(seconds)
    return item


def cl_result(seconds, msg_id, *texts, usage=True, uuid=None):
    message = {"id": msg_id, "model": "claude-haiku-5-5", "role": "assistant",
               "content": [{"type": "text", "text": text} for text in texts]}
    if usage:
        message["usage"] = {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 0}
    item = {"type": "assistant", "timestamp": stamp(seconds), "message": message}
    if uuid:
        item["uuid"] = uuid
    return item


def cl_tool_result(seconds, uuid, text):
    return {"type": "user", "uuid": uuid, "timestamp": stamp(seconds),
            "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": text}]}}


def cx_session(thread, seconds):
    return {"type": "session_meta", "timestamp": stamp(seconds),
            "payload": {"id": thread, "timestamp": stamp(seconds), "source": "cli"}}


def cx_prompt(seconds, text):
    return {"type": "response_item", "timestamp": stamp(seconds),
            "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]}}


def cx_event_prompt(seconds, text):
    return {"type": "event_msg", "timestamp": stamp(seconds),
            "payload": {"type": "user_message", "message": text}}


def cx_result(seconds, text, item_id=None):
    payload = {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": text}]}
    if item_id is not None:
        payload["id"] = item_id
    return {"type": "response_item", "timestamp": stamp(seconds), "payload": payload}


# ----------------------------------------------------------------- queries

def segment_rows(ledger, provider=None):
    sql = ("SELECT provider, segment_id, thread_id, tag_kind, tag_epoch, provisional FROM segments "
           + ("WHERE provider=? " if provider else "") + "ORDER BY tag_epoch, segment_id")
    return ledger.conn.execute(sql, (provider,) if provider else ()).fetchall()


def outcome_rows(ledger, provider=None):
    sql = ("SELECT provider, message_key, segment_id, type, value, high, medium, low, at_epoch, provisional "
           "FROM outcomes " + ("WHERE provider=? " if provider else "") + "ORDER BY at_epoch, message_key")
    return ledger.conn.execute(sql, (provider,) if provider else ()).fetchall()


def gap_count(ledger, kind):
    return ledger.conn.execute("SELECT COUNT(*) FROM gaps WHERE kind=?", (kind,)).fetchone()[0]


def latest_outcome(ledger, segment_id):
    """The latest line of a segment (read-time rule: max at_epoch, ties by message key)."""
    row = ledger.conn.execute("SELECT type, value FROM outcomes WHERE segment_id=? "
                              "ORDER BY at_epoch DESC, message_key DESC LIMIT 1", (segment_id,)).fetchone()
    return row


def replay_from_start(ledger, path, provider):
    """Forget a source's cursor so the next pass reads the file again from offset 0."""
    ledger.conn.execute("DELETE FROM sources WHERE provider=? AND path_key=?",
                        (provider, ledger_ingest.path_key(path)))


def segment_id_for(provider, *parts):
    return ledger_model.fact_key(provider, "segment", *parts)


# ----------------------------------------------------------------- parsing (ledger_classify.outcome_line)

@pytest.mark.parametrize("text, expected", [
    ("status: done", ("status", "done")),
    ("status: partial\nmore detail below", ("status", "partial")),
    ("\n\nstatus: blocked", ("status", "blocked")),
    ("verdict: changes_needed findings: 2/0/1", ("verdict", "changes_needed", 2, 0, 1)),
    ("verdict: no_material_issues findings: 0/0/0\nall good", ("verdict", "no_material_issues", 0, 0, 0)),
    ("Status: Done", ("near_miss",)),                      # case differs: near miss, not a result
    ("status: done \t", ("status", "done")),               # trailing whitespace is not drift
    ("**verdict: changes_needed findings: 1/0/0**", ("near_miss",)),  # markdown emphasis
    ("`status: done`", ("near_miss",)),                    # backticks
    ("# status: done", ("near_miss",)),                    # heading mark
    ("  status: done", ("near_miss",)),                    # indented
    ("_status: partial_", ("near_miss",)),                 # underscore emphasis
    ("status: cancelled", ("near_miss",)),                 # unknown word
    ("verdict: changes_needed findings: 2/0", ("near_miss",)),
    ("verdict: ok findings: 0/0/0", ("near_miss",)),
    ("> status: done", None),                              # quoted
    ("```\nstatus: done\n```", None),                      # fenced
    ("Here is the result.\nstatus: done", None),           # not the first line
    ("", None),
    (None, None),
])
def test_outcome_line_parsing(text, expected):
    result = classify_mod.outcome_line(text)
    if expected is None:
        assert result is None
    elif expected == ("near_miss",):
        assert result["type"] == "near_miss" and result["value"] is None
    elif len(expected) == 2:
        assert (result["type"], result["value"]) == expected
    else:
        assert (result["type"], result["value"], result["high"], result["medium"], result["low"]) == expected


# ----------------------------------------------------------------- Claude: segments and outcome lines

def test_claude_brief_and_result_record_segment_outcome_and_linked_fact(tmp_path):
    ledger, claude, _ = open_ledger(tmp_path)
    write_jsonl(claude_file(claude, "s1"), [cl_user(5, "kind: build", "u1"), cl_result(10, "m1", "status: done")])
    ledger.ingest(ALL)
    [segment] = segment_rows(ledger, CLAUDE)
    assert segment[1] == segment_id_for(CLAUDE, "u1")
    assert segment[2:] == ("s1", "build", HOUR_START + 5, 0)
    [outcome] = outcome_rows(ledger, CLAUDE)
    assert outcome[2] == segment[1]
    assert outcome[3:5] == ("status", "done")
    assert outcome[5:9] == (None, None, None, HOUR_START + 10)
    fact_segments = ledger.conn.execute("SELECT DISTINCT segment_id FROM facts WHERE provider='Claude'").fetchall()
    assert fact_segments == [(segment[1],)]


def test_forwarded_and_tool_result_text_is_never_recorded(tmp_path):
    """Result text quoted in a later user message or a tool result is not a worker result (no rows)."""
    ledger, claude, _ = open_ledger(tmp_path)
    write_jsonl(claude_file(claude, "s1"), [
        cl_user(5, "kind: build", "u1"),
        cl_result(10, "m1", "status: done"),
        cl_user(15, "Worker said:\nstatus: partial", "u2"),
        cl_tool_result(20, "u3", "status: blocked"),
    ])
    ledger.ingest(ALL)
    [outcome] = outcome_rows(ledger, CLAUDE)
    assert (outcome[3], outcome[4]) == ("status", "done")


@pytest.mark.parametrize("text", [
    "```\nstatus: done\n```",
    "> status: done",
    "Here is the result.\nstatus: done",
])
def test_fenced_quoted_or_late_lines_record_nothing(tmp_path, text):
    ledger, claude, _ = open_ledger(tmp_path)
    write_jsonl(claude_file(claude, "s1"), [cl_user(5, "kind: build", "u1"), cl_result(10, "m1", text)])
    ledger.ingest(ALL)
    assert len(segment_rows(ledger, CLAUDE)) == 1
    assert outcome_rows(ledger, CLAUDE) == []


@pytest.mark.parametrize("text, word", [
    ("Status: Done", "Status: Done"),
    ("status: done trailing", "status: done trailing"),
    ("status: cancelled", "status: cancelled"),
    ("verdict: changes_needed findings: 2/0", "verdict: changes_needed findings: 2/0"),
])
def test_near_miss_is_one_row_and_replay_does_not_inflate_it(tmp_path, text, word):
    ledger, claude, _ = open_ledger(tmp_path)
    path = claude_file(claude, "s1")
    write_jsonl(path, [cl_user(5, "kind: build", "u1"), cl_result(10, "m1", text)])
    ledger.ingest(ALL)
    replay_from_start(ledger, path, CLAUDE)
    ledger.ingest(ALL)
    rows = outcome_rows(ledger, CLAUDE)
    assert len(rows) == 1
    assert (rows[0][3], rows[0][4]) == ("near_miss", None)


def test_first_status_line_with_trailing_lines_is_still_a_result(tmp_path):
    ledger, claude, _ = open_ledger(tmp_path)
    write_jsonl(claude_file(claude, "s1"), [cl_user(5, "kind: build", "u1"),
                                            cl_result(10, "m1", "status: done\nextra notes here")])
    ledger.ingest(ALL)
    [outcome] = outcome_rows(ledger, CLAUDE)
    assert (outcome[3], outcome[4]) == ("status", "done")


def test_blocked_then_done_in_one_segment_keeps_both_rows_and_latest_is_done(tmp_path):
    ledger, claude, _ = open_ledger(tmp_path)
    write_jsonl(claude_file(claude, "s1"), [
        cl_user(5, "kind: build", "u1"),
        cl_result(10, "m1", "status: blocked"),
        cl_result(20, "m2", "status: done"),
    ])
    ledger.ingest(ALL)
    assert len(segment_rows(ledger, CLAUDE)) == 1
    assert [(row[3], row[4]) for row in outcome_rows(ledger, CLAUDE)] == [("status", "blocked"), ("status", "done")]
    [segment] = segment_rows(ledger, CLAUDE)
    assert latest_outcome(ledger, segment[1]) == ("status", "done")


def test_full_replay_from_offset_zero_keeps_segment_and_outcome_ids(tmp_path):
    """F1: replaying a file with three tagged segments gives the same three segment ids and outcome rows."""
    ledger, claude, codex = open_ledger(tmp_path)
    claude_path = claude_file(claude, "s1")
    write_jsonl(claude_path, [
        cl_user(5, "kind: build", "u1"), cl_result(10, "m1", "status: done"),
        cl_user(15, "kind: review", "u2"), cl_result(20, "m2", "verdict: changes_needed findings: 1/2/0"),
        cl_user(25, "kind: check", "u3"), cl_result(30, "m3", "status: partial"),
    ])
    codex_path = codex_file(codex, "T9-a")
    write_jsonl(codex_path, [cx_session("T9", 10), cx_prompt(20, "kind: research"),
                             cx_result(30, "status: blocked", "r1"), codex_count(35, input_tokens=5, output_tokens=2)])
    ledger.ingest(ALL)
    before = (segment_rows(ledger), outcome_rows(ledger))
    replay_from_start(ledger, claude_path, CLAUDE)
    replay_from_start(ledger, codex_path, CODEX)
    ledger.ingest(ALL)
    assert (segment_rows(ledger), outcome_rows(ledger)) == before
    assert len(before[0]) == 4 and len(before[1]) == 4


def test_copied_claude_item_with_same_uuid_collapses_to_one_segment(tmp_path):
    """F12: a resumed copy keeps the tag item uuid, so the copied brief is one segment and the copied result one row."""
    ledger, claude, _ = open_ledger(tmp_path)
    write_jsonl(claude_file(claude, "s1"), [cl_user(5, "kind: build", "u1"), cl_result(10, "m1", "status: done")])
    write_jsonl(claude_file(claude, "s2"), [cl_user(5, "kind: build", "u1"), cl_result(10, "m1", "status: done"),
                                            cl_result(20, "m2", "status: partial")])
    ledger.ingest(ALL)
    assert len(segment_rows(ledger, CLAUDE)) == 1
    rows = outcome_rows(ledger, CLAUDE)
    assert [(row[3], row[4]) for row in rows] == [("status", "done"), ("status", "partial")]
    assert {row[2] for row in rows} == {segment_id_for(CLAUDE, "u1")}


def test_claude_first_text_block_decides_across_streamed_items(tmp_path):
    """F7: only the first text block of a message counts; an item without usage is still read."""
    ledger, claude, _ = open_ledger(tmp_path)
    write_jsonl(claude_file(claude, "s1"), [
        cl_user(5, "kind: build", "u1"),
        cl_result(10, "m1", "Working on it."),                      # first text block of m1
        cl_result(11, "m1", "status: done", usage=False),           # second block of m1: ignored
        cl_result(12, "m2", "Plan first", "status: done"),          # second text block in one item: ignored
        cl_result(13, "m3", "status: partial", usage=False),        # no usage: still parsed
    ])
    ledger.ingest(ALL)
    rows = outcome_rows(ledger, CLAUDE)
    assert [(row[2] == segment_id_for(CLAUDE, "u1"), row[3], row[4]) for row in rows] == [(True, "status", "partial")]


def test_untimed_claude_tag_opens_no_segment_and_records_a_gap(tmp_path):
    """A tag with no usable timestamp: the facts keep their kind, no segment row, one untimed-tag gap."""
    ledger, claude, _ = open_ledger(tmp_path)
    write_jsonl(claude_file(claude, "s1"), [cl_user(5, "kind: build", "u9", timestamp=False),
                                            cl_result(10, "m1", "status: done")])
    ledger.ingest(ALL)
    assert segment_rows(ledger, CLAUDE) == []
    assert outcome_rows(ledger, CLAUDE) == []
    assert ledger.conn.execute("SELECT kind, segment_id FROM facts WHERE provider='Claude'").fetchall() == [("build", None)]
    assert gap_count(ledger, "untimed-tag") == 1


def test_confirmed_segment_survives_a_rewrite_that_drops_its_tag(tmp_path):
    """F13: a confirmed segment whose tag disappears in a rewrite is kept, and a gap is recorded."""
    ledger, claude, _ = open_ledger(tmp_path)
    path = claude_file(claude, "s1")
    write_jsonl(path, [cl_user(5, "kind: build", "u1"), cl_result(10, "m1", "status: done")])
    ledger.ingest(ALL)
    before = len(path.read_bytes())
    write_jsonl(path, [cl_result(10, "m1", "status: done")])  # same result, tag gone, file shorter
    assert len(path.read_bytes()) < before
    ledger.ingest(ALL)
    [segment] = segment_rows(ledger, CLAUDE)
    assert segment[5] == 0
    assert len(outcome_rows(ledger, CLAUDE)) == 1
    assert gap_count(ledger, "rewrite-lowered-confirmed") >= 1


# ----------------------------------------------------------------- Codex

def test_codex_response_and_event_copies_open_one_segment(tmp_path):
    """F9: a prompt written as response_item and event_msg is one segment; the result is one row."""
    ledger, _, codex = open_ledger(tmp_path)
    write_jsonl(codex_file(codex, "T1-a"), [
        cx_session("T1", 10), cx_prompt(20, "kind: review"), cx_event_prompt(20, "kind: review"),
        cx_result(30, "verdict: no_material_issues findings: 0/0/0", "r1"),
        codex_count(35, input_tokens=10, output_tokens=5),
    ])
    ledger.ingest(ALL)
    [segment] = segment_rows(ledger, CODEX)
    assert segment[3] == "review"
    [outcome] = outcome_rows(ledger, CODEX)
    assert (outcome[3], outcome[4], outcome[5], outcome[6], outcome[7]) == ("verdict", "no_material_issues", 0, 0, 0)
    assert ledger.conn.execute("SELECT DISTINCT segment_id FROM facts WHERE provider='Codex'").fetchall() == [(segment[1],)]


def test_event_only_rollout_opens_segments_from_user_messages(tmp_path):
    """F9: a file with no response_item user messages takes its segments from event_msg user messages."""
    ledger, _, codex = open_ledger(tmp_path)
    write_jsonl(codex_file(codex, "T2-a"), [cx_session("T2", 10), cx_event_prompt(20, "kind: build")])
    ledger.ingest(ALL)
    [segment] = segment_rows(ledger, CODEX)
    assert (segment[2], segment[3]) == ("T2", "build")


def test_codex_child_copied_parent_briefs_and_results_record_nothing(tmp_path):
    """F2: copied parent briefs and results before this session began make no segment and no outcome."""
    ledger, _, codex = open_ledger(tmp_path)
    write_jsonl(codex_file(codex, "CHILD-a"), [
        cx_session("CHILD", 100),
        cx_session("PARENT", 50),                       # copied parent metadata
        cx_prompt(50, "kind: build"),                   # copied parent brief
        cx_result(60, "status: done", "p1"),            # copied parent result
        cx_prompt(120, "kind: review"),                 # the child's own brief
        cx_result(130, "status: partial", "c1"),        # the child's own result
    ])
    ledger.ingest(ALL)
    [segment] = segment_rows(ledger, CODEX)
    assert segment[3] == "review"
    [outcome] = outcome_rows(ledger, CODEX)
    assert (outcome[3], outcome[4]) == ("status", "partial")
    assert segment[1] == segment_id_for(CODEX, "CHILD", json.dumps(
        {"type": "response_item", "timestamp": stamp(120),
         "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "kind: review"}]}},
        sort_keys=True))


def test_copied_codex_tag_sets_fact_kind_without_a_segment_row(tmp_path):
    """F10: a copied tag still sets its facts' kind, with segment_id NULL and no segments row."""
    ledger, _, codex = open_ledger(tmp_path)
    write_jsonl(codex_file(codex, "CHILD-b"), [cx_session("CHILD", 100), cx_prompt(50, "kind: build"),
                                               codex_count(120, input_tokens=10, output_tokens=5)])
    ledger.ingest(ALL)
    assert ledger.conn.execute("SELECT kind, segment_id, segment_turn FROM facts WHERE provider='Codex'").fetchall() \
        == [("build", None, "CHILD#1")]
    assert segment_rows(ledger, CODEX) == []


def test_carried_segment_without_id_records_no_rows(tmp_path):
    """F11: a segment carried over from before schema 5 (no id) keeps its facts' kind and records nothing."""
    ledger, _, codex = open_ledger(tmp_path)
    write_jsonl(codex_file(codex, "T3-a"), [cx_session("T3", 10), cx_prompt(20, "kind: review"),
                                            codex_count(25, input_tokens=10, output_tokens=5)])
    ledger.ingest(ALL)
    [(counters_text,)] = ledger.conn.execute("SELECT counters FROM threads WHERE provider='Codex' AND thread_id='T3'").fetchall()
    counters = json.loads(counters_text)
    counters["segment"].pop("id")
    counters["segment"].pop("tag_epoch")
    ledger.conn.execute("UPDATE threads SET counters=? WHERE provider='Codex' AND thread_id='T3'",
                        (json.dumps(counters, sort_keys=True),))
    write_jsonl(codex_file(codex, "T3-b"), [cx_session("T3", 100), cx_result(110, "status: done", "r2"),
                                            codex_count(115, input_tokens=30, output_tokens=10)])
    ledger.ingest(ALL)
    assert len(segment_rows(ledger, CODEX)) == 1
    assert outcome_rows(ledger, CODEX) == []
    assert ledger.conn.execute("SELECT COUNT(*) FROM facts WHERE provider='Codex' AND segment_id IS NULL "
                               "AND kind='review'").fetchone()[0] == 1


def test_codex_user_text_with_status_line_is_not_a_result(tmp_path):
    ledger, _, codex = open_ledger(tmp_path)
    write_jsonl(codex_file(codex, "T4-a"), [cx_session("T4", 10), cx_prompt(20, "kind: build"),
                                            cx_prompt(25, "status: done"), cx_event_prompt(26, "status: done")])
    ledger.ingest(ALL)
    assert len(segment_rows(ledger, CODEX)) == 1
    assert outcome_rows(ledger, CODEX) == []


# ----------------------------------------------------------------- store lifecycle (provisional rows)

def _segment(segment_id="seg-a", provider=CLAUDE):
    return {"provider": provider, "segment_id": segment_id, "thread_id": "T", "tag_kind": "build", "tag_epoch": 1}


def _outcome(message_key, *, segment_id="seg-a", value="done", at=10, provider=CLAUDE):
    return {"provider": provider, "message_key": message_key, "segment_id": segment_id, "type": "status",
            "value": value, "high": None, "medium": None, "low": None, "at_epoch": at}


def test_rollback_removes_only_provisional_rows_and_confirmed_result_stays_latest(tmp_path):
    """F3: confirmed A, provisional B in one segment; rollback keeps A, and A is the latest line."""
    ledger, _, _ = open_ledger(tmp_path)
    conn = ledger.conn
    with store.transaction(conn):
        store.upsert_segment(conn, _segment(), source_key="src", generation=1, provisional=False)
        store.upsert_outcome(conn, _outcome("mA", value="done", at=10), source_key="src", generation=1, provisional=False)
        store.upsert_outcome(conn, _outcome("mB", value="partial", at=20), source_key="src", generation=2, provisional=True)
    assert latest_outcome(ledger, "seg-a") == ("status", "partial")
    with store.transaction(conn):
        store.discard_provisional(conn, CLAUDE, "src")
    assert [row[1] for row in outcome_rows(ledger, CLAUDE)] == ["mA"]
    assert latest_outcome(ledger, "seg-a") == ("status", "done")
    assert len(segment_rows(ledger, CLAUDE)) == 1


def test_promotion_confirms_provisional_rows_so_a_later_rollback_keeps_them(tmp_path):
    ledger, _, _ = open_ledger(tmp_path)
    conn = ledger.conn
    with store.transaction(conn):
        store.upsert_segment(conn, _segment(), source_key="src", generation=1, provisional=True)
        store.upsert_outcome(conn, _outcome("mA"), source_key="src", generation=1, provisional=True)
    with store.transaction(conn):
        assert store.promote_records(conn, CLAUDE, "src", 1)
    with store.transaction(conn):
        store.discard_provisional(conn, CLAUDE, "src")
    assert [row[1] for row in outcome_rows(ledger, CLAUDE)] == ["mA"]
    assert segment_rows(ledger, CLAUDE)[0][5] == 0


def test_confirmed_copy_confirms_a_provisional_row_from_another_source(tmp_path):
    """A copy that confirms first owns the row; the provisional source's rollback cannot remove it."""
    ledger, _, _ = open_ledger(tmp_path)
    conn = ledger.conn
    with store.transaction(conn):
        store.upsert_outcome(conn, _outcome("mA"), source_key="src-1", generation=1, provisional=True)
        store.upsert_outcome(conn, _outcome("mA"), source_key="src-2", generation=3, provisional=False)
    with store.transaction(conn):
        store.discard_provisional(conn, CLAUDE, "src-1")
    assert [row[1] for row in outcome_rows(ledger, CLAUDE)] == ["mA"]


# ----------------------------------------------------------------- migration and purge

def test_migration_four_to_five_leaves_existing_facts_unchanged(tmp_path, monkeypatch):
    original = store.MIGRATIONS.copy()
    monkeypatch.setattr(store, "MIGRATIONS", {v: steps for v, steps in original.items() if v <= 4})
    data, claude, codex = make_roots(tmp_path)
    ledger = Ledger(data, claude_root=claude, codex_root=codex, clock=clock_at(3600))
    assert ledger.health()["schemaVersion"] == 4
    ledger.conn.execute(
        "INSERT INTO facts(provider, fact_key, thread_id, model, price_tier, hour, kind, rule, "
        "classification_version, segment_turn, input_total, output_total, total, prompt_peak) "
        "VALUES ('Claude', 'k1', 'T1', 'claude-haiku-5-5', 'standard', ?, 'build', 'tag', 1, 'T1#1', 10, 5, 15, 10)",
        (HOUR_START,))
    ledger.conn.execute(
        "INSERT INTO facts(provider, fact_key, thread_id, model, price_tier, hour, kind, rule, "
        "classification_version, segment_turn, input_total, output_total, total, prompt_peak) "
        "VALUES ('Codex', 'k2', 'T2', 'gpt-6.1-terra', 'standard', ?, 'review', 'tag', 1, NULL, 20, 4, 24, NULL)",
        (HOUR_START,))
    columns = ("provider, fact_key, thread_id, model, price_tier, hour, kind, rule, slug, classification_version, "
               "segment_turn, input_total, output_total, total, cached_read, cache_write_5m, cache_write_1h, "
               "cache_write_unknown, reasoning_output, revisions, prompt_peak")
    before = ledger.conn.execute(f"SELECT {columns} FROM facts ORDER BY fact_key").fetchall()
    ledger.close()
    monkeypatch.setattr(store, "MIGRATIONS", original)
    upgraded = Ledger(data, claude_root=claude, codex_root=codex, clock=clock_at(3600))
    assert upgraded.health()["schemaVersion"] == 5
    assert upgraded.conn.execute(f"SELECT {columns} FROM facts ORDER BY fact_key").fetchall() == before
    assert upgraded.conn.execute("SELECT COUNT(*) FROM facts WHERE segment_id IS NOT NULL").fetchone()[0] == 0
    assert upgraded.conn.execute("SELECT COUNT(*) FROM segments").fetchone()[0] == 0
    assert upgraded.conn.execute("SELECT COUNT(*) FROM outcomes").fetchone()[0] == 0
    upgraded.close()


def test_purge_removes_one_providers_segments_and_outcomes_only(tmp_path):
    ledger, claude, codex = open_ledger(tmp_path)
    write_jsonl(claude_file(claude, "s1"), [cl_user(5, "kind: build", "u1"), cl_result(10, "m1", "status: done")])
    write_jsonl(codex_file(codex, "T5-a"), [cx_session("T5", 10), cx_prompt(20, "kind: review"),
                                            cx_result(30, "status: partial", "r5")])
    ledger.ingest(ALL)
    assert len(segment_rows(ledger, CODEX)) == 1 and len(outcome_rows(ledger, CODEX)) == 1
    claude_before = (segment_rows(ledger, CLAUDE), outcome_rows(ledger, CLAUDE))
    ledger.purge(CODEX)
    assert segment_rows(ledger) == claude_before[0]
    assert outcome_rows(ledger) == claude_before[1]
    assert segment_rows(ledger, CODEX) == [] and outcome_rows(ledger, CODEX) == []


# ----------------------------------------------------------------- invariant 1: no text in the database

def test_brief_and_result_text_never_reach_the_database_file(tmp_path):
    ledger, claude, codex = open_ledger(tmp_path)
    write_jsonl(claude_file(claude, "s1"), [cl_user(5, "kind: build\nSENTINEL_BRIEF_5f2a", "u1"),
                                            cl_result(10, "m1", "status: done\nSENTINEL_RESULT_9c1d")])
    write_jsonl(codex_file(codex, "T6-a"), [cx_session("T6", 10),
                                            cx_prompt(20, "kind: review\nSENTINEL_CBRIEF_77"),
                                            cx_result(30, "verdict: no_material_issues findings: 0/0/0\nSENTINEL_CRESULT_31", "r6")])
    ledger.ingest(ALL)
    assert len(outcome_rows(ledger)) == 2
    db_dir = Path(ledger.db_path).parent
    ledger.close()
    blob = b"".join(path.read_bytes() for path in db_dir.iterdir() if path.is_file())
    for sentinel in (b"SENTINEL_BRIEF_5f2a", b"SENTINEL_RESULT_9c1d", b"SENTINEL_CBRIEF_77", b"SENTINEL_CRESULT_31"):
        assert sentinel not in blob


# ----------------------------------------------------------------- phase 2: payload (outcomeRows and totals.outcomes)

NINE_AM = HOUR_START - 3600   # 09:00 range start; the range end is HOUR_START (10:00)


def payload(ledger, start=HOUR_START, end=HOUR_START + 3600):
    return ledger.summary(start, end, show=ALL)


def outcome_by_kind(data):
    return {(row["provider"], row["kind"]): row["outcomes"] for row in data["outcomeRows"]}


def test_f5_brief_and_result_on_either_side_of_the_boundary_both_count_in_the_earlier_range(tmp_path):
    """F5: brief 09:58, result 10:02, range boundary 10:00: both count in the 09:00 range, not in the 10:00 range."""
    ledger, claude, _ = open_ledger(tmp_path)
    write_jsonl(claude_file(claude, "s1"), [cl_user(-120, "kind: build", "u1"), cl_result(120, "m1", "status: done")])
    ledger.ingest(ALL)
    earlier = payload(ledger, NINE_AM, HOUR_START)
    block = outcome_by_kind(earlier)[("Claude", "build")]
    assert (block["segments"], block["recorded"]) == (1, 1)
    assert block["status"]["done"] == 1
    assert block["recorded"] <= block["segments"]
    later = payload(ledger, HOUR_START, HOUR_START + 3600)
    assert later["outcomeRows"] == []
    assert later["totals"]["outcomes"]["segments"] == 0


def test_f6_thread_override_moves_outcomes_with_their_facts(tmp_path):
    ledger, claude, _ = open_ledger(tmp_path)
    write_jsonl(claude_file(claude, "s1"), [cl_user(5, "kind: build", "u1"), cl_result(10, "m1", "status: done")])
    ledger.ingest(ALL)
    assert ("Claude", "build") in outcome_by_kind(payload(ledger))
    ledger.set_override("Claude", "s1", "review")
    data = payload(ledger)
    assert set(outcome_by_kind(data)) == {("Claude", "review")}
    assert outcome_by_kind(data)[("Claude", "review")]["recorded"] == 1
    assert {row["kind"] for row in data["rows"] if row["provider"] == "Claude"} == {"review"}


def test_latest_line_wins_in_the_payload(tmp_path):
    ledger, claude, _ = open_ledger(tmp_path)
    write_jsonl(claude_file(claude, "s1"), [cl_user(5, "kind: build", "u1"), cl_result(10, "m1", "status: blocked"),
                                            cl_result(20, "m2", "status: done")])
    ledger.ingest(ALL)
    block = outcome_by_kind(payload(ledger))[("Claude", "build")]
    assert (block["segments"], block["recorded"]) == (1, 1)
    assert block["status"] == {"done": 1, "partial": 0, "blocked": 0}


def test_verdict_counts_and_findings_sum_over_each_segments_latest_verdict(tmp_path):
    ledger, claude, _ = open_ledger(tmp_path)
    write_jsonl(claude_file(claude, "s1"), [
        cl_user(5, "kind: review", "u1"), cl_result(10, "m1", "verdict: changes_needed findings: 2/0/1"),
        cl_user(15, "kind: review", "u2"), cl_result(20, "m2", "verdict: changes_needed findings: 1/1/0"),
        cl_result(25, "m3", "verdict: no_material_issues findings: 0/0/0"),
    ])
    ledger.ingest(ALL)
    block = outcome_by_kind(payload(ledger))[("Claude", "review")]
    assert block["segments"] == 2 and block["recorded"] == 2
    assert block["verdict"] == {"no_material_issues": 1, "changes_needed": 1, "blocked": 0}
    assert block["findings"] == {"high": 2, "medium": 0, "low": 1}


def test_near_miss_counts_only_into_nearmiss(tmp_path):
    ledger, claude, _ = open_ledger(tmp_path)
    write_jsonl(claude_file(claude, "s1"), [
        cl_user(5, "kind: build", "u1"), cl_result(10, "m1", "Status: Done"), cl_result(12, "m2", "status: done"),
        cl_user(15, "kind: check", "u2"), cl_result(20, "m3", "status: cancelled"),
    ])
    ledger.ingest(ALL)
    data = payload(ledger)
    build = outcome_by_kind(data)[("Claude", "build")]
    assert (build["segments"], build["recorded"], build["nearMiss"], build["status"]["done"]) == (1, 1, 1, 1)
    check = outcome_by_kind(data)[("Claude", "check")]
    assert (check["segments"], check["recorded"], check["nearMiss"]) == (1, 0, 1)
    assert data["totals"]["outcomes"]["nearMiss"] == 2


def test_segment_without_facts_still_gets_a_row_and_is_not_a_fact_row(tmp_path):
    ledger, claude, _ = open_ledger(tmp_path)
    write_jsonl(claude_file(claude, "s1"), [cl_user(5, "kind: check", "u1")])
    ledger.ingest(ALL)
    data = payload(ledger)
    assert [row["kind"] for row in data["rows"]] == []
    block = outcome_by_kind(data)[("Claude", "check")]
    assert (block["segments"], block["recorded"]) == (1, 0)


def test_show_policy_hides_a_disabled_providers_outcomes_and_totals(tmp_path):
    ledger, claude, codex = open_ledger(tmp_path)
    write_jsonl(claude_file(claude, "s1"), [cl_user(5, "kind: build", "u1"), cl_result(10, "m1", "status: done")])
    write_jsonl(codex_file(codex, "T7-a"), [cx_session("T7", 10), cx_prompt(20, "kind: review"),
                                            cx_result(30, "status: partial", "r7")])
    ledger.ingest(ALL)
    data = ledger.summary(HOUR_START, HOUR_START + 3600, show={"Claude": False, "Codex": True})
    assert set(outcome_by_kind(data)) == {("Codex", "review")}
    assert data["totals"]["outcomes"]["segments"] == 1
    assert data["totals"]["outcomes"]["status"]["partial"] == 1
    assert data["totals"]["outcomes"]["status"]["done"] == 0


def test_totals_include_outcomes_of_every_shown_row(tmp_path):
    ledger, claude, codex = open_ledger(tmp_path)
    write_jsonl(claude_file(claude, "s1"), [cl_user(5, "kind: build", "u1"), cl_result(10, "m1", "status: done"),
                                            cl_user(15, "kind: check", "u2")])
    write_jsonl(codex_file(codex, "T8-a"), [cx_session("T8", 10), cx_prompt(20, "kind: review"),
                                            cx_result(30, "verdict: blocked findings: 0/0/3", "r8")])
    ledger.ingest(ALL)
    data = payload(ledger)
    total = data["totals"]["outcomes"]
    assert total["segments"] == sum(block["segments"] for block in outcome_by_kind(data).values()) == 3
    assert total["recorded"] == 2
    assert total["status"]["done"] == 1 and total["verdict"]["blocked"] == 1
    assert total["findings"] == {"high": 0, "medium": 0, "low": 3}
    assert total["recorded"] <= total["segments"]


def test_payload_contains_no_brief_or_result_text(tmp_path):
    ledger, claude, _ = open_ledger(tmp_path)
    write_jsonl(claude_file(claude, "s1"), [cl_user(5, "kind: build\nSENTINEL_BRIEF_a1", "u1"),
                                            cl_result(10, "m1", "status: done\nSENTINEL_RESULT_b2")])
    ledger.ingest(ALL)
    text = json.dumps(payload(ledger))
    assert "SENTINEL" not in text
    assert "outcomeRows" in text


def test_outcome_without_a_segment_row_is_excluded(tmp_path):
    ledger, _, _ = open_ledger(tmp_path)
    with store.transaction(ledger.conn):
        store.upsert_outcome(ledger.conn, _outcome("orphan", segment_id="missing"),
                             source_key="src", generation=1, provisional=False)
    data = payload(ledger)
    assert data["outcomeRows"] == []
    assert data["totals"]["outcomes"]["recorded"] == 0


def test_provisional_segments_count_like_provisional_facts(tmp_path):
    """Provisional rows are included, as the summary includes staged provisional facts."""
    ledger, _, _ = open_ledger(tmp_path)
    with store.transaction(ledger.conn):
        segment = {**_segment(), "tag_epoch": HOUR_START + 5}
        store.upsert_segment(ledger.conn, segment, source_key="src", generation=1, provisional=True)
        store.upsert_outcome(ledger.conn, _outcome("mA", at=HOUR_START + 10), source_key="src", generation=1,
                             provisional=True)
    block = outcome_by_kind(payload(ledger))[("Claude", "build")]
    assert (block["segments"], block["recorded"], block["status"]["done"]) == (1, 1, 1)
