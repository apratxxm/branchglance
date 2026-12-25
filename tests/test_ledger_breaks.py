"""Break reloads, Claude thinking tokens and the one-time fill that completes older requests."""

from __future__ import annotations

import io
import json
import os
import sqlite3
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from test_ledger_support import (HOUR_START, append_jsonl, claude_file, claude_response, clock_at,  # noqa: F401
                                 ledger_guard, make_roots, stamp, write_jsonl)

from token_tracker import ledger_ingest, ledger_model, ledger_store as store
from token_tracker.ledger import Ledger, _iso, read_breakdown

ALL = {"Claude": True, "Codex": True}
REPO = Path(__file__).resolve().parents[1]
# Seconds after T0 that are past the one-hour break.
LATER = 3600 + 100


def response(seconds, msg, *, inp=10, read=0, write=0, output=5, thinking=None, model="claude-haiku-5-5"):
    item = claude_response(seconds, msg, output=output, input_tokens=inp, cache_read=read,
                           creation=write, model=model)
    if thinking is not None:
        item["message"]["usage"]["output_tokens_details"] = {"thinking_tokens": thinking}
    return item


def session(msg_prefix="m", **later):
    """A 10,000-token prompt, then one over an hour later that had to send 8,000 of it again."""
    return [response(10, f"{msg_prefix}1", inp=10_000, thinking=2),
            response(20 + LATER, f"{msg_prefix}2", inp=10, read=2000, write=9000, thinking=3)]


RELOAD = 8000


def open_ledger(tmp_path, at=4 * 3600):
    data, claude, codex = make_roots(tmp_path)
    now = [float(HOUR_START + at)]
    ledger = Ledger(data, claude_root=claude, codex_root=codex, clock=lambda: now[0])
    ledger.now = now
    return ledger, claude


def key(msg):
    return ledger_model.fact_key("Claude", msg)


def facts(ledger):
    """message key -> (break_reload, reasoning_output)."""
    return {row[0]: (row[1], row[2]) for row in
            ledger.conn.execute("SELECT fact_key, break_reload, reasoning_output FROM facts")}


def meta(ledger, prefix):
    return {name: json.loads(value) for name, value in
            ledger.conn.execute("SELECT key, value FROM meta WHERE key LIKE ?", (prefix + ":%",))}


def marker(ledger, path):
    text = store.meta_value(ledger.conn, f"fill:{ledger_ingest.path_key(path)}:Claude")
    return None if text is None else json.loads(text)


def cursor(ledger, path):
    return store.load_source(ledger.conn, "Claude", ledger_ingest.path_key(path))


def revision(ledger):
    return int(store.meta_value(ledger.conn, "revision") or 0)


def drain(ledger, passes=5):
    """Ingest until an appended tail has been verified and read."""
    for _ in range(passes):
        ledger.ingest(ALL)
        ledger.now[0] += ledger_ingest.IDLE_VERIFY_SECONDS


def forget_tracking(ledger):
    """Leave the ledger as 0.6.0 wrote it: no thinking or break values, no markers, no break state."""
    conn = ledger.conn
    conn.execute("UPDATE facts SET break_reload=NULL, reasoning_output=NULL")
    conn.execute("UPDATE hourly SET reasoning_output=0, miss_reasoning=requests")
    conn.execute("DELETE FROM meta WHERE key LIKE 'fill:%' OR key LIKE 'fillStep:%'")
    for provider, name, text in conn.execute("SELECT provider, path_key, state FROM sources").fetchall():
        state = json.loads(text)
        state.pop("break", None)
        conn.execute("UPDATE sources SET state=? WHERE provider=? AND path_key=?",
                     (json.dumps(state), provider, name))


def old_build_reads(ledger):
    """One pass as 0.6.0 does it: cursor and facts move; break state, markers and new values do not."""
    conn = ledger.conn
    markers = conn.execute("SELECT key, value FROM meta WHERE key LIKE 'fill%'").fetchall()
    states = {name: json.loads(text).get("break") for name, text in
              conn.execute("SELECT path_key, state FROM sources")}
    known = set(facts(ledger))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ledger._ingestor, "_fill", lambda *args, **kwargs: 0)
        drain(ledger)
    conn.execute("DELETE FROM meta WHERE key LIKE 'fill%'")
    conn.executemany("INSERT INTO meta(key, value) VALUES(?,?)", markers)
    for name, old in states.items():
        state = json.loads(conn.execute("SELECT state FROM sources WHERE path_key=?", (name,)).fetchone()[0])
        state.pop("break", None)
        if old is not None:
            state["break"] = old
        conn.execute("UPDATE sources SET state=? WHERE path_key=?", (json.dumps(state), name))
    for added in set(facts(ledger)) - known:
        conn.execute("UPDATE facts SET break_reload=NULL, reasoning_output=NULL WHERE fact_key=?", (added,))


def assert_rollups_match(ledger):
    """The hourly rollups equal the ones rebuilt from facts, column by column."""
    columns = ", ".join(("hour", "provider", "model", "price_tier", "kind", "rule", "requests", *store.VALUE_COLUMNS))
    query = f"SELECT {columns} FROM hourly ORDER BY 1,2,3,4,5,6"
    stored = ledger.conn.execute(query).fetchall()
    ledger.rebuild_rollups()
    assert [tuple(row) for row in ledger.conn.execute(query)] == [tuple(row) for row in stored]


# ------------------------------------------------------------------ the normal pass

def test_normal_pass_records_breaks_and_thinking(tmp_path):
    ledger, claude = open_ledger(tmp_path)
    path = claude_file(claude, "s")
    write_jsonl(path, [*session(), response(30 + LATER, "m3", inp=10, read=11_000)])
    result = ledger.ingest(ALL)
    assert facts(ledger) == {key("m1"): (None, 2), key("m2"): (RELOAD, 3), key("m3"): (0, None)}
    assert marker(ledger, path) == {"generation": 1, "covered": path.stat().st_size}
    assert cursor(ledger, path)["state"]["break"]["offset"] == path.stat().st_size
    assert "filledBytes" not in result  # a source read from its start needs no fill


@pytest.mark.parametrize("gap,expected", [(3600, 0), (3601, RELOAD)])
def test_only_more_than_an_hour_is_a_break(tmp_path, gap, expected):
    ledger, claude = open_ledger(tmp_path)
    first, second = session()
    second["timestamp"] = stamp(10 + gap)
    write_jsonl(claude_file(claude, "s"), [first, second])
    ledger.ingest(ALL)
    assert facts(ledger)[key("m2")][0] == expected


def test_compact_boundary_resets_the_previous_prompt(tmp_path):
    ledger, claude = open_ledger(tmp_path)
    first, second = session()
    boundary = {"type": "system", "subtype": "compact_boundary", "timestamp": stamp(15)}
    write_jsonl(claude_file(claude, "s"), [first, boundary, second])
    ledger.ingest(ALL)
    assert facts(ledger)[key("m2")][0] == 0


def test_unknown_previous_prompt_or_cached_read_stores_null(tmp_path):
    ledger, claude = open_ledger(tmp_path)
    no_size = response(10, "a1", inp=10_000)
    del no_size["message"]["usage"]["cache_read_input_tokens"]
    no_cache = response(20 + 2 * LATER, "a3")
    del no_cache["message"]["usage"]["cache_read_input_tokens"]
    write_jsonl(claude_file(claude, "s"), [no_size, response(20 + LATER, "a2", inp=10_000), no_cache])
    ledger.ingest(ALL)
    assert [facts(ledger)[key(name)][0] for name in ("a1", "a2", "a3")] == [None, None, None]


def test_mid_message_pass_boundary_keeps_the_first_value(tmp_path):
    """One response split over two passes: its later streamed copy must not turn into "no break"."""
    ledger, claude = open_ledger(tmp_path)
    path = claude_file(claude, "s")
    first, second = session()
    write_jsonl(path, [first, second])
    ledger.ingest(ALL)
    final = json.loads(json.dumps(second))
    final["timestamp"] = stamp(25 + LATER)
    final["message"]["usage"].update(output_tokens=50, output_tokens_details={"thinking_tokens": 40})
    append_jsonl(path, [final, response(30 + LATER, "m3", inp=10, read=11_000)])
    drain(ledger)
    assert facts(ledger)[key("m2")] == (RELOAD, 40)
    assert facts(ledger)[key("m3")][0] == 0
    assert_rollups_match(ledger)


@pytest.mark.parametrize("thinking,expected", [
    (3, 3), (0, 0), (5, 5), (6, None), (-1, None), (True, None), ("3", None), (2.5, None), (None, None)])
def test_malformed_thinking_tokens_are_unknown(tmp_path, thinking, expected):
    usage = {"input_tokens": 10, "output_tokens": 5, "output_tokens_details": {"thinking_tokens": thinking}}
    assert ledger_model.claude_usage(usage)["reasoning_output"] == expected
    for details in (None, "x", [], 7):
        assert ledger_model.claude_usage({**usage, "output_tokens_details": details})["reasoning_output"] is None


def test_the_fallback_key_is_the_one_060_wrote(tmp_path):
    """N1: without ids, the key hashes the timestamp and fields exactly as 668bc75 did."""
    item = response(10, "unused", inp=100, output=7, thinking=4)
    del item["message"]["id"]
    # 668bc75: f"{item.get('timestamp')}|{sorted(fields.items())}", when reasoning_output was always None.
    old = ("2026-11-02T10:00:10.000Z|[('cache_write_1h', None), ('cache_write_5m', None), "
           "('cache_write_unknown', 0), ('cached_read', 0), ('input_total', 100), ('output_total', 7), "
           "('reasoning_output', None), ('total', 107)]")
    ledger, claude = open_ledger(tmp_path)
    write_jsonl(claude_file(claude, "s"), [item])
    ledger.ingest(ALL)
    assert list(facts(ledger)) == [ledger_model.fact_key("Claude", old)]
    assert facts(ledger)[ledger_model.fact_key("Claude", old)] == (None, 4)


@pytest.mark.parametrize("back,value,becomes_previous", [(60, None, False), (3600, None, False),
                                                         (3601, None, True)])
def test_clock_going_backwards(back, value, becomes_previous):
    """N3."""
    previous = {"key": "a", "epoch": 10_000.0, "prompt": 5000, "value": 0}
    result, after = ledger_ingest._break_step(previous, "b", 10_000.0 - back, 6000, 0)
    assert result is value
    assert (after["key"] == "b") is becomes_previous
    if becomes_previous:
        following, _ = ledger_ingest._break_step(after, "c", after["epoch"] + 4000, 7000, 1000)
        assert following == 5000


def test_a_later_copy_can_be_the_first_to_say_the_prompt():
    _, first = ledger_ingest._break_step(None, "a", 1000.0, None, 0)
    value, copied = ledger_ingest._break_step(first, "a", 1001.0, 10_000, 0)
    assert value is None, "the response keeps its own first value"
    assert ledger_ingest._break_step(copied, "b", 6000.0, 11_000, 0)[0] == 10_000
    # A known size, such as the 0 after a compaction, is never replaced.
    _, kept = ledger_ingest._break_step({**copied, "prompt": 0}, "a", 1002.0, 10_000, 0)
    assert kept["prompt"] == 0


def test_copied_history_in_a_resumed_chat_keeps_the_first_value(tmp_path):
    ledger, claude = open_ledger(tmp_path)
    write_jsonl(claude_file(claude, "original"), session())
    ledger.ingest(ALL)
    before = facts(ledger)
    # The resumed file repeats both messages, starting at the second so the copy alone would say "unknown".
    write_jsonl(claude_file(claude, "resumed"),
                [session()[1], response(30 + LATER, "m3", inp=10, read=11_000)])
    ledger.ingest(ALL)
    after = facts(ledger)
    assert {name: after[name] for name in before} == before
    assert after[key("m3")] == (0, None)
    assert_rollups_match(ledger)


def test_staged_tail_keeps_its_break_through_promotion_and_rollback(tmp_path):
    ledger, claude = open_ledger(tmp_path)
    path = claude_file(claude, "tail")
    first, second = session()
    filler = {"type": "user", "message": {"content": "x" * 500}}
    write_jsonl(path, [first, filler])
    ledger.ingest(ALL)
    append_jsonl(path, [second])
    ledger.ingest(ALL, budget_bytes=1024)  # the prefix is unverified: nothing is confirmed yet
    assert key("m2") not in facts(ledger)
    staged = [json.loads(row[0]) for row in ledger.conn.execute("SELECT observation FROM provisional_facts")]
    ledger.now[0] += ledger_ingest.IDLE_VERIFY_SECONDS
    for _ in range(10):
        ledger.ingest(ALL, budget_bytes=1024)
    assert facts(ledger)[key("m2")] == (RELOAD, 3)
    assert all(item["break_reload"] == RELOAD for item in staged if item["fact_key"] == key("m2"))
    assert_rollups_match(ledger)


@pytest.mark.parametrize("rewrite", ["replaced", "truncated"])
def test_rewritten_or_truncated_log_starts_over(tmp_path, rewrite):
    ledger, claude = open_ledger(tmp_path)
    path = claude_file(claude, "s")
    write_jsonl(path, [*session(), response(30 + LATER, "m3", inp=10, read=11_000)])
    ledger.ingest(ALL)
    later = response(40 + 3 * LATER, "n2", inp=10, read=0, write=500)
    if rewrite == "truncated":
        write_jsonl(path, [response(35 + LATER, "n1", inp=900)])
        append_jsonl(path, [later])
    else:
        replacement = path.with_suffix(".new")
        write_jsonl(replacement, [response(35 + LATER, "n1", inp=900), later])
        os.replace(replacement, path)
    drain(ledger, 10)
    state = cursor(ledger, path)
    assert state["generation"] == 2
    # The first response of the new content has no previous one; nothing carries over from the old.
    assert facts(ledger)[key("n1")][0] is None
    assert facts(ledger)[key("n2")][0] == 510
    assert marker(ledger, path)["generation"] == 2 and marker(ledger, path)["covered"] == path.stat().st_size


# ------------------------------------------------------------------ the fill

def small_steps(monkeypatch):
    """Fill one record at a time. Call after the ledger is built."""
    monkeypatch.setattr(ledger_ingest, "_FILL_STEP", 64)
    monkeypatch.setattr(ledger_ingest, "_READ_CHUNK", 64)


def old_ledger(tmp_path, names=("s",), extra=None):
    """A ledger as 0.6.0 left it, with its logs on disk."""
    ledger, claude = open_ledger(tmp_path)
    paths = []
    for name in names:
        paths.append(claude_file(claude, name))
        write_jsonl(paths[-1], [*session(name), *(extra or [])])
    ledger.ingest(ALL)
    forget_tracking(ledger)
    return ledger, claude, paths


def everything_but_new_values(ledger):
    conn = ledger.conn
    columns = [row[1] for row in conn.execute("PRAGMA table_info(facts)")
               if row[1] not in ("break_reload", "reasoning_output", "revisions")]
    tables = {"facts": f"SELECT {', '.join(columns)} FROM facts ORDER BY provider, fact_key"}
    for name in ("sources", "segments", "outcomes", "gaps", "ledger_message_evidence", "ledger_omissions",
                 "ledger_unknown_kinds", "threads", "counters", "source_facts", "provisional_facts"):
        tables[name] = f"SELECT * FROM {name} ORDER BY 1,2,3"
    return {name: [tuple(row) for row in conn.execute(query)] for name, query in tables.items()}


def test_fill_completes_old_facts_and_changes_nothing_else(tmp_path):
    ledger, claude = open_ledger(tmp_path)
    path = claude_file(claude, "s")
    write_jsonl(path, [{"type": "user", "timestamp": stamp(5),
                        "message": {"role": "user", "content": "kind: build\nGo"}},
                       *session("s"),
                       {"type": "assistant", "timestamp": stamp(30 + LATER), "message": {
                           "id": "out", "model": "claude-haiku-5-5", "content": [
                               {"type": "text", "text": "status: done"}],
                           "usage": {"input_tokens": 5, "output_tokens": 2}}},
                       {"type": "assistant", "timestamp": "nonsense", "message": {"id": "bad"}}])
    ledger.ingest(ALL)
    forget_tracking(ledger)
    before = everything_but_new_values(ledger)
    assert before["segments"] and before["outcomes"]
    start = revision(ledger)
    result = ledger.ingest(ALL)
    assert result["filledBytes"] == path.stat().st_size
    assert facts(ledger)[key("s2")] == (RELOAD, 3) and facts(ledger)[key("s1")] == (None, 2)
    assert everything_but_new_values(ledger) == before
    assert revision(ledger) == start + 1
    assert marker(ledger, path)["covered"] == path.stat().st_size
    assert not meta(ledger, "fillStep")
    assert_rollups_match(ledger)


def test_fill_never_inserts_a_missing_fact(tmp_path):
    ledger, _claude, _paths = old_ledger(tmp_path)
    ledger.conn.execute("DELETE FROM facts WHERE fact_key=?", (key("s1"),))
    ledger.rebuild_rollups()
    ledger.ingest(ALL)
    assert facts(ledger) == {key("s2"): (RELOAD, 3)}
    assert_rollups_match(ledger)


def test_fill_takes_thinking_only_from_the_complete_copy_and_keeps_known_values(tmp_path):
    partial = response(40 + LATER, "s3", inp=10, read=11_000, output=1, thinking=1)
    complete = response(41 + LATER, "s3", inp=10, read=11_000, output=40, thinking=30)
    ledger, _claude, _paths = old_ledger(tmp_path, extra=[partial, complete])
    ledger.conn.execute("UPDATE facts SET break_reload=7, reasoning_output=1 WHERE fact_key=?", (key("s2"),))
    ledger.rebuild_rollups()
    ledger.ingest(ALL)
    assert facts(ledger)[key("s3")] == (0, 30)
    assert facts(ledger)[key("s2")] == (7, 1)
    assert_rollups_match(ledger)


def test_after_a_complete_fill_a_pass_reads_nothing_more(tmp_path, monkeypatch):
    ledger, _claude, _paths = old_ledger(tmp_path, names=("a", "b"))
    assert ledger.ingest(ALL)["filledBytes"] > 0
    start = revision(ledger)
    opened = []
    real = Path.open

    def spy(self, *args, **kwargs):
        opened.append(self)
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", spy)
    result = ledger.ingest(ALL)
    assert "filledBytes" not in result and revision(ledger) == start
    assert not [path for path in opened if path.suffix == ".jsonl"]


def test_new_source_in_one_pass_is_not_refilled(tmp_path):
    ledger, claude = open_ledger(tmp_path)
    for name in ("a", "b"):
        write_jsonl(claude_file(claude, name), session(name))
    assert "filledBytes" not in ledger.ingest(ALL)


def test_n2a_normal_appends_keep_the_source_covered(tmp_path):
    ledger, claude = open_ledger(tmp_path)
    path = claude_file(claude, "s")
    write_jsonl(path, session())
    ledger.ingest(ALL)
    for turn in range(3):
        append_jsonl(path, [response(200 + LATER + turn, f"more{turn}", inp=10, read=11_000)])
        results = [ledger.ingest(ALL)]
        ledger.now[0] += ledger_ingest.IDLE_VERIFY_SECONDS
        results += [ledger.ingest(ALL) for _ in range(4)]
        assert not any("filledBytes" in result for result in results)
        assert marker(ledger, path)["covered"] == cursor(ledger, path)["byte_offset"] == path.stat().st_size


def test_n2b_rollback_leaves_a_hole_the_fill_closes(tmp_path):
    ledger, claude = open_ledger(tmp_path)
    path = claude_file(claude, "s")
    write_jsonl(path, session())
    ledger.ingest(ALL)
    covered = path.stat().st_size
    append_jsonl(path, [response(30 + 3 * LATER, "old", inp=10, read=1000, write=10_000, thinking=1)])
    old_build_reads(ledger)
    assert marker(ledger, path)["covered"] == covered and facts(ledger)[key("old")] == (None, None)
    append_jsonl(path, [response(40 + 3 * LATER, "new", inp=10, read=11_000)])
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ledger._ingestor, "_fill", lambda *args, **kwargs: 0)
        drain(ledger)
    # What came just before "new" was never seen by this build, so it is unknown, and the hole stays marked.
    assert facts(ledger)[key("new")][0] is None
    assert marker(ledger, path)["covered"] == covered
    ledger.ingest(ALL)
    assert facts(ledger)[key("old")] == (10_010, 1)
    assert facts(ledger)[key("new")][0] == 0
    assert marker(ledger, path)["covered"] == path.stat().st_size


def test_n2c_rollback_with_a_rewritten_log_is_refilled(tmp_path):
    ledger, claude = open_ledger(tmp_path)
    path = claude_file(claude, "s")
    write_jsonl(path, session())
    ledger.ingest(ALL)
    write_jsonl(path, session("other"))
    for _ in range(3):
        old_build_reads(ledger)
    assert cursor(ledger, path)["generation"] == 2 and marker(ledger, path)["generation"] == 1
    assert facts(ledger)[key("other2")] == (None, None)
    ledger.ingest(ALL)
    assert facts(ledger)[key("other2")] == (RELOAD, 3)
    assert marker(ledger, path)["generation"] == 2


def test_a_normal_read_after_a_fill_continues_from_it(tmp_path):
    ledger, _claude, (path,) = old_ledger(tmp_path)
    ledger.ingest(ALL)
    append_jsonl(path, [response(30 + 3 * LATER, "next", inp=10, read=1000, write=10_000)])
    drain(ledger)
    # 11,010 sent now, 1,000 of it cached; the response before the gap had the same 11,010.
    assert facts(ledger)[key("next")][0] == 10_010
    assert marker(ledger, path)["covered"] == path.stat().st_size


def test_budgeted_fill_crossing_steps_matches_one_pass(tmp_path, monkeypatch):
    """A step boundary between two copies of one response, and between two responses."""
    ledger, _claude, (path,) = old_ledger(tmp_path, extra=[response(21 + LATER, "s2", inp=10, read=2000, write=9000)])
    small_steps(monkeypatch)
    size = path.stat().st_size
    total = 0
    for _ in range(20):
        total += ledger.ingest(ALL, budget_bytes=100).get("filledBytes", 0)
    assert total == size
    assert facts(ledger)[key("s2")] == (RELOAD, 3)
    assert marker(ledger, path)["covered"] == size


@pytest.mark.parametrize("limit", ["oversize", "old", "stamp", "unverified"])
def test_fill_leaves_these_sources_alone(tmp_path, limit):
    ledger, _claude, (path,) = old_ledger(tmp_path)
    state = cursor(ledger, path)["state"]
    if limit == "oversize":
        state["skip_oversize"] = True
    elif limit == "unverified":
        state["ordered_tail_pending"] = True
    elif limit == "old":
        os.utime(path, (HOUR_START - 40 * 86400,) * 2)
        state["file_stamp"] = ledger_ingest._file_stamp(path.stat())
    else:
        state["file_stamp"] = [0] * len(state["file_stamp"])
    before = facts(ledger)
    # Only the fill runs: the source's cursor is read as it is stored here.
    stored = {("Claude", ledger_ingest.path_key(path)): {**cursor(ledger, path), "state": state}}
    assert ledger._ingestor._fill([("Claude", path)], stored, None, None, None) == 0
    assert facts(ledger) == before and marker(ledger, path) is None


def test_fill_skips_the_rest_of_an_oversize_record(tmp_path, monkeypatch):
    ledger, _claude, (path,) = old_ledger(tmp_path)
    first, second = session()
    huge = {"type": "user", "message": {"content": "x" * 5000}}
    write_jsonl(path, [first, huge, second])
    stored = {**cursor(ledger, path), "byte_offset": path.stat().st_size}
    stored["state"]["file_stamp"] = ledger_ingest._file_stamp(path.stat())
    monkeypatch.setattr(ledger_ingest, "MAX_RECORD_BYTES", 1000)
    monkeypatch.setattr(ledger_ingest, "_READ_CHUNK", 256)
    monkeypatch.setattr(ledger_ingest, "_FILL_STEP", 512)
    ledger.conn.execute("UPDATE facts SET fact_key=? WHERE fact_key=?", (key("m2"), key("s2")))
    used = ledger._ingestor._fill([("Claude", path)], {("Claude", ledger_ingest.path_key(path)): stored},
                                  None, None, None)
    assert used == path.stat().st_size
    assert facts(ledger)[key("m2")] == (RELOAD, 3)


def test_turning_collection_off_mid_fill(tmp_path, monkeypatch):
    ledger, _claude, (path,) = old_ledger(tmp_path)
    small_steps(monkeypatch)
    ledger.ingest(ALL, budget_bytes=100)
    assert meta(ledger, "fillStep") and marker(ledger, path) is None
    before = (facts(ledger), meta(ledger, "fill"), meta(ledger, "fillStep"), revision(ledger))
    result = ledger.ingest({"Claude": False, "Codex": True})
    assert "filledBytes" not in result
    assert (facts(ledger), meta(ledger, "fill"), meta(ledger, "fillStep"), revision(ledger)) == before


def test_should_stop_ends_the_fill_between_steps(tmp_path, monkeypatch):
    ledger, _claude, (path,) = old_ledger(tmp_path)
    small_steps(monkeypatch)
    steps = []
    real = ledger._ingestor._fill_step
    monkeypatch.setattr(ledger._ingestor, "_fill_step", lambda *args: (steps.append(1), real(*args)))
    ledger.ingest(ALL, should_stop=lambda: bool(steps))
    assert len(steps) == 1 and marker(ledger, path) is None and meta(ledger, "fillStep")


def test_a_crash_in_a_fill_step_commits_nothing_from_it(tmp_path):
    """N4: facts, progress and the revision bump commit together."""
    ledger, _claude, (path,) = old_ledger(tmp_path)
    before = (facts(ledger), meta(ledger, "fill"), meta(ledger, "fillStep"), revision(ledger))

    def crash(name):
        if name == "fill_step":
            raise RuntimeError("simulated crash")

    with pytest.raises(RuntimeError):
        ledger.ingest(ALL, fault=crash)
    assert (facts(ledger), meta(ledger, "fill"), meta(ledger, "fillStep"), revision(ledger)) == before
    ledger.ingest(ALL)
    assert facts(ledger)[key("s2")] == (RELOAD, 3) and revision(ledger) == before[3] + 1
    assert_rollups_match(ledger)


def test_a_fill_step_that_changes_nothing_leaves_the_revision(tmp_path):
    ledger, claude = open_ledger(tmp_path)
    path = claude_file(claude, "s")
    write_jsonl(path, session())
    ledger.ingest(ALL)
    ledger.conn.execute("DELETE FROM meta WHERE key LIKE 'fill:%'")
    start = revision(ledger)
    assert ledger.ingest(ALL)["filledBytes"] > 0
    assert revision(ledger) == start


def test_purge_removes_the_fill_keys(tmp_path, monkeypatch):
    ledger, _claude, paths = old_ledger(tmp_path, names=("a", "b"))
    small_steps(monkeypatch)
    size = paths[0].stat().st_size
    ledger.ingest(ALL, budget_bytes=size + 100)  # one source done, the other part way
    assert meta(ledger, "fill") and meta(ledger, "fillStep")
    ledger.purge("Codex")
    assert meta(ledger, "fill") and meta(ledger, "fillStep")
    ledger.purge("Claude")
    assert not meta(ledger, "fill") and not meta(ledger, "fillStep")


# ------------------------------------------------------------------ other builds

def test_a_ledger_without_the_column_can_be_read(tmp_path):
    ledger, _claude, _paths = old_ledger(tmp_path)
    ledger.conn.execute("ALTER TABLE facts DROP COLUMN break_reload")
    start = HOUR_START - 3600
    _revision, _coverage, table = read_breakdown(ledger.db_path.parent, "30d", start, start,
                                                 HOUR_START + 5 * 3600, show=ALL)
    assert (table["breaks"], table["tracked"], table["requests"]) == ({}, 0, 2)
    conn = sqlite3.connect(ledger.db_path)
    try:
        assert not store.has_break_reload(conn)
    finally:
        conn.close()


def _old_source(tmp_path):
    """668bc75's package, or a skip where the history is not there (a shallow checkout)."""
    try:
        archive = subprocess.run(["git", "-C", str(REPO), "archive", "668bc75", "token_tracker"],
                                 capture_output=True, check=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        pytest.skip("commit 668bc75 is not in this checkout")
    target = tmp_path / "v060"
    with tarfile.open(fileobj=io.BytesIO(archive)) as bundle:
        bundle.extractall(target, filter="data")
    return target


OLD_PASS = """
import sys
from pathlib import Path
from token_tracker.ledger import Ledger
import token_tracker
assert Path(token_tracker.__file__).is_relative_to(Path(sys.argv[4]))
now = [float(sys.argv[5])]
ledger = Ledger(Path(sys.argv[1]), claude_root=Path(sys.argv[2]), codex_root=Path(sys.argv[3]),
                clock=lambda: now[0])
for _ in range(5):
    ledger.ingest({"Claude": True, "Codex": True})
    now[0] += 3600
ledger.set_override("Claude", "s", "build")
ledger.summary(0, 4_000_000_000, show={"Claude": True, "Codex": True})
"""


def test_060_reads_and_writes_the_new_ledger(tmp_path):
    source = _old_source(tmp_path)
    ledger, claude = open_ledger(tmp_path)
    path = claude_file(claude, "s")
    write_jsonl(path, session())
    ledger.ingest(ALL)
    version = store.meta_value(ledger.conn, "schemaVersion")
    ledger.conn.close()
    append_jsonl(path, [response(30 + 3 * LATER, "old", inp=10, read=1000, write=10_000, thinking=1)])
    data, _claude_root, codex = make_roots(tmp_path)
    subprocess.run([sys.executable, "-c", OLD_PASS, str(data), str(claude), str(codex), str(source),
                    str(HOUR_START + 5 * 3600)],
                   cwd=source, env={**os.environ, "PYTHONPATH": str(source)}, check=True, timeout=60)
    ledger, _ = open_ledger(tmp_path, at=12 * 3600)
    assert store.meta_value(ledger.conn, "schemaVersion") == version
    assert facts(ledger)[key("old")] == (None, None) and facts(ledger)[key("m2")] == (RELOAD, 3)
    drain(ledger)
    assert facts(ledger)[key("old")] == (10_010, 1)
    assert marker(ledger, path)["covered"] == path.stat().st_size
    assert_rollups_match(ledger)


# ---------------------------------------------------------------------- reads at real size

def test_break_facts_reads_only_the_hours_asked_for(tmp_path):
    ledger, claude = open_ledger(tmp_path)
    write_jsonl(claude_file(claude, "s"), session())
    ledger.ingest(ALL)
    conn, seen = ledger.conn, []
    start = HOUR_START
    conn.set_trace_callback(seen.append)
    found = store.break_facts(conn, start, start + 24 * 3600)
    conn.set_trace_callback(None)
    query = next(text for text in seen if "break_reload > 0" in text)
    plan = " ".join(row[3] for row in conn.execute("EXPLAIN QUERY PLAN " + query))
    assert "facts_hour" in plan, plan
    assert [fact["break_reload"] for fact in found] == [RELOAD]
    assert store.break_facts(conn, start + 24 * 3600, start + 48 * 3600) == []
    # The same facts in the same order as an unhinted read: cost sums add floats in this order.
    conn.execute("UPDATE facts SET break_reload=7")
    keys = [row[0] for row in conn.execute("SELECT thread_id || hour FROM facts WHERE provider='Claude' ORDER BY fact_key")]
    assert [fact["thread_id"] + str(fact["hour"]) for fact in store.break_facts(conn, 0, 2 ** 40)] == keys


def test_coverage_reads_open_verifications_once(tmp_path):
    ledger, _claude = open_ledger(tmp_path)
    conn = ledger.conn
    states = {"a": {"verification_debt": {"first_deferred_epoch": 50}}, "b": {"verification_debt": {"first_deferred_epoch": 20}},
              "zero": {"verification_debt": {"next_attempt_epoch": 1}}, "closed": {"verification_debt": None}, "plain": {}}
    for index, (name, state) in enumerate(states.items()):
        store.save_source(conn, "Codex" if name == "b" else "Claude", name, generation=0, byte_offset=index * 10,
                          head_key=None, state=state)
    conn.execute("INSERT INTO sources VALUES('Claude', 'broken', 0, 999, NULL, '{\"verification_debt\"')")
    debts = store.open_debts(conn, ["Claude", "Codex"])
    assert sorted((provider, offset) for provider, offset, _debt in debts) == [("Claude", 0), ("Claude", 20), ("Codex", 10)]
    assert store.debt_bytes(debts) == store.verification_debt_bytes(conn, ["Claude", "Codex"]) == 31
    assert store.verification_debt_bytes(conn, ["Claude"]) == 21
    assert store.oldest_debt_epoch(debts, ["Claude", "Codex"]) == 20
    assert store.oldest_debt_epoch(debts, ["Claude"]) == 50  # Codex isn't collected
    assert store.oldest_debt_epoch(debts, []) is None and store.open_debts(conn, []) == []

    store.meta_set(conn, "collected", json.dumps(["Claude"]))
    seen = []
    conn.set_trace_callback(seen.append)
    coverage = Ledger._coverage(conn, ledger.now[0])
    conn.set_trace_callback(None)
    assert sum("FROM sources" in text for text in seen) == 1
    assert (coverage["status"], coverage["verifyingBytes"]) == ("verifying", 31)
    assert coverage["verifyingSince"] == _iso(50)
