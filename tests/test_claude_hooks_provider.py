"""Claude Code rows from hook events plus transcripts (synthetic files)."""

import copy
import json
import os
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from token_tracker import agent_links, claude_events, claude_hook, claude_provider, providers
from token_tracker.provider_policy import load_policies

NOW = time.time()
SID = "33333333-aaaa-bbbb-cccc-000000000003"
SECRET = "SECRET-PROMPT-TEXT"
SECRET_FILE = "passwords-do-not-leak.txt"


def stamp(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat().replace("+00:00", "Z")


def ev(ts, event, sid=SID, **kw):
    if isinstance(kw.get("tool_name"), str):
        raw = kw["tool_name"]
        kw["tool_name"] = "mcp" if raw.startswith("mcp__") else claude_hook._TOOL_CATEGORIES.get(raw, "other")
    return {"ts": ts, "event": event, "session_id": sid, "claude_pid": 4242, "claude_pid_created": 777, **kw}


def usage(inp, cached, creation, out):
    return {"input_tokens": inp, "cache_read_input_tokens": cached, "cache_creation_input_tokens": creation,
            "output_tokens": out}


@pytest.mark.parametrize("initial,reduce_record,needles", [
    (claude_provider._new_usage_state, claude_provider._reduce_usage,
     claude_provider._USAGE_NEEDLES),
])
def test_claude_filtered_reduction_matches_unfiltered_on_append(tmp_path, initial, reduce_record, needles):
    path = tmp_path / "transcript.jsonl"
    # Escaped keys and ignored invalid UTF-8 can hide a semantic key from a raw search.
    records = [
        b'{"noise": 1}',
        b'{"c\\u0077d": "/work/project"}',
        b'{"entrypoint" : "cli"}',
        b'{"\\u0074ype": "user", "timestamp": "2026-10-01T00:00:00Z"}',
        b'{"type": "assistant", "timestamp": "2026-10-01T00:00:01Z", "message": {"id": "m1", "\\u0075sage": {"input_tokens": 3}}}',
        b'{"type": "assistant", "timestamp": "2026-10-01T00:00:01Z", "message": {"id": "m1", "us\xffage": {"input_tokens": 5}}}',
    ]
    path.write_bytes(b'\n'.join(records) + b'\n' + b'{"type": "result"')

    def read(kind, selected):
        return providers._incremental_jsonl_reduce(
            kind, path, initial, reduce_record, needles=selected)

    assert read("claude-test-filtered", needles) == read("claude-test-unfiltered", None)
    with path.open("ab") as stream:
        stream.write(b', "timestamp": "2026-10-01T00:00:02Z"}\n{"irrelevant": true}\n')
    assert read("claude-test-filtered", needles) == read("claude-test-unfiltered", None)
    replacement = tmp_path / "replacement.jsonl"
    replacement.write_bytes(b'{"type":"assistant","message":{"usage":{"input_tokens":7}}}\n')
    os.replace(replacement, path)
    assert read("claude-test-filtered", needles) == read("claude-test-unfiltered", None)
    path.write_bytes(b'{"cwd":"/new"}\n')
    assert read("claude-test-filtered", needles) == read("claude-test-unfiltered", None)


def test_filtered_reduction_counts_usage_completed_by_append_and_replacement(tmp_path):
    path = tmp_path / "transcript.jsonl"
    ts = '"timestamp":"2026-10-01T00:00:0%dZ"'
    path.write_bytes(b'{"type":"assistant",' + (ts % 1).encode() + b',"message":{"id":"m1","usage":{"input_tokens":3}}}\n'
                     + b'{"type":"assistant",' + (ts % 2).encode() + b',"message":{"id":"m2","usa')

    def read(kind, selected):
        return providers._incremental_jsonl_reduce(
            kind, path, claude_provider._new_usage_state, claude_provider._reduce_usage, needles=selected)

    first = read("claude-append-filtered", claude_provider._USAGE_NEEDLES)
    assert first == read("claude-append-unfiltered", None) != claude_provider._new_usage_state()
    with path.open("ab") as stream:
        stream.write(b'ge":{"input_tokens":5}}}\n')
    completed = read("claude-append-filtered", claude_provider._USAGE_NEEDLES)
    assert completed == read("claude-append-unfiltered", None) != first
    replacement = tmp_path / "replacement.jsonl"
    replacement.write_bytes(b'{"type":"assistant",' + (ts % 3).encode() + b',"message":{"id":"m3","usage":{"input_tokens":7}}}\n')
    os.replace(replacement, path)
    replaced = read("claude-append-filtered", claude_provider._USAGE_NEEDLES)
    assert replaced == read("claude-append-unfiltered", None) not in (first, completed, claude_provider._new_usage_state())


def test_over_deep_json_line_is_skipped_like_invalid_json(tmp_path):
    path = tmp_path / "transcript.jsonl"
    deep = b"[" * 100_000 + b"]" * 100_000
    path.write_bytes(deep + b'\n{"type":"assistant","timestamp":"2026-10-01T00:00:01Z","message":{"id":"m1","usage":{"input_tokens":3}}}\n'
                     + b'{"usage":' + deep + b'}\n')

    state = providers._incremental_jsonl_reduce(
        "claude-test-deep", path, claude_provider._new_usage_state, claude_provider._reduce_usage)

    assert state == providers._incremental_jsonl_reduce(
        "claude-test-deep-filtered", path, claude_provider._new_usage_state, claude_provider._reduce_usage,
        needles=claude_provider._USAGE_NEEDLES)
    assert state != claude_provider._new_usage_state()


def test_claude_pid_associations_keep_all_time_scoped_process_identities():
    state = claude_events.new_file_state()
    claude_events.reduce_event(state, ev(10, "SessionStart"))
    claude_events.reduce_event(state, ev(20, "UserPromptSubmit", claude_pid=5000,
                                         claude_pid_created=9000))
    root = state["keys"][(SID, "")]
    assert root["pid_associations"] == [
        {"pid": 4242, "created": 777, "sid": SID, "first": 10.0, "last": 10.0,
         "observed_last": 10.0, "ambiguous": False},
        {"pid": 5000, "created": 9000, "sid": SID, "first": 20.0, "last": 20.0,
         "observed_last": 20.0, "ambiguous": False},
    ]
    associations = agent_links._association_map(state["keys"])
    assert associations[(4242, 777)] == [(SID, 10.0, float("inf"))]
    assert associations[(5000, 9000)] == [(SID, 20.0, float("inf"))]


def test_same_claude_process_a_to_b_to_a_keeps_three_association_transitions():
    state = claude_events.new_file_state()
    pid, created = 6000, 7000
    sid_a = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    sid_b = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
    for ts, sid in ((10, sid_a), (20, sid_b), (30, sid_a)):
        claude_events.reduce_event(state, {
            "ts": ts, "event": "UserPromptSubmit", "session_id": sid,
            "claude_pid": pid, "claude_pid_created": created,
        })

    associations = agent_links._association_map(state["keys"])
    assert associations[(pid, created)] == [
        (sid_a, 10.0, 20.0), (sid_b, 20.0, 30.0), (sid_a, 30.0, float("inf")),
    ]

    thread = "01234567-89ab-cdef-0123-456789abcdef"

    def session_at(epoch):
        result = agent_links.scan_codex_processes(
            table={20: (pid, "codex.exe"), pid: (1, "claude.exe"), 1: (0, "explorer.exe")},
            current_sid=b"sid", equal_sid=lambda left, right: left == right,
            process_sid=lambda _pid: b"sid",
            created=lambda process: {20: int((epoch + 11_644_473_600) * 10_000_000),
                                     pid: created, 1: 1}[process],
            command_line=lambda _pid: f"codex.exe exec resume {thread}",
            claude_states=state["keys"])
        return result[0]["claude_session_id"]

    assert session_at(25) == sid_b
    assert session_at(35) == sid_a


def assistant(ts, mid, model="claude-opus-5", use=None, blocks=None, stop=None, entry="cli"):
    return {"type": "assistant", "entrypoint": entry, "timestamp": stamp(ts), "cwd": "C:\\Users\\dev\\client-secret\\proj",
            "message": {"id": mid, "model": model, "usage": use or usage(10, 900, 90, 50),
                        "content": blocks or [{"type": "text", "text": SECRET}], "stop_reason": stop}}


def user(ts, text=SECRET):
    return {"type": "user", "timestamp": stamp(ts), "message": {"role": "user", "content": text}}


def interrupted_user(ts, text="[Request interrupted by user]", *, text_block=True):
    content = [{"type": "text", "text": text}] if text_block else text
    return {"type": "user", "timestamp": stamp(ts), "message": {"role": "user", "content": content}}


@pytest.fixture()
def world(tmp_path, monkeypatch):
    from token_tracker import t3_projection
    home = tmp_path / "claude"
    projects = home / "projects" / "A--proj"
    projects.mkdir(parents=True)
    events = tmp_path / "events"
    events.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    def checked(path, **kwargs):
        result = [(path, path.lstat())]
        for suffix in ("-wal", "-shm"):
            sidecar = Path(str(path) + suffix)
            result.append((sidecar, sidecar.lstat() if sidecar.exists() else None))
        return result
    monkeypatch.setattr(t3_projection, "_checked_files", checked)
    monkeypatch.setattr(t3_projection, "POLL_SECONDS", 0)
    monkeypatch.setattr(t3_projection, "REREAD_SECONDS", 0)
    claude_provider.reset_memo()

    class World:
        pass

    w = World()
    w.projects, w.events, w.tmp = projects, events, tmp_path
    w.writer = None

    def write(path, records):
        """A rewrite of the same length inside one clock tick looks unchanged to the cache, so move the time on."""
        before = path.stat().st_mtime_ns if path.exists() else 0
        path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
        if path.stat().st_mtime_ns <= before:
            os.utime(path, ns=(before + 1_000_000, before + 1_000_000))
        return path

    def transcript(sid, records):
        return write(projects / f"{sid}.jsonl", records)

    def hooks(records, now=NOW):
        name = claude_events.day_names(now)[1]
        write(events / name, records)

    def rows(now=NOW, alive=True):
        result = claude_provider.build_rows(now, lambda pid, created: alive, events, home / "projects")
        return {r["id"]: r for r in result}

    def t3_titles():
        path = tmp_path / "t3.sqlite"
        if w.writer is None:
            w.writer = sqlite3.connect(path)
            w.writer.execute("PRAGMA journal_mode=WAL")
            w.writer.execute("UPDATE projection_threads SET title=title")
            w.writer.commit()
        return dict(t3_projection.poll({"Claude"}, path=path).titles)

    w.transcript, w.hooks, w.rows, w.t3_titles = transcript, hooks, rows, t3_titles
    yield w
    if w.writer is not None:
        w.writer.close()


def test_hook_row_follows_codex_contract(world):
    world.transcript(SID, [{"type": "custom-title", "customTitle": "Ship the parser"},
                           user(NOW - 100), assistant(NOW - 60, "m1")])
    world.hooks([ev(NOW - 90, "UserPromptSubmit"), ev(NOW - 20, "PreToolUse", tool_name="Read", tool_use_id="t1")])
    row = world.rows()[SID]
    assert row["title"] == "Ship the parser"
    assert row["status"] == "running" and row["statusSource"] == "hook"
    assert row["executionStatus"] == "running" and row["executionSource"] == "hook"
    assert row["executionObservedAt"] == claude_events.iso(NOW - 20)
    assert row["executionSince"] == claude_events.iso(NOW - 90)
    assert row["executionActivity"]["kind"] == "reading" and row["activity"]["kind"] == "reading"
    assert row["model"] == "claude-opus-5"
    assert row["workspace"] == "C:/proj"
    assert row["contextTokens"] == 10 + 900 + 90
    assert row["contextWindow"] == 1_000_000 and row["contextPercent"] == 0
    assert row["lastRequest"] == {"input": 1000, "cached": 900, "output": 50}
    assert row["tokens"] == 1050 and row["turns"] == 1
    assert row["telemetryUnavailable"] is False
    assert row["resumable"] is True


def test_public_rows_expose_only_allowlisted_fields_and_no_private_text(world):
    world.transcript(SID, [
        {"type": "custom-title", "customTitle": "Safe title"},
        user(NOW - 100, SECRET),
        assistant(NOW - 60, "m1", blocks=[
            {"type": "text", "text": SECRET},
            {"type": "tool_use", "id": "t1", "name": "Write", "input": {"file_path": f"C:/x/{SECRET_FILE}", "content": SECRET}}]),
        {"type": "last-prompt", "lastPrompt": SECRET}, {"type": "ai-title", "aiTitle": SECRET}])
    # Hook lines go through the real writer's allowlist from hostile payloads.
    hostile = {"session_id": SID, "session_title": SECRET + " C:/private/transcript.txt",
               "prompt": SECRET, "cwd": "C:\\Users\\dev\\client-secret\\proj",
               "tool_input": {"file_path": f"C:/x/{SECRET_FILE}"}, "model": f"C:/x/{SECRET_FILE}",
               "agent_type": SECRET_FILE, "source": SECRET, "reason": SECRET_FILE}
    world.hooks([claude_hook.build_record({**hostile, "hook_event_name": "UserPromptSubmit"}, NOW - 90, 4242, 777),
                 claude_hook.build_record({**hostile, "hook_event_name": "PreToolUse", "tool_name": "Write",
                                           "tool_use_id": "t1"}, NOW - 20, 4242, 777)])
    rows = claude_provider.public_rows(claude_provider.build_rows(
        NOW, lambda p, c: True, world.events, world.projects.parent))
    blob = json.dumps(rows)
    for forbidden in (SECRET, SECRET_FILE, "client-secret", "Users", ".jsonl"):
        assert forbidden not in blob
    assert rows[0]["title"] == "Safe title"
    for row in rows:
        assert set(row) <= claude_provider.PUBLIC_FIELDS | {"path"}
        assert "objective" not in row and "preview" not in row
    # Hook files contain no text either.
    hook_text = "".join(p.read_text() for p in world.events.iterdir())
    for forbidden in (SECRET, SECRET_FILE, "client-secret", "transcript", "session_title", "private"):
        assert forbidden not in hook_text
    assert rows[0]["executionActivity"]["kind"] == "editing"


def test_ask_user_question_read_from_transcript_at_render_time(world):
    ask = {"type": "tool_use", "id": "ask1", "name": "AskUserQuestion",
           "input": {"questions": [{"question": "Which database?", "options": [{"label": "Postgres"}, {"label": "SQLite"}]}]}}
    world.transcript(SID, [user(NOW - 100), assistant(NOW - 30, "m1", blocks=[ask])])
    world.hooks([ev(NOW - 90, "UserPromptSubmit"),
                 ev(NOW - 29, "PreToolUse", tool_name="AskUserQuestion", tool_use_id="ask1", ask=True)])
    row = world.rows()[SID]
    assert row["status"] == "needs input" and row["executionStatus"] == "waiting"
    assert row["pendingQuestion"] and "Which database?" in row["pendingQuestion"]
    assert row["pendingOptions"] == ["Postgres", "SQLite"]
    assert row["pendingQuestionId"] == "ask1"
    # Answered: no question, back to running.
    world.hooks([ev(NOW - 90, "UserPromptSubmit"),
                 ev(NOW - 29, "PreToolUse", tool_name="AskUserQuestion", tool_use_id="ask1", ask=True),
                 ev(NOW - 10, "PostToolUse", tool_name="AskUserQuestion", tool_use_id="ask1", ask=True)])
    row = world.rows()[SID]
    assert row["status"] == "running" and row["pendingQuestion"] is None
    # The question text never reaches the hook files.
    assert "Which database" not in "".join(p.read_text() for p in world.events.iterdir())


def test_permission_wait_has_no_invented_question(world):
    world.transcript(SID, [user(NOW - 100)])
    world.hooks([ev(NOW - 90, "UserPromptSubmit"), ev(NOW - 20, "PermissionRequest", tool_name="Bash")])
    row = world.rows()[SID]
    assert row["status"] == "needs input" and row["pendingQuestion"] is None


def test_transcript_interrupt_mid_tool_projects_stopped(world):
    interrupted_at = NOW - 10
    world.transcript(SID, [
        user(NOW - 100),
        assistant(NOW - 60, "m1", blocks=[{
            "type": "tool_use", "id": "bash1", "name": "Bash", "input": {"command": "echo safe"}}]),
        {"type": "user", "timestamp": stamp(NOW - 15), "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "bash1", "content": "finished"}]}},
        interrupted_user(interrupted_at, "[Request interrupted by user for tool use]")])
    world.hooks([ev(NOW - 90, "UserPromptSubmit"),
                 ev(NOW - 20, "PreToolUse", tool_name="Bash", tool_use_id="bash1")])

    row = world.rows()[SID]

    assert row["status"] == "idle"
    assert row["executionStatus"] == "idle"
    assert row["executionTerminalAt"] == claude_events.iso(interrupted_at)
    assert row["stateDetail"] == "stopped"
    assert row["executionActivity"] is None and row["activity"] is None
    assert row["pendingQuestion"] is None and row["pendingOptions"] is None
    assert "Request interrupted by user" not in json.dumps(claude_provider.public_rows([row]))


def test_transcript_interrupt_during_generation_projects_stopped(world):
    interrupted_at = NOW - 10
    world.transcript(SID, [user(NOW - 100), assistant(NOW - 50, "m1"),
                           interrupted_user(interrupted_at, text_block=False)])
    world.hooks([ev(NOW - 90, "UserPromptSubmit")])

    row = world.rows()[SID]

    assert row["status"] == "idle" and row["executionStatus"] == "idle"
    assert row["executionTerminalAt"] == claude_events.iso(interrupted_at)
    assert row["stateDetail"] == "stopped"
    assert row["executionActivity"] is None and row["activity"] is None
    assert row["pendingQuestion"] is None
    assert "Request interrupted by user" not in json.dumps(claude_provider.public_rows([row]))


def test_new_prompt_after_transcript_interrupt_is_running(world):
    interrupted_at, prompt_at = NOW - 40, NOW - 20
    world.transcript(SID, [user(NOW - 100), assistant(NOW - 60, "m1"),
                           interrupted_user(interrupted_at), user(prompt_at, "new request")])
    world.hooks([ev(NOW - 90, "UserPromptSubmit"), ev(prompt_at, "UserPromptSubmit")])

    row = world.rows()[SID]

    assert row["status"] == "running" and row["executionStatus"] == "running"
    assert row["executionSince"] == claude_events.iso(prompt_at)
    assert row["executionTerminalAt"] is None and row["stateDetail"] is None
    assert row["pendingQuestion"] is None


def test_interrupt_older_than_current_run_is_ignored(world):
    interrupted_at, prompt_at = NOW - 40, NOW - 20
    world.transcript(SID, [user(NOW - 100), assistant(NOW - 60, "m1"),
                           interrupted_user(interrupted_at)])
    world.hooks([ev(NOW - 90, "UserPromptSubmit"), ev(prompt_at, "UserPromptSubmit"),
                 ev(NOW - 10, "PreToolUse", tool_name="Read", tool_use_id="read1")])

    row = world.rows()[SID]

    assert row["status"] == "running" and row["executionStatus"] == "running"
    assert row["executionSince"] == claude_events.iso(prompt_at)
    assert row["executionTerminalAt"] is None and row["stateDetail"] is None
    assert row["executionActivity"]["kind"] == "reading"


def test_transcript_only_session_is_never_running(world):
    # The legacy reducer calls this "running" (trailing user record). It must not.
    world.transcript(SID, [user(NOW - 30), assistant(NOW - 20, "m1")])
    row = world.rows()[SID]
    assert row["status"] != "running"
    assert row["executionStatus"] == "unavailable" and row["executionSource"] == "unavailable"
    assert row["telemetryUnavailable"] is True and row["executionActivity"] is None
    assert row["contextTokens"] == 1000  # usage is still reported


def test_transcript_fallback_reports_only_explicit_terminal_and_questions(world):
    world.transcript(SID, [user(NOW - 30), assistant(NOW - 20, "m1", stop="end_turn")])
    row = world.rows()[SID]
    assert row["status"] == "idle" and row["statusSource"] == "transcript"
    assert row["executionStatus"] == "unavailable"
    ask = {"type": "tool_use", "id": "ask9", "name": "AskUserQuestion", "input": {"question": "Proceed?"}}
    other = "44444444-aaaa-bbbb-cccc-000000000004"
    world.transcript(other, [user(NOW - 30), assistant(NOW - 20, "m2", blocks=[ask])])
    row = world.rows()[other]
    assert row["status"] == "needs input" and row["pendingQuestion"] == "Proceed?"
    assert row["executionStatus"] == "unavailable"


def test_hook_coverage_gap_falls_back_instead_of_running(world):
    world.transcript(SID, [user(NOW - 300), assistant(NOW - 5, "m1")])
    world.hooks([ev(NOW - 290, "UserPromptSubmit"), ev(NOW - 280, "PreToolUse", tool_name="Bash", tool_use_id="t1")])
    row = world.rows()[SID]
    assert row["executionStatus"] == "unavailable" and row["status"] != "running"
    assert row["executionActivity"] is None
    # With hooks covering the transcript it is running as usual.
    world.hooks([ev(NOW - 290, "UserPromptSubmit"), ev(NOW - 6, "PreToolUse", tool_name="Bash", tool_use_id="t1")])
    assert world.rows()[SID]["executionStatus"] == "running"


def test_hook_coverage_fallback_keeps_transcript_question(world):
    ask = {"type": "tool_use", "id": "ask-gap", "name": "AskUserQuestion",
           "input": {"question": "Choose safely?", "options": [{"label": "yes"}]}}
    world.transcript(SID, [user(NOW - 300), assistant(NOW - 5, "m1", blocks=[ask])])
    world.hooks([ev(NOW - 290, "UserPromptSubmit"), ev(NOW - 280, "PreToolUse", tool_name="Bash", tool_use_id="b1")])
    row = world.rows()[SID]
    assert row["executionStatus"] == "unavailable" and row["executionSource"] == "unavailable"
    assert row["status"] == "needs input" and row["pendingQuestion"] == "Choose safely?"
    assert row["pendingOptions"] == ["yes"]


def test_context_resets_after_compaction_until_next_request(world):
    world.transcript(SID, [user(NOW - 100), assistant(NOW - 80, "m1")])
    world.hooks([ev(NOW - 90, "UserPromptSubmit"), ev(NOW - 70, "PreCompact"), ev(NOW - 60, "PostCompact")])
    row = world.rows()[SID]
    assert row["contextTokens"] is None and row["lastRequest"] is None
    assert row["executionStatus"] == "running"
    world.transcript(SID, [user(NOW - 100), assistant(NOW - 80, "m1"), assistant(NOW - 50, "m2", use=usage(5, 100, 0, 10))])
    assert world.rows()[SID]["contextTokens"] == 105


def test_context_unknown_model_is_null_and_usage_dedupes_by_message(world):
    world.transcript(SID, [
        assistant(NOW - 60, "m1", model="mystery-model", use=usage(1, 2, 3, 1)),
        assistant(NOW - 59, "m1", model="mystery-model", use=usage(1, 2, 3, 40)),
        assistant(NOW - 50, "m2", model="mystery-model", use=usage(2, 4, 6, 8))])
    world.hooks([ev(NOW - 70, "UserPromptSubmit"), ev(NOW - 5, "Stop")])
    row = world.rows()[SID]
    assert row["contextTokens"] == 12 and row["contextWindow"] is None and row["contextPercent"] is None
    assert row["tokens"] == (1 + 2 + 3 + 40) + (2 + 4 + 6 + 8) and row["turns"] == 2


def test_subagent_rows_attach_to_session(world):
    world.transcript(SID, [user(NOW - 100), assistant(NOW - 60, "m1")])
    child_dir = world.projects / SID / "subagents"
    child_dir.mkdir(parents=True)
    (child_dir / "agent-agentA.jsonl").write_text(
        json.dumps(assistant(NOW - 30, "c1", model="claude-haiku-4-5", use=usage(1, 1, 1, 1))) + "\n", encoding="utf-8")
    world.hooks([ev(NOW - 90, "UserPromptSubmit"),
                 ev(NOW - 40, "SubagentStart", agent_id="agentA", agent_type="haiku-builder"),
                 ev(NOW - 20, "PreToolUse", agent_id="agentA", agent_type="haiku-builder", tool_name="Grep", tool_use_id="c1")])
    rows = world.rows()
    child = rows[f"{SID}:agentA"]
    assert child["parentId"] == SID and child["agentName"] == "haiku-builder"
    assert child["executionStatus"] == "running" and child["executionActivity"]["kind"] == "searching"
    assert child["model"] == "claude-haiku-4-5" and child["title"] is None
    assert child["contextModel"] == "claude-haiku-4-5" and child["contextTokens"] == 3
    assert rows[SID]["executionStatus"] == "running" and "parentId" not in rows[SID]
    assert child["resumable"] is False  # subagents are not resumable sessions


def test_dead_process_ends_rows(world):
    world.transcript(SID, [user(NOW - 100), assistant(NOW - 60, "m1")])
    world.hooks([ev(NOW - 90, "UserPromptSubmit"), ev(NOW - 60, "PermissionRequest", tool_name="Bash")])
    row = world.rows(alive=False)[SID]
    assert row["executionStatus"] == "idle" and row["status"] == "idle" and row["stateDetail"] == "finished"
    assert row["pendingQuestion"] is None


def test_snapshot_survives_missing_desktop_quota(world):
    world.transcript(SID, [user(NOW - 100), assistant(NOW - 60, "m1")])
    world.hooks([ev(NOW - 90, "UserPromptSubmit")], now=time.time())

    def broken():
        raise RuntimeError("no Claude Desktop")

    monkey_events = world.events
    original = claude_hook.events_dir
    claude_hook.events_dir = lambda: str(monkey_events)
    try:
        snapshot = claude_provider.ClaudeCodeProvider(broken, broken).snapshot()
    finally:
        claude_hook.events_dir = original
    assert snapshot["connected"] is True and snapshot["name"] == "Claude"
    assert snapshot["fiveHour"]["percent"] is None and snapshot["weekly"]["percent"] is None
    assert [c["id"] for c in snapshot["chats"]] == [SID]
    assert all(c["path"] for c in snapshot["chats"])  # internal path for the live index only


def test_snapshot_keeps_quota_but_replaces_desktop_chats(world, monkeypatch):
    monkeypatch.setattr(claude_hook, "events_dir", lambda: str(world.events))
    world.transcript(SID, [user(NOW - 100), assistant(NOW - 60, "m1")])
    world.hooks([ev(NOW - 90, "UserPromptSubmit")], now=time.time())

    class Desktop:
        def snapshot(self):
            return {"connected": True, "name": "Claude", "fiveHour": {"percent": 42}, "weekly": {"percent": 7},
                    "cache": {"percent": 80}, "activity": [{"date": "2026-10-22", "value": 5}],
                    "chats": [{"id": "legacy", "objective": SECRET, "preview": SECRET, "path": "x"}]}

    snapshot = claude_provider.ClaudeCodeProvider(Desktop).snapshot()
    assert snapshot["fiveHour"]["percent"] == 42 and snapshot["weekly"]["percent"] == 7
    # Parity: provider-level cache/activity come from the transcript reader, not the base.
    assert snapshot["cache"] == claude_provider.usage_aggregates()["cache"]
    assert snapshot["activity"] != [{"date": "2026-10-22", "value": 5}]
    assert [c["id"] for c in snapshot["chats"]] == [SID]
    assert SECRET not in json.dumps(snapshot["chats"])


def test_default_provider_uses_limits_only_base(world, monkeypatch):
    class Limits:
        def snapshot(self):
            return {"connected": True, "name": "Claude", "fiveHour": {"percent": 51},
                    "weekly": {"percent": 12}, "cache": None, "activity": [], "chats": []}

    def desktop_unexpected():
        raise AssertionError("legacy Desktop provider must not scan transcripts")

    monkeypatch.setattr(providers, "ClaudeDesktopProvider", desktop_unexpected)
    monkeypatch.setattr(providers, "ClaudeLimitsProvider", Limits)
    monkeypatch.setattr(claude_hook, "events_dir", lambda: str(world.events))
    snapshot = claude_provider.ClaudeCodeProvider().snapshot()
    assert snapshot["fiveHour"]["percent"] == 51 and snapshot["weekly"]["percent"] == 12


def test_live_row_discards_inferred_status(world, monkeypatch, real_claude_cached_rows):
    monkeypatch.setattr(claude_provider, "_cached_rows", real_claude_cached_rows)
    world.transcript(SID, [user(NOW - 30), assistant(NOW - 20, "m1")])
    world.hooks([ev(NOW - 25, "UserPromptSubmit"), ev(NOW - 3, "Stop")], now=time.time())
    legacy = {"key": f"Claude:{SID}", "status": "running", "statusSource": None, "pendingQuestion": "stale",
              "stateDetail": "x", "objective": SECRET}
    import token_tracker.claude_provider as cp
    original = cp.build_rows
    cp.build_rows = lambda *a, **k: original(NOW, lambda p, c: True, world.events, world.projects.parent)
    try:
        claude_provider.reset_memo()
        row = claude_provider.live_row(legacy, {"id": SID})
    finally:
        cp.build_rows = original
    assert row["key"] == f"Claude:{SID}"
    assert row["status"] == "idle" and row["executionStatus"] == "idle" and row["executionSource"] == "hook"
    assert row["pendingQuestion"] is None and "objective" not in row
    missing = claude_provider.live_row({"key": "Claude:nope", "status": "running"}, {"id": "nope"})
    assert missing["status"] == "unavailable" and missing["executionStatus"] == "unavailable"


def test_live_state_keeps_hook_execution_for_claude(world, monkeypatch, real_claude_cached_rows):
    monkeypatch.setattr(claude_provider, "_cached_rows", real_claude_cached_rows)
    monkeypatch.setattr(claude_hook, "events_dir", lambda: str(world.events))
    policies = load_policies({"TOKEN_TRACKER_CLAUDE_COLLECT": "1", "TOKEN_TRACKER_CLAUDE_SHOW": "1",
                              "TOKEN_TRACKER_CODEX_COLLECT": "0"})
    monkeypatch.setattr(providers, "POLICIES", policies)
    monkeypatch.setattr(claude_events, "default_alive", lambda pid, created: True)
    monkeypatch.setattr(providers.ClaudeDesktopProvider, "_usage", lambda self: (_ for _ in ()).throw(RuntimeError("none")))
    now = time.time()
    world.transcript(SID, [user(now - 30), assistant(now - 20, "m1")])
    world.hooks([ev(now - 25, "UserPromptSubmit"), ev(now - 3, "PreToolUse", tool_name="Edit", tool_use_id="t1")], now=now)
    claude_provider.reset_memo()
    snapshot = claude_provider.ClaudeCodeProvider().snapshot()
    providers._index_live_paths([snapshot], providers.public_policies(policies)["generation"])
    claude_provider.reset_memo()
    live = providers.live_state()
    chat = next(c for c in live["chats"] if c["id"] == SID)
    assert chat["executionStatus"] == "running" and chat["executionSource"] == "hook"
    assert chat["executionActivity"]["kind"] == "editing"
    assert chat["status"] == "running" and chat["statusSource"] == "hook"
    blob = json.dumps(live)
    assert SECRET not in blob and ".jsonl" not in blob and "path" not in chat


def test_desktop_origin_session_is_not_resumable(world):
    world.transcript(SID, [user(NOW - 30), assistant(NOW - 20, "m1", entry="claude-desktop")])
    world.hooks([ev(NOW - 25, "UserPromptSubmit")])
    assert world.rows()[SID]["resumable"] is False


# ----------------------------------------------------- review fixes F1, F11, F12

def test_public_title_model_and_agent_values_are_restricted(world):
    """F1: render-time title, model and agent values cannot carry paths or free text."""
    world.transcript(SID, [
        {"type": "custom-title", "customTitle": f"Fix parser C:\\Users\\dev\\{SECRET_FILE} and ~/notes/{SECRET_FILE}"},
        user(NOW - 100), assistant(NOW - 60, "m1", model=f"C:/models/{SECRET_FILE}")])
    child_dir = world.projects / SID / "subagents"
    child_dir.mkdir(parents=True)
    (child_dir / "agent-kid.jsonl").write_text(
        json.dumps(assistant(NOW - 30, "c1", model=SECRET)) + "\n", encoding="utf-8")
    # agent_type reaching the reducer through a hand-written line (not the hook) is still checked.
    world.hooks([ev(NOW - 90, "UserPromptSubmit"),
                 ev(NOW - 40, "SubagentStart", agent_id="kid", agent_type=f"../{SECRET_FILE}")])
    rows = world.rows()
    blob = json.dumps(claude_provider.public_rows(list(rows.values())))
    assert SECRET_FILE not in blob and SECRET not in blob and "Users" not in blob and "notes/" not in blob
    assert rows[SID]["title"] == "Fix parser and"
    assert rows[SID]["model"] is None and rows[SID]["contextModel"] is None
    assert rows[f"{SID}:kid"]["agentName"] is None and rows[f"{SID}:kid"]["model"] is None
    assert claude_provider.public_title("C:/only/a/path.txt") is None
    assert claude_provider.public_title("Ship it") == "Ship it"


def test_child_model_comes_from_child_evidence_not_parent(world):
    """F12: an Opus parent's Haiku child reports Haiku; with no child evidence, no model."""
    world.transcript(SID, [user(NOW - 100), assistant(NOW - 60, "m1", model="claude-opus-5")])
    world.hooks([ev(NOW - 95, "SessionStart", source="startup", model="claude-opus-5", workspace="C:/proj"),
                 ev(NOW - 90, "UserPromptSubmit"),
                 ev(NOW - 40, "SubagentStart", agent_id="hk", agent_type="haiku-builder", model="claude-haiku-4-5"),
                 ev(NOW - 39, "SubagentStart", agent_id="nm", agent_type="general-purpose")])
    rows = world.rows()
    assert rows[SID]["model"] == "claude-opus-5"
    assert rows[f"{SID}:hk"]["model"] == "claude-haiku-4-5"
    assert rows[f"{SID}:nm"]["model"] is None  # never inherits the parent's model
    # Session-wide facts are still shared with the child.
    assert rows[f"{SID}:hk"]["workspace"] == rows[SID]["workspace"]


def test_coverage_loss_keeps_explicit_terminal_and_never_runs(world):
    """F11: without hook coverage, transcript terminal/question projection is kept; Running is not."""
    world.transcript(SID, [user(NOW - 300), assistant(NOW - 5, "m1", stop="end_turn")])
    world.hooks([ev(NOW - 290, "UserPromptSubmit"), ev(NOW - 280, "PreToolUse", tool_name="Bash", tool_use_id="b1")])
    row = world.rows()[SID]
    assert row["executionStatus"] == "unavailable" and row["executionActivity"] is None
    assert row["status"] == "idle" and row["statusSource"] == "transcript"
    # An unanswered question wins over the terminal, and is the transcript's own text.
    ask = {"type": "tool_use", "id": "ask-x", "name": "AskUserQuestion",
           "input": {"question": "Deploy now?", "options": [{"label": "no"}]}}
    world.transcript(SID, [user(NOW - 300), assistant(NOW - 5, "m2", blocks=[ask])])
    row = world.rows()[SID]
    assert row["status"] == "needs input" and row["pendingQuestion"] == "Deploy now?"
    assert row["pendingQuestionId"] == "ask-x" and row["executionStatus"] != "running"


# ------------------------------------------------------------- round 2: G6

def test_ai_title_is_the_row_title_when_no_custom_title(world, monkeypatch):
    """G6: custom-title first, then ai-title; path-stripped, capped, render-time only."""
    world.transcript(SID, [user(NOW - 100), {"type": "ai-title", "aiTitle": f"Refactor C:/x/{SECRET_FILE} parser " + "y" * 200},
                           assistant(NOW - 60, "m1")])
    world.hooks([ev(NOW - 90, "UserPromptSubmit")])
    title = world.rows()[SID]["title"]
    assert title.startswith("Refactor parser ") and len(title) <= 80 and SECRET_FILE not in title
    world.transcript(SID, [{"type": "ai-title", "aiTitle": "Generated"}, {"type": "custom-title", "customTitle": "Mine"},
                           user(NOW - 100), assistant(NOW - 60, "m1")])
    assert world.rows()[SID]["title"] == "Mine"
    # Transcript-only fallback rows use the same rule.
    other = "44444444-aaaa-bbbb-cccc-000000000004"
    world.transcript(other, [{"type": "ai-title", "aiTitle": "Fallback title"}, user(NOW - 50), assistant(NOW - 40, "m9")])
    assert world.rows()[other]["title"] == "Fallback title"
    # Never persisted: the hook writer has no title field at all.
    record = claude_hook.build_record({"hook_event_name": "UserPromptSubmit", "session_id": SID,
                                       "session_title": "Generated", "ai_title": "Generated"}, NOW, 1, 2)
    assert "Generated" not in json.dumps(record)


def test_title_and_model_survive_the_transcript_rewrite_during_compaction(world):
    """Claude rewrites the transcript on compaction; the row keeps its last title and model meanwhile."""
    world.transcript(SID, [{"type": "custom-title", "customTitle": "Ship the parser"},
                           user(NOW - 100), assistant(NOW - 60, "m1")])
    world.hooks([ev(NOW - 90, "UserPromptSubmit")])
    assert world.rows()[SID]["title"] == "Ship the parser"
    world.transcript(SID, [{"type": "system", "subtype": "compact_boundary", "timestamp": stamp(NOW - 5)}])
    world.hooks([ev(NOW - 90, "UserPromptSubmit"), ev(NOW - 5, "PreCompact")])
    row = world.rows()[SID]
    assert row["status"] == "compacting"
    assert row["title"] == "Ship the parser" and row["model"] == "claude-opus-5"
    world.transcript(SID, [{"type": "custom-title", "customTitle": "Renamed"}, user(NOW - 3)])
    assert world.rows()[SID]["title"] == "Renamed"


def test_parent_title_tracks_t3_rename_and_survives_missing_source(world):
    database = world.tmp / "t3.sqlite"
    with sqlite3.connect(database) as db:
        db.execute("CREATE TABLE projection_threads (thread_id TEXT, title TEXT, deleted_at TEXT, archived_at TEXT)")
        db.execute("CREATE TABLE provider_session_runtime (thread_id TEXT, provider_name TEXT, resume_cursor_json TEXT)")
        db.execute("INSERT INTO projection_threads VALUES (?, ?, NULL, NULL)", ("thread", "Original T3 title"))
        db.execute("INSERT INTO provider_session_runtime VALUES (?, ?, ?)",
                   ("thread", "claudeAgent", json.dumps({"resume": SID})))
    world.transcript(SID, [{"type": "ai-title", "aiTitle": "Original first prompt"},
                           user(NOW - 100), assistant(NOW - 60, "m1")])
    world.hooks([ev(NOW - 90, "UserPromptSubmit")])
    assert world.rows()[SID]["title"] == "Original first prompt"
    assert world.t3_titles()[SID] == "Original T3 title"
    with sqlite3.connect(database) as db:
        db.execute("UPDATE projection_threads SET title = ?", ("Renamed T3 title",))
    assert world.t3_titles()[SID] == "Renamed T3 title"
    with sqlite3.connect(database) as db:
        db.execute("DELETE FROM provider_session_runtime")
    assert SID not in world.t3_titles()
    assert world.rows()[SID]["title"] == "Original first prompt"


def test_t3_deep_invalid_cursor_is_skipped(world):
    database = world.tmp / "t3.sqlite"
    with sqlite3.connect(database) as db:
        db.execute("CREATE TABLE projection_threads (thread_id TEXT, title TEXT, deleted_at TEXT, archived_at TEXT)")
        db.execute("CREATE TABLE provider_session_runtime (thread_id TEXT, provider_name TEXT, resume_cursor_json TEXT)")
        db.execute("INSERT INTO projection_threads VALUES ('deep', 'ignored', NULL, NULL)")
        db.execute("INSERT INTO provider_session_runtime VALUES (?, ?, ?)", ("deep", "claudeAgent", "[" * 1500 + "]" * 1500))
    world.transcript(SID, [{"type": "ai-title", "aiTitle": "Transcript"}, user(NOW - 5)])
    world.hooks([ev(NOW - 5, "UserPromptSubmit")])
    assert SID not in world.t3_titles()
    assert world.rows()[SID]["title"] == "Transcript"


def test_t3_ambiguous_binding_evicts_cached_title(world):
    database = world.tmp / "t3.sqlite"
    with sqlite3.connect(database) as db:
        db.execute("CREATE TABLE projection_threads (thread_id TEXT, title TEXT, deleted_at TEXT, archived_at TEXT)")
        db.execute("CREATE TABLE provider_session_runtime (thread_id TEXT, provider_name TEXT, resume_cursor_json TEXT)")
        db.execute("INSERT INTO projection_threads VALUES ('one', 'T3 title', NULL, NULL)")
        db.execute("INSERT INTO provider_session_runtime VALUES (?, ?, ?)", ("one", "claudeAgent", json.dumps({"resume": SID})))
    world.transcript(SID, [{"type": "ai-title", "aiTitle": "Transcript"}, user(NOW - 5)])
    world.hooks([ev(NOW - 5, "UserPromptSubmit")])
    assert world.t3_titles()[SID] == "T3 title"
    with sqlite3.connect(database) as db:
        db.execute("INSERT INTO projection_threads VALUES ('two', 'Other', NULL, NULL)")
        db.execute("INSERT INTO provider_session_runtime VALUES (?, ?, ?)", ("two", "claudeAgent", json.dumps({"resume": SID})))
    assert SID not in world.t3_titles()
    assert world.rows()[SID]["title"] == "Transcript"


def test_question_survives_the_permission_events_claude_sends_after_it(world):
    """Claude sends AskUserQuestion, then PermissionRequest and a permission_prompt Notification for the same wait."""
    ask = {"type": "tool_use", "id": "toolu_q1", "name": "AskUserQuestion",
           "input": {"questions": [{"question": "Where should it run?", "header": "Run",
                                    "options": [{"label": "Hosted"}, {"label": "Local"}]}]}}
    world.transcript(SID, [user(NOW - 30), assistant(NOW - 10, "m1", blocks=[ask])])
    world.hooks([ev(NOW - 30, "UserPromptSubmit", prompt_id="p1"),
                 ev(NOW - 10, "PreToolUse", tool_name="AskUserQuestion", tool_use_id="toolu_q1", prompt_id="p1"),
                 ev(NOW - 9.99, "PermissionRequest", tool_name="AskUserQuestion", prompt_id="p1"),
                 ev(NOW - 4, "Notification", notification_type="permission_prompt", prompt_id="p1")])
    row = world.rows()[SID]
    assert row["status"] == "needs input" and row["executionStatus"] == "waiting"
    assert row["pendingQuestion"] == "Where should it run?"
    assert row["pendingOptions"] == ["Hosted", "Local"] and row["pendingQuestionId"] == "toolu_q1"
    # Answering clears it; a later plain permission prompt carries no question.
    world.hooks([ev(NOW - 30, "UserPromptSubmit", prompt_id="p1"),
                 ev(NOW - 10, "PreToolUse", tool_name="AskUserQuestion", tool_use_id="toolu_q1", prompt_id="p1"),
                 ev(NOW - 9.99, "PermissionRequest", tool_name="AskUserQuestion", prompt_id="p1"),
                 ev(NOW - 4, "Notification", notification_type="permission_prompt", prompt_id="p1"),
                 ev(NOW - 3, "PostToolUse", tool_name="AskUserQuestion", tool_use_id="toolu_q1", prompt_id="p1"),
                 ev(NOW - 2, "PermissionRequest", tool_name="Bash", prompt_id="p1")])
    world.transcript(SID, [user(NOW - 30), assistant(NOW - 10, "m1", blocks=[ask]),
                           {"type": "user", "timestamp": stamp(NOW - 3),
                            "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_q1"}]}}])
    row = world.rows()[SID]
    assert row["status"] == "needs input" and row["pendingQuestion"] is None


# ------------------------------------------------- parity: provider aggregates

def _local_day(epoch):
    return datetime.fromtimestamp(epoch, providers._local_timezone()).date().isoformat()


def _usage5(inp, out, read, w5, w1):
    return {"input_tokens": inp, "output_tokens": out, "cache_read_input_tokens": read,
            "cache_creation": {"ephemeral_5m_input_tokens": w5, "ephemeral_1h_input_tokens": w1}}


@pytest.mark.parametrize("sizes", [(90_000,), (120_000,), (90_000, 120_000), (100_000,)])
def test_haiku_request_tiers_survive_aggregates_and_insights(world, tmp_path, sizes):
    from token_tracker import insights

    # Each request includes every kind of input, and output is billed at the same tier.
    requests = [_usage5(size - 30_000, 2_000, 10_000, 10_000, 10_000) for size in sizes]
    world.transcript(SID, [assistant(NOW - 10 - i, f"r{i}", model="claude-haiku-5-5", use=use)
                           for i, use in enumerate(requests)])
    aggregate = claude_provider.usage_aggregates(now=NOW, root=world.projects.parent)
    expected = sum(((size - 30_000) * rates[0] + 10_000 * sum(rates[1:4]) + 2_000 * rates[4]) / 1_000_000
                   for size, rates in ((size, providers.HAIKU_5_5_LONG_PROMPT if size > 100_000
                                        else providers.CLAUDE_PRICING["haiku-5.5"]) for size in sizes))
    assert aggregate["cache"]["apiEquivalentCost"] == pytest.approx(round(expected, 4))
    snapshot = {"providers": [{"name": "Claude", "_insightsData": aggregate["_insightsData"]}]}
    peak_store = insights.LimitPeakStore(tmp_path / "peaks", owner_check=lambda: False)
    result = insights.build_insights(snapshot, "30d", now=datetime.fromtimestamp(NOW, timezone.utc),
                                     peak_store=peak_store)["providers"][0]
    row = result["models"][0]
    assert row["apiEquivalentCost"] == pytest.approx(round(expected, 4))
    assert "estimate" not in row


@pytest.mark.parametrize("missing", ["input_tokens", "cache_read_input_tokens", "cache_creation"])
def test_haiku_incomplete_usage_stays_low_estimate(world, tmp_path, missing):
    from token_tracker import insights

    incomplete = _usage5(80_000, 2_000, 20_000, 10_000, 10_000)
    del incomplete[missing]
    world.transcript(SID, [
        assistant(NOW - 10, "incomplete", model="claude-haiku-5-5", use=incomplete),
        assistant(NOW - 9, "complete", model="claude-haiku-5-5", use=_usage5(60_000, 2_000, 10_000, 10_000, 10_000)),
    ])
    aggregate = claude_provider.usage_aggregates(now=NOW, root=world.projects.parent)
    snapshot = {"providers": [{"name": "Claude", "_insightsData": aggregate["_insightsData"]}]}
    peaks = insights.LimitPeakStore(tmp_path / "peaks", owner_check=lambda: False)
    row = insights.build_insights(snapshot, "30d", now=datetime.fromtimestamp(NOW, timezone.utc),
                                  peak_store=peaks)["providers"][0]["models"][0]
    assert row["estimate"] == "low"


def test_aggregates_match_desktop_shapes_and_window(world):
    """Parity: 31-day totals, cache-hit rate, activity and model usage from transcripts."""
    old = NOW - 40 * 86400
    first = world.transcript(SID, [
        assistant(NOW - 3600, "r1", use=_usage5(10, 5, 80, 4, 1)),
        assistant(NOW - 3599, "r1", use=_usage5(10, 20, 80, 4, 1)),   # same response, later block: max kept
        assistant(NOW - 86400 * 2, "r2", model="claude-haiku-4-5", use=_usage5(1, 1, 0, 0, 0)),
        assistant(old, "r-old", use=_usage5(999, 999, 0, 0, 0)),       # outside the window
    ])
    os.utime(first, (NOW - 3000, NOW - 3000))
    # A resumed transcript copies r1 again: counted once.
    resumed = world.transcript("55555555-aaaa-bbbb-cccc-000000000005", [
        assistant(NOW - 3600, "r1", use=_usage5(10, 20, 80, 4, 1)),
        assistant(NOW - 600, "r3", use=_usage5(2, 3, 50, 0, 0))])
    child_dir = world.projects / SID / "subagents"
    child_dir.mkdir(parents=True)
    (child_dir / "agent-kid.jsonl").write_text(
        json.dumps(assistant(NOW - 300, "c1", model="claude-haiku-4-5", use=_usage5(1, 1, 8, 0, 0))) + "\n",
        encoding="utf-8")
    agg = claude_provider.usage_aggregates(NOW, world.projects.parent)
    r1, r2, r3, c1 = 10 + 20 + 80 + 4 + 1, 2, 2 + 3 + 50, 1 + 1 + 8
    assert agg["tracked31Days"] == r1 + r2 + r3 + c1 and agg["trackingWindowDays"] == 31
    assert agg["lifetimeTokens"] == agg["tracked31Days"]
    assert agg["tracked31DaysLabel"] == providers._human_tokens(agg["tracked31Days"])
    cache = agg["cache"]
    read, uncached, created = 80 + 50 + 8, 10 + 1 + 2 + 1, 5
    assert (cache["read"], cache["uncachedInput"], cache["cacheCreation"]) == (read, uncached, created)
    assert cache["percent"] == round(read * 100 / (read + uncached + created))
    assert cache["output"] == 20 + 1 + 3 + 1
    assert {"apiEquivalentCost", "cacheSavings", "pricingCoverage", "estimated", "priceBasis"} <= set(cache)
    days = {row["date"]: row["value"] for row in agg["activity"]}
    assert _local_day(old) not in days
    assert days[_local_day(NOW - 86400 * 2)] >= r2
    assert sum(days.values()) == agg["tracked31Days"]
    assert [row["date"] for row in agg["activity"]] == sorted(days)
    usage = {row["model"]: row for row in agg["modelUsage"]}
    assert usage["claude-haiku-4-5"]["tokens"] == r2 + c1 and usage["claude-haiku-4-5"]["subagentTokens"] == c1
    assert usage["claude-opus-5"]["observedRequests"] == 2 and usage["claude-haiku-4-5"]["subagentRequests"] == 1
    del resumed


def test_aggregates_are_incremental_not_rescans(world, monkeypatch):
    path = world.transcript(SID, [assistant(NOW - 100 - i, f"m{i}", use=_usage5(1, 1, 1, 0, 0)) for i in range(20)])
    calls = {"n": 0}
    real = claude_provider._reduce_usage

    def counting(state, item):
        calls["n"] += 1
        real(state, item)

    monkeypatch.setattr(claude_provider, "_reduce_usage", counting)
    first = claude_provider.usage_aggregates(NOW, world.projects.parent)["tracked31Days"]
    assert calls["n"] == 20 and first == 60
    calls["n"] = 0
    assert claude_provider.usage_aggregates(NOW, world.projects.parent)["tracked31Days"] == 60
    assert calls["n"] == 0  # unchanged file: served from the checkpoint
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(assistant(NOW - 5, "m-new", use=_usage5(1, 1, 1, 0, 0))) + "\n")
    assert claude_provider.usage_aggregates(NOW, world.projects.parent)["tracked31Days"] == 63
    assert calls["n"] == 1  # only the appended line was reduced


def test_aggregates_hold_no_text_and_empty_data_is_null(world):
    assert claude_provider.usage_aggregates(NOW, world.projects.parent)["cache"] is None
    world.transcript(SID, [user(NOW - 50), assistant(NOW - 40, "m1", model=f"C:/x/{SECRET_FILE}")])
    agg = claude_provider.usage_aggregates(NOW, world.projects.parent)
    blob = json.dumps(agg)
    assert SECRET not in blob and SECRET_FILE not in blob
    assert [row["model"] for row in agg["modelUsage"]] == ["unknown"]
    state = claude_provider._new_usage_state()
    claude_provider._reduce_usage(state, assistant(NOW - 40, "m1"))
    assert SECRET not in repr(state)


def test_snapshot_carries_aggregates_with_limits_base(world, monkeypatch):
    class Limits:
        def snapshot(self):
            return {"connected": True, "name": "Claude", "fiveHour": {"percent": 3}, "weekly": {"percent": 4},
                    "cache": None, "activity": [], "chats": [], "limitsOnly": True}

    monkeypatch.setattr(providers, "ClaudeLimitsProvider", Limits)
    monkeypatch.setattr(claude_hook, "events_dir", lambda: str(world.events))
    world.transcript(SID, [user(NOW - 50), assistant(NOW - 40, "m1")])
    snapshot = claude_provider.ClaudeCodeProvider().snapshot()
    assert snapshot["cache"]["percent"] is not None and snapshot["activity"]
    assert snapshot["tracked31Days"] == 10 + 900 + 90 + 50 and snapshot["modelUsage"]
    assert snapshot["fiveHour"]["percent"] == 3 and "limitsOnly" not in snapshot
    # A failure in aggregation never breaks the snapshot.
    monkeypatch.setattr(claude_provider, "usage_aggregates", lambda: (_ for _ in ()).throw(RuntimeError("x")))
    assert claude_provider.ClaudeCodeProvider().snapshot()["fiveHour"]["percent"] == 3


@pytest.mark.parametrize("arrival", [
    ((10, "a"), (20, "b"), (30, "a")),
    ((10, "a"), (30, "a"), (20, "b")),
    ((20, "b"), (10, "a"), (30, "a")),
    ((30, "a"), (20, "b"), (10, "a")),
])
def test_out_of_order_hook_arrival_never_links_the_wrong_session(arrival):
    state = claude_events.new_file_state()
    pid, created = 6100, 7100
    sids = {"a": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa", "b": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"}
    for ts, who in arrival:
        claude_events.reduce_event(state, {
            "ts": ts, "event": "UserPromptSubmit", "session_id": sids[who],
            "claude_pid": pid, "claude_pid_created": created,
        })
    thread = "01234567-89ab-cdef-0123-456789abcdef"
    result = agent_links.scan_codex_processes(
        table={20: (pid, "codex.exe"), pid: (1, "claude.exe"), 1: (0, "explorer.exe")},
        current_sid=b"sid", equal_sid=lambda left, right: left == right,
        process_sid=lambda _pid: b"sid",
        created=lambda process: {20: int((35 + 11_644_473_600) * 10_000_000), pid: created, 1: 1}[process],
        command_line=lambda _pid: f"codex.exe exec resume {thread}",
        claude_states=state["keys"])
    # In order, the job at 35 belongs to A; any other arrival order is
    # ambiguous and must publish no parent rather than B.
    linked = [row["claude_session_id"] for row in result]
    assert sids["b"] not in linked
    if arrival == ((10, "a"), (20, "b"), (30, "a")):
        assert linked == [sids["a"]]


def test_claude_snapshot_insights_survive_build_and_restore(world, monkeypatch, tmp_path, request):
    """Reproduces the served case: the live Claude provider must emit insight data, and that
    data must survive snapshot persistence and restore so the Insights reader sees sessions,
    models, cost, cache and active hours."""
    from token_tracker import insights, server

    world.transcript(SID, [
        assistant(NOW - 3600, "r1", use=_usage5(10, 5, 80, 4, 1)),
        assistant(NOW - 7200, "r2", model="claude-haiku-4-5", use=_usage5(1, 1, 0, 0, 0)),
        assistant(NOW - 40 * 86400, "r-old", use=_usage5(999, 999, 0, 0, 0)),
    ])
    child_dir = world.projects / SID / "subagents"
    child_dir.mkdir(parents=True)
    (child_dir / "agent-kid.jsonl").write_text(
        json.dumps(assistant(NOW - 300, "c1", model="claude-haiku-4-5", use=_usage5(1, 1, 8, 0, 0))) + "\n",
        encoding="utf-8")
    monkeypatch.setattr(claude_provider, "projects_root", lambda: world.projects.parent)
    monkeypatch.setattr(claude_provider, "build_rows", lambda *a, **k: [])

    class Limits:
        def snapshot(self):
            return {"connected": True, "name": "Claude", "fiveHour": {"percent": 24},
                    "weekly": {"percent": 4}, "activity": []}

    live = claude_provider.ClaudeCodeProvider(limits_factory=Limits).snapshot()
    insight_data = live["_insightsData"]
    assert {(s["id"], s["subagent"]) for s in insight_data["sessions"]} == {(SID, False), ("agent-kid", True)}
    assert insight_data["activeHours"]
    assert "claude-opus-5" in insight_data["dailyModels"][_local_day(NOW - 3600)]

    snapshot = {"generatedAt": datetime.now(timezone.utc).isoformat(), "enabledProviders": ["Claude"],
                "limitProviders": [], "providers": [live]}
    monkeypatch.setattr(server, "_record_insights_peaks", lambda value: None)
    monkeypatch.setattr(server.SnapshotCache, "_shown_provider_names", staticmethod(lambda: {"Claude"}))
    monkeypatch.setattr(server, "build_snapshot", lambda: copy.deepcopy(snapshot))
    path = tmp_path / "stats-snapshot.json"
    server.SnapshotCache(persist_path=path, compatibility="test")._build()
    # The refresh behind the restored copy waits until that copy has been read; otherwise it can finish first.
    read = threading.Event()
    monkeypatch.setattr(server, "build_snapshot", lambda: read.wait(10) and copy.deepcopy(snapshot))
    restored_cache = server.SnapshotCache(persist_path=path, compatibility="test")
    def finish_refresh():
        read.set()
        # Finish before monkeypatch restores the process-wide provider functions.
        with restored_cache.condition:
            assert restored_cache.condition.wait_for(lambda: not restored_cache.building, timeout=10)
    request.addfinalizer(finish_refresh)
    restored = restored_cache.get()
    assert restored is not None and restored["snapshotCache"]["stale"] is True

    result = insights.build_insights(
        restored, "30d", peak_store=insights.LimitPeakStore(tmp_path / "peaks.jsonl", owner_check=lambda: False),
        allowed_names={"Claude"})
    claude = result["providers"][0]
    assert claude["totals"]["sessions"] == 1 and claude["totals"]["subagentsActive"] == 1
    assert claude["totals"]["activeHours"] >= 2.0
    assert claude["totals"]["cacheHitRate"] is not None
    assert {model["name"] for model in claude["models"]} == {"claude-opus-5", "claude-haiku-4-5"}
    assert claude["totals"]["apiEquivalentCost"] is not None


def test_usage_aggregates_tolerate_checkpoints_without_epochs(tmp_path, monkeypatch):
    # A checkpoint written before per-response epochs existed must not break aggregation.
    old = claude_provider._new_usage_state()
    old.pop("epochs")
    assert claude_provider._USAGE_KIND.endswith("-v3")
    monkeypatch.setattr(providers, "_incremental_jsonl_reduce", lambda *a, **k: old)
    monkeypatch.setattr(claude_provider, "_usage_files", lambda base, since: [(0, "x", tmp_path / "s.jsonl")])
    result = claude_provider.usage_aggregates(root=tmp_path)
    assert "_insightsData" in result


@pytest.mark.parametrize("age,alive,silent", [
    (20, True, True), (1799, True, True), (1801, True, False), (400, False, False), (400, None, False)])
def test_silent_since_needs_a_live_process(world, age, alive, silent):
    world.transcript(SID, [user(NOW - 5000)])
    world.hooks([ev(NOW - age - 1, "UserPromptSubmit"), ev(NOW - age, "PreToolUse", tool_name="Bash", tool_use_id="t1")])
    row = world.rows(alive=alive)[SID]
    assert row["silentSince"] == (claude_events.iso(NOW - age) if silent else None)


def test_silent_since_is_null_once_the_run_ends(world):
    world.transcript(SID, [user(NOW - 500), interrupted_user(NOW - 300)])
    world.hooks([ev(NOW - 490, "UserPromptSubmit"), ev(NOW - 400, "PreToolUse", tool_name="Bash", tool_use_id="t1")])
    assert world.rows()[SID]["silentSince"] is None


def test_live_row_without_a_match_clears_silent_since(monkeypatch):
    monkeypatch.setattr(claude_provider, "_cached_rows", lambda: [])
    assert claude_provider.live_row({"key": "Claude:x", "silentSince": "x"}, {"id": "x"})["silentSince"] is None


def test_saved_parent_row_is_never_quiet():
    from token_tracker import agent_links
    row = {"id": "x", "silentSince": "2026-10-06T12:00:00Z"}
    assert agent_links._saved_parent(row)["silentSince"] is None and row["silentSince"]
    assert agent_links._saved_parent(None) is None


def agent_meta(world, aid, parent=None, **extra):
    folder = world.projects / SID / "subagents"
    folder.mkdir(parents=True, exist_ok=True)
    meta = dict(extra, **({} if parent is None else {"parentAgentId": parent}))
    (folder / f"agent-{aid}.meta.json").write_text(json.dumps(meta), encoding="utf-8")


def chat_with_agents(world, agents, events=()):
    """One running chat plus ``agents`` = {aid: parentAgentId or None}, each started a while ago."""
    world.transcript(SID, [user(NOW - 100), assistant(NOW - 60, "m1")])
    records = [ev(NOW - 90, "UserPromptSubmit")]
    for offset, (aid, parent) in enumerate(agents.items()):
        records.append(ev(NOW - 80 + offset, "SubagentStart", agent_id=aid, agent_type="worker"))
        agent_meta(world, aid, parent)
    world.hooks(records + list(events))


def test_agent_started_by_an_agent_sits_under_it_to_any_depth(world):
    chat_with_agents(world, {"one": None, "two": "one", "three": "two"})
    rows = world.rows()
    assert rows[f"{SID}:one"]["parentId"] == SID
    assert rows[f"{SID}:two"]["parentId"] == f"{SID}:one"
    assert rows[f"{SID}:three"]["parentId"] == f"{SID}:two"


@pytest.mark.parametrize("parent", ["ghost", "kid", "../one", "x" * 129, 7, ["one"], {"id": "one"}, ""])
def test_bad_parent_falls_back_to_the_chat(world, parent):
    chat_with_agents(world, {"one": None, "kid": parent})
    assert world.rows()[f"{SID}:kid"]["parentId"] == SID


def test_parents_that_loop_fall_back_to_the_chat_and_hangers_on_stay_put(world):
    chat_with_agents(world, {"a": "b", "b": "c", "c": "a", "d": "a"})
    rows = world.rows()
    assert [rows[f"{SID}:{aid}"]["parentId"] for aid in "abc"] == [SID] * 3
    assert rows[f"{SID}:d"]["parentId"] == f"{SID}:a"


@pytest.mark.parametrize("body", ["not json", "[1]", "[" * 100_000, " " * (64 * 1024) + '{"parentAgentId": "one"}'])
def test_unreadable_meta_falls_back_to_the_chat(world, body):
    chat_with_agents(world, {"one": None, "kid": "one"})
    (world.projects / SID / "subagents" / "agent-kid.meta.json").write_text(body, encoding="utf-8")
    assert world.rows()[f"{SID}:kid"]["parentId"] == SID


def test_parent_long_finished_stays_as_long_as_its_child_runs(world):
    world.transcript(SID, [user(NOW - 100), assistant(NOW - 60, "m1")])
    old = NOW - claude_provider.CHILD_WINDOW_SECONDS - 600
    for aid, parent in (("top", None), ("mid", "top"), ("leaf", "mid"), ("gone", None)):
        agent_meta(world, aid, parent)
    records = [ev(NOW - 5000, "UserPromptSubmit")]
    for aid in ("top", "mid", "gone"):
        records += [ev(old - 10, "SubagentStart", agent_id=aid), ev(old, "SubagentStop", agent_id=aid)]
    records += [ev(NOW - 40, "SubagentStart", agent_id="leaf")]
    world.hooks(records)
    rows = world.rows()
    assert rows[f"{SID}:leaf"]["parentId"] == f"{SID}:mid" and rows[f"{SID}:mid"]["parentId"] == f"{SID}:top"
    assert rows[f"{SID}:top"]["parentId"] == SID and f"{SID}:gone" not in rows
    assert rows[f"{SID}:mid"]["executionStatus"] != "running"


def test_starter_is_seen_working_while_the_agent_it_started_reports(world):
    # The widget folds a running agent away after 150 s without an event; waiting on a child is not silence.
    world.transcript(SID, [user(NOW - 900), assistant(NOW - 800, "m1")])
    agent_meta(world, "boss")
    agent_meta(world, "hand", "boss")
    world.hooks([ev(NOW - 700, "UserPromptSubmit"), ev(NOW - 600, "SubagentStart", agent_id="boss"),
                 ev(NOW - 500, "SubagentStart", agent_id="hand"),
                 ev(NOW - 10, "PreToolUse", agent_id="hand", tool_name="Read", tool_use_id="t1")])
    rows = world.rows()
    assert rows[f"{SID}:boss"]["executionStatus"] == "running"
    assert rows[f"{SID}:boss"]["executionObservedAt"] == claude_events.iso(NOW - 10)


def test_running_agent_keeps_a_chat_whose_own_events_are_a_day_old(world):
    world.transcript(SID, [user(NOW - 100), assistant(NOW - 60, "m1")])
    day = claude_provider.ROW_WINDOW_SECONDS
    records = [ev(NOW - day - 100, "UserPromptSubmit"), ev(NOW - 40, "SubagentStart", agent_id="late")]
    (world.events / claude_events.day_names(NOW - day - 100)[1]).write_text(
        json.dumps(records[0]) + "\n", encoding="utf-8")
    world.hooks(records[1:])
    rows = world.rows()
    assert rows[f"{SID}:late"]["executionStatus"] == "running" and SID in rows


@pytest.mark.parametrize("model,used,window,percent", [
    ("claude-fable-5-2", 500_000, 1_000_000, 50), ("claude-opus-5-6", 500_000, 1_000_000, 50),
    ("claude-sonnet-5-6", 500_000, 1_000_000, 50), ("claude-haiku-5-5", 500_000, 1_000_000, 50),
    ("claude-opus-4-7", 500_000, 1_000_000, 50), ("claude-haiku-4-5", 100_000, 200_000, 50),
    ("claude-haiku-4-5", 260_000, 200_000, 130), ("claude-opus-5-6", 1_100_000, 1_000_000, 110),
    ("claude-opus-4-6", 150_000, None, None), ("claude-sonnet-4-6", 150_000, None, None),
    ("claude-sonnet-4-6", 300_000, 1_000_000, 30),
])
def test_chat_context_uses_the_models_window_and_goes_over_100(world, model, used, window, percent):
    world.transcript(SID, [user(NOW - 100), assistant(NOW - 60, "m1", model=model, use=usage(used, 0, 0, 1))])
    world.hooks([ev(NOW - 20, "UserPromptSubmit")])
    row = world.rows()[SID]
    assert (row["contextWindow"], row["contextPercent"]) == (window, percent)


# ------------------------------------------------- quiet inside one open tool call

OPEN = claude_provider.OPEN_CALL_SECONDS


def quiet_call(world, silent, extra=(), tools=("t1",)):
    """A chat and a nested agent, each silent for ``silent`` seconds inside an open command."""
    start = NOW - silent
    world.transcript(SID, [user(start - 30), assistant(start - 5, "m1")])
    agent_meta(world, "boss")
    agent_meta(world, "hand", "boss")
    records = [ev(start - 30, "UserPromptSubmit"), ev(start - 20, "SubagentStart", agent_id="boss"),
               ev(start - 10, "SubagentStart", agent_id="hand")]
    for tool in tools:
        records += [ev(start, "PreToolUse", tool_name="Bash", tool_use_id=tool),
                    ev(start, "PreToolUse", agent_id="hand", tool_name="Bash", tool_use_id="a" + tool)]
    world.hooks(records + list(extra))


def shows_running(row, now=NOW):
    """The widget's rule: running, and observed no more than 150 s ago."""
    observed = claude_provider._epoch(row["executionObservedAt"])
    return row["executionStatus"] == "running" and observed is not None and 0 <= now - observed <= 150


@pytest.mark.parametrize("silent", [300, 720])
def test_open_command_keeps_chat_and_nested_agents_running(world, silent):
    quiet_call(world, silent)
    rows = world.rows()
    for key in (SID, f"{SID}:boss", f"{SID}:hand"):
        assert shows_running(rows[key]), key
        assert rows[key]["silentSince"] == rows[key]["executionObservedAt"]
    assert rows[f"{SID}:hand"]["executionActivity"]["kind"] == "running_command"


def test_open_call_counts_for_fifteen_minutes_at_most(world):
    # Also the missed PostToolUse: nothing else ever arrives.
    quiet_call(world, OPEN + 60)
    rows = world.rows()
    assert not any(shows_running(rows[key]) for key in (SID, f"{SID}:boss", f"{SID}:hand"))
    assert rows[SID]["executionObservedAt"] == claude_events.iso(NOW - OPEN - 60)


def test_open_call_ends_at_once_when_the_process_is_gone(world):
    quiet_call(world, 300)
    rows = world.rows(alive=False)
    assert not any(row["executionStatus"] == "running" for row in rows.values())


@pytest.mark.parametrize("event,kw", [
    ("PostToolUseFailure", {"tool_name": "Bash", "tool_use_id": "t1", "is_interrupt": True}),
    ("Stop", {}),
    ("SessionEnd", {"reason": "other"}),
])
def test_ended_chat_is_not_held_by_its_open_call(world, event, kw):
    quiet_call(world, 300, [ev(NOW - 200, event, **kw)])
    assert world.rows()[SID]["executionStatus"] != "running"


def test_interrupted_chat_no_longer_holds_its_agents(world):
    quiet_call(world, 300, [ev(NOW - 200, "PostToolUseFailure", tool_name="Bash", tool_use_id="t1",
                               is_interrupt=True)])
    rows = world.rows()
    assert not any(shows_running(rows[key]) for key in (SID, f"{SID}:boss", f"{SID}:hand"))


@pytest.mark.parametrize("ago,held", [(200, False), (320, True)])
def test_an_interrupt_only_the_transcript_saw_stops_holding_the_agents(world, ago, held):
    # No hook arrives for it. One from before the open call says nothing about that call.
    quiet_call(world, 300)
    world.transcript(SID, [user(NOW - 330), assistant(NOW - 305, "m1"), interrupted_user(NOW - ago)])
    rows = world.rows()
    assert [shows_running(rows[key]) for key in (f"{SID}:boss", f"{SID}:hand")] == [held, held]


def test_post_written_before_its_pre_leaves_no_open_call(world):
    world.transcript(SID, [user(NOW - 400), assistant(NOW - 350, "m1")])
    world.hooks([ev(NOW - 400, "UserPromptSubmit"),
                 ev(NOW - 299, "PostToolUse", tool_name="Bash", tool_use_id="t1"),
                 ev(NOW - 300, "PreToolUse", tool_name="Bash", tool_use_id="t1")])
    assert not shows_running(world.rows()[SID])


@pytest.mark.parametrize("done,running", [(("t1",), True), (("t1", "t2"), False)])
def test_parallel_calls_hold_while_one_is_still_open(world, done, running):
    ends = [ev(NOW - 290, "PostToolUse", agent_id=aid, tool_name="Bash", tool_use_id=prefix + tool)
            for tool in done for aid, prefix in (("", ""), ("hand", "a"))]
    for record in ends:
        if not record["agent_id"]:
            del record["agent_id"]
    quiet_call(world, 300, ends, tools=("t1", "t2"))
    rows = world.rows()
    assert [shows_running(rows[key]) for key in (SID, f"{SID}:hand")] == [running] * 2


@pytest.mark.parametrize("silent", [20, 300])
def test_agent_with_no_start_event_needs_its_transcript(world, silent):
    world.transcript(SID, [user(NOW - 400), assistant(NOW - 350, "m1")])
    folder = world.projects / SID / "subagents"
    folder.mkdir(parents=True)
    (folder / "agent-real.jsonl").write_text(json.dumps(assistant(NOW - silent, "a1")) + "\n", encoding="utf-8")
    world.hooks([ev(NOW - 400, "UserPromptSubmit")]
                + [ev(NOW - silent, "PreToolUse", agent_id=aid, tool_name="Bash", tool_use_id=aid)
                   for aid in ("real", "phantom")])
    rows = world.rows()
    assert f"{SID}:phantom" not in rows
    assert shows_running(rows[f"{SID}:real"])


def waiting_on_agent(world, waited, child_silent, extra=()):
    """Chat -> Sonnet (in a foreground Agent call for ``waited``) -> Haiku (in one command for ``child_silent``)."""
    start, call = NOW - waited, NOW - child_silent
    world.transcript(SID, [user(start - 60), assistant(start - 50, "m1")])
    agent_meta(world, "sonnet")
    agent_meta(world, "haiku", "sonnet")
    world.hooks([ev(start - 40, "UserPromptSubmit"),
                 ev(start - 30, "PreToolUse", tool_name="Agent", tool_use_id="r1"),
                 ev(start - 20, "SubagentStart", agent_id="sonnet"),
                 ev(start, "PreToolUse", agent_id="sonnet", tool_name="Agent", tool_use_id="s1"),
                 ev(start + 1, "SubagentStart", agent_id="haiku"),
                 ev(call, "PreToolUse", agent_id="haiku", tool_name="Bash", tool_use_id="h1"), *extra])
    return world.rows()


@pytest.mark.parametrize("waited", [OPEN + 120, 3 * OPEN])
def test_parent_waiting_past_the_cap_follows_its_running_child(world, waited):
    rows = waiting_on_agent(world, waited, 300)
    assert rows[f"{SID}:sonnet"]["parentId"] == SID
    assert rows[f"{SID}:haiku"]["parentId"] == f"{SID}:sonnet"
    for key in (SID, f"{SID}:sonnet", f"{SID}:haiku"):
        assert shows_running(rows[key]), key


@pytest.mark.parametrize("child_end", [
    [],  # died in its command: its own cap runs out
    [ev(NOW - 200, "SubagentStop", agent_id="haiku")],
])
def test_child_that_ended_or_died_stops_holding_its_parent(world, child_end):
    rows = waiting_on_agent(world, OPEN + 600, 300 if child_end else OPEN + 60, child_end)
    assert not any(shows_running(rows[key]) for key in (SID, f"{SID}:sonnet", f"{SID}:haiku") if key in rows)


def test_parent_keeps_its_own_cap_after_the_child_ends(world):
    rows = waiting_on_agent(world, 600, 300, [ev(NOW - 200, "SubagentStop", agent_id="haiku")])
    assert shows_running(rows[f"{SID}:sonnet"]) and shows_running(rows[SID])
    assert rows[f"{SID}:haiku"]["executionStatus"] != "running"


def test_held_row_is_never_observed_after_now(world):
    now = int(NOW) + 0.9999999  # would round up to the next second
    quiet_call(world, 300)
    row = world.rows(now=now)[SID]
    assert claude_provider._epoch(row["executionObservedAt"]) <= now
