"""Claude event states shared with the reader's checkpoints (synthetic event files only)."""

import json
import os
import random
import threading
import time
from copy import deepcopy
from pathlib import Path

import pytest

from token_tracker import agent_links, claude_events, claude_provider, providers

NOW = time.mktime((2026, 10, 22, 12, 0, 0, 0, 0, -1))
SIDS = [f"11111111-aaaa-bbbb-cccc-{n:012d}" for n in range(12)]
YESTERDAY, TODAY = claude_events.day_names(NOW)
EVENTS = ("SessionStart", "SessionEnd", "UserPromptSubmit", "Stop", "StopFailure", "Notification", "PermissionRequest",
          "PreToolUse", "PostToolUse", "PostToolUseFailure", "PreCompact", "PostCompact", "SubagentStart", "SubagentStop")


def ev(ts, event, sid=SIDS[0], pid=4242, **more):
    return {"ts": ts, "event": event, "session_id": sid, "claude_pid": pid, "claude_pid_created": 777, **more}


def stream(seed, count, start, sids=8, pids=5):
    """Events of every kind, with few enough processes that sessions keep taking them over."""
    rng, out = random.Random(seed), []
    for n in range(count):
        more = {"prompt_id": f"p{rng.randrange(40)}", "tool_use_id": f"t{rng.randrange(400)}", "model": "claude-opus-5",
                "tool_name": rng.choice(["shell", "read", "ask"]), "is_interrupt": rng.random() < .5,
                "source": rng.choice(["clear", "resume"]), "reason": "other", "workspace": "w",
                "notification_type": rng.choice(["idle_prompt", "permission_prompt"])}
        if rng.random() < .3:
            more.update(agent_id=f"a{rng.randrange(4)}", agent_type="Explore")
        if rng.random() < .3:
            more["launcher_codex_thread_id"] = f"c{rng.randrange(5)}"
        event = EVENTS[n % len(EVENTS)] if n < 40 else rng.choice(EVENTS)
        out.append(ev(start + n * .5 - rng.random() * 3, event, SIDS[rng.randrange(sids)], 100 + rng.randrange(pids), **more))
    return out


def add(path: Path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="") as handle:
        handle.write("".join(json.dumps(record) + "\n" for record in records))


def load(folder):
    return claude_events.load_states(NOW, folder)


def shape(value, ids=None):
    """Content, order and which dicts are one and the same object, in a form == can compare."""
    ids = {} if ids is None else ids
    if isinstance(value, (dict, list)):
        if id(value) in ids:
            return ("same", ids[id(value)])
        ids[id(value)] = len(ids)
        if isinstance(value, dict):
            return ("dict", [(key, shape(item, ids)) for key, item in value.items()])
        return ("list", [shape(item, ids) for item in value])
    return value


def containers(value, found=None):
    found = {} if found is None else found
    if isinstance(value, (dict, list)) and id(value) not in found:
        found[id(value)] = value
        for item in (value.values() if isinstance(value, dict) else value):
            containers(item, found)
    return found


def checkpoint(path):
    resolved = providers._resolve_memoized(path)
    return next((item for key, item in providers._JSONL_CHECKPOINTS.items() if key[1] == resolved), None)


@pytest.fixture(autouse=True)
def clean():
    def reset():
        providers._JSONL_CHECKPOINTS.clear()
        providers._JSONL_CHECKPOINT_BYTES = 0
    reset()
    yield
    reset()


@pytest.mark.parametrize("seed,sids,pids", [(1, 8, 5), (2, 2, 1), (3, 12, 400)])
def test_a_copied_state_reduces_on_exactly_like_one_that_was_never_copied(seed, sids, pids):
    """Goes past every limit on kept intervals, processes, tools and turns."""
    records = stream(seed, 2500, NOW - 5000, sids, pids)
    whole, copied, former = (claude_events.new_file_state() for _ in range(3))
    for n, record in enumerate(records):
        claude_events.reduce_event(whole, record)
        if n % 7 == 0:
            former = copied
            check = n % 210 == 0
            before = shape(former) if check else None
            copied = claude_events.copy_file_state(former)
            if check:
                assert shape(copied) == shape(deepcopy(former)) == before
                assert not containers(copied).keys() & containers(former).keys()
        claude_events.reduce_event(copied, record)
        if n % 7 == 0 and check:
            assert shape(former) == before
    assert shape(copied) == shape(whole)


def test_an_unchanged_file_is_shared_and_an_append_leaves_the_earlier_result_alone(tmp_path):
    add(tmp_path / TODAY, stream(4, 60, NOW - 500))
    first = load(tmp_path)
    kept = shape(first)
    assert all(load(tmp_path)[key] is state for key, state in first.items())
    add(tmp_path / TODAY, [ev(NOW - 1, "UserPromptSubmit", prompt_id="new")])
    second = load(tmp_path)
    assert shape(first) == kept
    assert second[(SIDS[0], "")]["prompt_id"] == "new"


def test_todays_events_never_change_yesterdays_state(tmp_path):
    """A process taken over by another session, and a clear, both write to older sessions."""
    add(tmp_path / YESTERDAY, [ev(NOW - 90000, "UserPromptSubmit", SIDS[0])])
    first = load(tmp_path)
    kept, seed = shape(first), checkpoint(tmp_path / YESTERDAY)["state"]
    seed_kept = shape(seed)
    add(tmp_path / TODAY, [ev(NOW - 50, "SessionStart", SIDS[1], source="clear")])
    states = load(tmp_path)
    assert states[(SIDS[0], "")]["end_reason"] == "clear"
    assert states[(SIDS[0], "")]["pid_associations"][0]["last"] == NOW - 50
    assert shape(first) == kept and shape(seed) == seed_kept
    assert checkpoint(tmp_path / YESTERDAY)["state"] is seed


def test_every_way_a_file_can_change_matches_a_cold_read(tmp_path):
    today, yesterday = tmp_path / TODAY, tmp_path / YESTERDAY

    def same_as_cold():
        warm, saved = load(tmp_path), providers._JSONL_CHECKPOINTS.copy()
        size = providers._JSONL_CHECKPOINT_BYTES
        assert size == sum(item["cost"] for item in saved.values())
        for key, item in saved.items():
            assert item["cost"] == providers._jsonl_state_cost(item["state"], key, item["extra"])
        providers._JSONL_CHECKPOINTS.clear()
        cold = load(tmp_path)
        providers._JSONL_CHECKPOINTS.clear()
        providers._JSONL_CHECKPOINTS.update(saved)
        providers._JSONL_CHECKPOINT_BYTES = size
        assert shape(warm) == shape(cold)
        return warm

    add(yesterday, stream(5, 80, NOW - 90000))
    same_as_cold()
    add(today, stream(6, 80, NOW - 600))
    same_as_cold()
    add(today, stream(7, 10, NOW - 300))
    same_as_cold()
    add(yesterday, stream(8, 10, NOW - 80000))  # a late append to yesterday
    same_as_cold()
    line = json.dumps(ev(NOW - 5, "UserPromptSubmit", SIDS[11]))
    for piece, there in ((line[:30], False), (line[30:], True), ("\n", True)):  # torn, whole but unended, ended
        with today.open("a", encoding="utf-8", newline="") as handle:
            handle.write(piece)
        assert ((SIDS[11], "") in same_as_cold()) is there
    today.write_text(json.dumps(ev(NOW - 4, "Stop", SIDS[10])) + "\n", encoding="utf-8")  # rewritten, shorter
    assert (SIDS[11], "") not in same_as_cold()
    stamp = today.stat().st_mtime_ns + 5_000_000
    today.write_text(json.dumps(ev(NOW - 3, "Stop", SIDS[9])) + "\n", encoding="utf-8")  # same length
    os.utime(today, ns=(stamp, stamp))
    assert (SIDS[10], "") not in same_as_cold()
    today.unlink()
    same_as_cold()


def test_a_failure_halfway_leaves_the_published_state_whole(tmp_path, monkeypatch):
    add(tmp_path / TODAY, stream(9, 40, NOW - 500))
    first = load(tmp_path)
    kept, real, calls = shape(first), claude_events.reduce_event, []
    add(tmp_path / TODAY, stream(10, 5, NOW - 100))

    def failing(state, record):
        calls.append(1)
        real(state, record)
        if len(calls) == 3:
            raise RuntimeError("stopped")

    monkeypatch.setattr(claude_events, "reduce_event", failing)
    with pytest.raises(RuntimeError):
        load(tmp_path)
    monkeypatch.setattr(claude_events, "reduce_event", real)
    assert shape(first) == kept
    after = load(tmp_path)
    providers._JSONL_CHECKPOINTS.clear()
    assert shape(after) == shape(load(tmp_path))


def test_threads_reading_during_appends_each_get_one_whole_moment(tmp_path):
    records = stream(11, 60, NOW - 900)
    prefixes, state = set(), claude_events.new_file_state()
    prefixes.add(repr(shape(state["keys"])))
    for record in records:
        claude_events.reduce_event(state, record)
        prefixes.add(repr(shape(state["keys"])))
    add(tmp_path / TODAY, records[:1])
    results, errors, stop = [], [], threading.Event()

    def reader():
        try:
            while not stop.is_set():
                got = load(tmp_path)
                results.append((got, repr(shape(got))))
        except Exception as error:  # noqa: BLE001 - reported by the assertion below
            errors.append(error)

    threads = [threading.Thread(target=reader) for _ in range(4)]
    for thread in threads:
        thread.start()
    for record in records[1:]:
        seen, give_up = len(results), time.monotonic() + 2
        add(tmp_path / TODAY, [record])
        while len(results) <= seen and not errors and time.monotonic() < give_up:
            time.sleep(.001)
    stop.set()
    for thread in threads:
        thread.join()
    assert not errors
    assert len({text for _got, text in results}) > 3
    for got, text in results:
        assert text in prefixes  # one moment of the file, never a mix
        assert repr(shape(got)) == text  # and it stayed that way
    assert repr(shape(load(tmp_path))) == repr(shape(state["keys"]))


def test_nothing_that_reads_the_states_changes_them(tmp_path, monkeypatch):
    projects, events = tmp_path / "projects", tmp_path / "events"
    add(events / TODAY, stream(12, 400, NOW - 300))
    # An agent whose start was missed is believed only when its transcript exists.
    # Its process belongs to it alone, so the link code reads on past the owner check.
    codex = "01234567-89ab-cdef-0123-456789abcdef"
    add(events / TODAY, [ev(NOW - 9, "UserPromptSubmit", SIDS[9], 555, launcher_codex_thread_id=codex),
                         ev(NOW - 8, "PreToolUse", SIDS[9], agent_id="abc123def", tool_use_id="x", tool_name="read")])
    add(projects / "p" / f"{SIDS[9]}.jsonl", [{"type": "user", "timestamp": "2026-10-22T06:00:00Z"}])
    add(projects / "p" / SIDS[9] / "subagents" / "agent-abc123def.jsonl", [{"type": "user"}])
    states = load(events)
    kept = shape(states)
    rows = claude_provider.build_rows(NOW, lambda pid, created: True, events, projects)
    assert any(row["id"] == f"{SIDS[9]}:abc123def" for row in rows)
    claude_events.project_all(states, lambda pid, created: False)
    agent_links._association_map(states)
    agent_links._unique_child_hook_session(states, (100, 777))
    agent_links.scan_claude_process_links(claude_states=states, table={100: (1, "claude.exe"), 1: (0, "x")},
                                          current_sid="S-1", created=lambda pid: 777, process_sid=lambda pid: "S-1",
                                          command_argv=lambda pid: None)
    assert agent_links._unique_child_hook_session(states, (555, 777)) == SIDS[9]
    assert states[SIDS[9], ""]["launcher_associations"]
    agent_links.scan_claude_process_links(claude_states=states, table={555: (1, "claude.exe"), 1: (0, "x")},
                                          current_sid="S-1", created=lambda pid: 777, process_sid=lambda pid: "S-1",
                                          equal_sid=lambda a, b: a == b, command_argv=lambda pid: None)
    parent = next(sid for sid, aid in states if not aid and sid != SIDS[9] and states[sid, ""]["pid_associations"])
    for name, value in (("_RUN_ROWS", {}), ("_CLAUDE_LINK_CONTRADICTIONS", set()), ("_CONTRADICTION_SEEN", {}),
                        ("_OBSERVED_IDENTITIES", {}), ("_LAST_FULL_SCAN_AT", float("-inf")),
                        ("_instance_mutex_held", lambda: True),
                        ("_CLAUDE_PROCESS_LINKS", {SIDS[9]: {
                            "child_pid": 555, "child_created": 777, "direct_child_created": 777, "last_seen": NOW,
                            "parent_provider": "Claude", "parent_session_id": parent,
                            "parent_pid": 9999, "parent_created": 1}})):
        monkeypatch.setattr(agent_links, name, value)
    chat = {"id": SIDS[9]}
    agent_links.apply_exact_links(
        [{"name": "Claude", "chats": [chat]}, {"name": "Codex", "chats": []}], root=tmp_path, now=NOW,
        registry_path=tmp_path / "registry.json", permission_check=lambda _policies: True,
        registry_reader=lambda _: [], registry_writer=lambda *a, **k: True, receipts_reader=lambda _: [],
        process_table_reader=lambda: {}, current_sid_reader=lambda: b"sid", process_sid=lambda _: b"sid",
        equal_sid=lambda a, b: a == b, process_created_reader=lambda _pid: 777, command_line=lambda _pid: "",
        scan=lambda **_kwargs: [], hooks=lambda: states)
    assert chat.get("parentId") == parent  # the link was checked against the shared states
    assert shape(states) == kept
    assert all(load(events)[key] is state for key, state in states.items())


@pytest.mark.parametrize("limit", ["_JSONL_CHECKPOINT_MAX_ENTRIES", "_JSONL_CHECKPOINT_MAX_BYTES"])
def test_a_dropped_or_refused_checkpoint_changes_no_result(tmp_path, monkeypatch, limit):
    first, more = stream(5, 200, NOW - 600), stream(6, 60, NOW - 400)
    add(tmp_path / YESTERDAY, stream(4, 100, NOW - 90000))
    add(tmp_path / TODAY, first)
    monkeypatch.setattr(providers, limit, 1)
    held = load(tmp_path)
    kept = shape(held)
    add(tmp_path / TODAY, more)
    after = shape(load(tmp_path))
    assert shape(held) == kept
    monkeypatch.undo()
    add(tmp_path / "cold" / YESTERDAY, stream(4, 100, NOW - 90000))
    add(tmp_path / "cold" / TODAY, first + more)
    assert after == shape(load(tmp_path / "cold"))


def test_midnight_starts_from_todays_final_state_and_leaves_it_alone(tmp_path):
    add(tmp_path / TODAY, stream(7, 200, NOW - 600))
    held = load(tmp_path)
    kept = shape(held)
    tomorrow = NOW + 86400
    records = stream(8, 80, tomorrow - 300)
    add(tmp_path / claude_events.day_names(tomorrow)[1], records)
    after = claude_events.load_states(tomorrow, tmp_path)
    assert shape(held) == kept
    add(tmp_path / "cold" / TODAY, stream(7, 200, NOW - 600))
    add(tmp_path / "cold" / claude_events.day_names(tomorrow)[1], records)
    assert shape(after) == shape(claude_events.load_states(tomorrow, tmp_path / "cold"))
    assert set(held) - set(after) == set()


def test_other_reducers_still_get_their_own_copy(tmp_path):
    path = tmp_path / "x.jsonl"
    add(path, [{"n": 1}])

    def read(**more):
        return providers._incremental_jsonl_reduce("own", path, dict, lambda s, r: s.setdefault("n", []).append(r["n"]), **more)

    for _ in range(2):
        read()["n"].append("mine")
    add(path, [{"n": 2}])
    read()["n"].append("mine")
    assert read() == {"n": [1, 2]}
    with pytest.raises(ValueError):
        read(shared=True, project=dict)


def _link(link: Path, target: Path):
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def _unlink(link: Path):
    link.rmdir() if os.name == "nt" else link.unlink()


def test_a_folder_link_pointed_elsewhere_gives_the_other_folders_events(tmp_path):
    for name, sid in (("one", SIDS[1]), ("two", SIDS[2])):
        add(tmp_path / name / TODAY, [ev(NOW - 5, "UserPromptSubmit", sid)])
    link = tmp_path / "link"
    for name, sid in (("one", SIDS[1]), ("two", SIDS[2]), ("one", SIDS[1])):
        _link(link, tmp_path / name)
        for _ in range(2):
            with providers._build_scope():
                assert list(load(link)) == [(sid, "")]
                assert providers._resolve_memoized(link / TODAY) == str((tmp_path / name / TODAY).resolve())
        _unlink(link)
