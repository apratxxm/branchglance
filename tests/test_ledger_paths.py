"""A log file whose path starts to point somewhere else in the middle of a pass."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from test_ledger_support import (  # noqa: F401  (ledger_guard is autouse)
    HOUR_START, append_jsonl, claude_file, claude_response, codex_count, codex_file, codex_meta,
    ledger_guard, make_roots, write_jsonl,
)

from token_tracker import ledger_ingest, ledger_store as store
from token_tracker.ledger import Ledger

ALL = {"Claude": True, "Codex": True}
UNFINISHED = ("verification_debt", "verify", "provisional", "ordered_tail_pending")


def link_folder(link: Path, target: Path) -> None:
    """A folder link that needs no admin rights: a junction on Windows."""
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def unlink_folder(link: Path) -> None:
    os.rmdir(link) if os.name == "nt" else link.unlink()


class Swapped:
    """One log reached through a linked folder that can be pointed at another folder."""

    def __init__(self, tmp_path, monkeypatch, extra=()):
        data, claude, codex = make_roots(tmp_path)
        self.now = [float(HOUR_START + 7200)]
        self.ledger = Ledger(data, claude_root=claude, codex_root=codex, clock=lambda: self.now[0])
        self.ingestor = self.ledger._ingestor
        self.first, self.second = tmp_path / "first", tmp_path / "second"
        for folder in (self.first, self.second):
            folder.mkdir()
        write_jsonl(self.first / "log.jsonl", [claude_response(10, "a", output=1)])
        write_jsonl(self.second / "log.jsonl", [claude_response(20, "b", output=1), claude_response(30, "c", output=1)])
        self.link = tmp_path / "linked"
        link_folder(self.link, self.first)
        self.path = self.link / "log.jsonl"
        self.files = [("Claude", self.path), *extra]
        monkeypatch.setattr(ledger_ingest, "discover", lambda *args: list(self.files))
        self.first_key = ledger_ingest.path_key(self.path)
        self.second_key = ledger_ingest.path_key(self.second / "log.jsonl")
        self.swaps = 0

    def swap(self, target=None):
        if self.swaps == 0 or target is not None:
            self.swaps += 1
            unlink_folder(self.link)
            link_folder(self.link, target or self.second)

    def run(self, compat=False, **kwargs):
        self.ingestor._conflict_streak = 3 if compat else 0
        return self.ledger.ingest(ALL, **kwargs)

    def rows(self, table="facts"):
        return sorted(map(repr, self.ledger.conn.execute(f"SELECT * FROM {table}")))

    def everything(self):
        return {table: self.rows(table) for table in ("facts", "sources", "gaps", "meta", "provisional_facts")}

    def cursor(self, key):
        return store.load_source(self.ledger.conn, "Claude", key)

    def requests(self):
        return self.ledger.conn.execute("SELECT COUNT(*) FROM facts").fetchone()[0]

    def meta(self, name):
        return store.meta_value(self.ledger.conn, name)

    def failures(self):
        return self.ledger.coverage()["readFailures"]


def at(world, monkeypatch, boundary, act):
    """Run act() once when the next pass reaches the boundary."""
    ingestor, fired = world.ingestor, []

    def once():
        if not fired:
            fired.append(boundary)
            act()

    def before(name, when=lambda count: True):
        real, count = getattr(ingestor, name), [0]

        def wrapped(*args, **kwargs):
            count[0] += 1
            if when(count[0]):
                once()
            return real(*args, **kwargs)
        monkeypatch.setattr(ingestor, name, wrapped)

    def after(name, when=lambda count: True):
        real, count = getattr(ingestor, name), [0]

        def wrapped(*args, **kwargs):
            result = real(*args, **kwargs)
            count[0] += 1
            if when(count[0]):
                once()
            return result
        monkeypatch.setattr(ingestor, name, wrapped)

    if boundary == "before the file":
        before("ingest_file")
    elif boundary == "after its stat":
        real_ingest, real_refresh, inside = ingestor.ingest_file, ingestor._refresh_pass_cursors, []

        def ingest(*args, **kwargs):
            inside.append(1)
            try:
                return real_ingest(*args, **kwargs)
            finally:
                inside.clear()

        def refresh(*args, **kwargs):
            if inside:
                once()
            return real_refresh(*args, **kwargs)
        monkeypatch.setattr(ingestor, "ingest_file", ingest)
        monkeypatch.setattr(ingestor, "_refresh_pass_cursors", refresh)
    elif boundary == "before its write":
        after("_plan")
    elif boundary == "after the files":
        after("ingest_file")
    elif boundary == "before pending":
        before("_pending")
    elif boundary == "before verifying":
        before("_verifying")
    elif boundary == "before the last check":
        after("_verifying", lambda count: count == 2)
    elif boundary == "before the fill":
        before("_fill")
    else:
        raise AssertionError(boundary)
    return fired


BEFORE_LAST_CHECK = ("before the file", "after its stat", "before its write", "after the files", "before pending",
                     "before verifying", "before the last check")


@pytest.mark.parametrize("grown", [False, True], ids=["idle", "grown"])
@pytest.mark.parametrize("compat", [False, True], ids=["normal", "compat"])
@pytest.mark.parametrize("boundary", BEFORE_LAST_CHECK)
def test_a_swapped_folder_never_mixes_two_logs(tmp_path, monkeypatch, boundary, compat, grown):
    if boundary == "before its write" and not grown:
        pytest.skip("an idle file has no plan and no write")
    world = Swapped(tmp_path, monkeypatch)
    world.run()
    assert world.requests() == 1
    if grown:
        append_jsonl(world.first / "log.jsonl", [claude_response(40, "d", output=1)])
    before, pending = world.everything(), world.meta("pendingBytes")
    with monkeypatch.context() as patch:
        fired = at(world, patch, boundary, world.swap)
        result = world.run(compat)
    assert fired
    if not compat:
        assert result.get("stopped") and result.get("retryAfterChange")
        assert world.meta("pendingBytes") == pending
        assert world.cursor(world.second_key) is None
        if not grown or BEFORE_LAST_CHECK.index(boundary) < 3:  # nothing from the grown log was written yet
            assert world.everything() == before
    else:
        assert not result.get("stopped")
    # Whatever the pass did, later ones read the second log once, and the first keeps only its own.
    for _ in range(4):
        world.now[0] += ledger_ingest.IDLE_VERIFY_SECONDS
        world.run()
    size = (world.second / "log.jsonl").stat().st_size
    assert world.cursor(world.second_key)["byte_offset"] == size
    assert world.requests() in ((3, 4) if grown else (3,))
    assert world.meta("pendingBytes") == "0"


@pytest.mark.parametrize("compat", [False, True], ids=["normal", "compat"])
@pytest.mark.parametrize("boundary", BEFORE_LAST_CHECK[3:6])
def test_a_folder_swapped_away_and_back_only_affects_the_pending_figures(tmp_path, monkeypatch, boundary, compat):
    world = Swapped(tmp_path, monkeypatch)
    world.run()
    before = world.everything()
    with monkeypatch.context() as patch:
        at(world, patch, boundary, world.swap)
        at(world, patch, "before the last check", lambda: world.swap(world.first))
        result = world.run(compat)
    assert world.swaps == 2 and not result.get("stopped")
    after = world.everything()
    assert {name: rows for name, rows in after.items() if name != "meta"} == {
        name: rows for name, rows in before.items() if name != "meta"}
    changed = {row.split("'")[1] for row in set(after["meta"]) ^ set(before["meta"])}
    assert changed <= {"pendingBytes", "verifyingBytes", "pendingBytes:Claude", "verifyingBytes:Claude"}
    world.run()
    assert world.everything() == before


def test_the_same_log_in_a_moved_folder_is_not_taken_as_unchanged(tmp_path, monkeypatch):
    """The stamp still matches here: only the path tells that this is another place."""
    world = Swapped(tmp_path, monkeypatch)
    world.run()
    before, info = world.everything(), ledger_ingest._file_stamp(world.path.stat())
    moved = tmp_path / "moved"

    def move():
        world.first.rename(moved)
        world.swap(moved)
    with monkeypatch.context() as patch:
        fired = at(world, patch, "before the file", move)
        result = world.run()
    assert fired and ledger_ingest._file_stamp(world.path.stat()) == info
    assert result.get("retryAfterChange") and world.everything() == before


def test_a_copy_with_equal_size_and_times_is_caught_without_file_ids(tmp_path, monkeypatch):
    """Some file systems report no device or file id."""
    monkeypatch.setattr(ledger_ingest, "_file_stamp", lambda info: [info.st_size, info.st_mtime_ns, 0, 0, 0])
    world = Swapped(tmp_path, monkeypatch)
    source, copy = world.first / "log.jsonl", world.second / "log.jsonl"
    copy.write_bytes(source.read_bytes().replace(b'"a"', b'"z"'))
    os.utime(copy, ns=(source.stat().st_atime_ns, source.stat().st_mtime_ns))
    world.run()
    before = world.everything()
    with monkeypatch.context() as patch:
        assert not at(world, patch, "before the file", world.swap)
        result = world.run()
    assert world.swaps == 1
    assert ledger_ingest._file_stamp(source.stat()) == ledger_ingest._file_stamp(copy.stat())
    assert result.get("retryAfterChange") and world.everything() == before


def fail_stat(monkeypatch, world, number):
    """The numbered stat of the log inside ingest_file fails once."""
    real_stat, real_ingest, state = Path.stat, world.ingestor.ingest_file, {"inside": False, "count": 0}

    def ingest(*args, **kwargs):
        state["inside"] = True
        try:
            return real_ingest(*args, **kwargs)
        finally:
            state["inside"] = False

    def failing(self, *args, **kwargs):
        if state["inside"] and self == world.path:
            state["count"] += 1
            if state["count"] == number:
                raise OSError("injected")
        return real_stat(self, *args, **kwargs)
    monkeypatch.setattr(world.ingestor, "ingest_file", ingest)
    monkeypatch.setattr(Path, "stat", failing)


@pytest.mark.parametrize("compat", [False, True], ids=["normal", "compat"])
@pytest.mark.parametrize("number", [1, 2])
def test_one_failed_stat_of_an_idle_log_is_counted_once(tmp_path, monkeypatch, number, compat):
    world = Swapped(tmp_path, monkeypatch)
    world.run()
    keys = {world.path: world.first_key}
    monkeypatch.setattr(ledger_ingest, "path_key", lambda path: keys[path])  # resolve() calls stat() itself
    world.ingestor._partial_verification[("Claude", world.first_key)] = {"position": 1}
    before = world.rows("sources")
    with monkeypatch.context() as patch:
        fail_stat(patch, world, number)
        result = world.run(compat)
    assert not result.get("stopped") and world.failures() == 1
    assert ("Claude", world.first_key) not in world.ingestor._partial_verification
    assert world.rows("sources") == before


def test_a_failed_path_lookup_after_a_failed_stat_still_counts(tmp_path, monkeypatch):
    world = Swapped(tmp_path, monkeypatch)
    world.run()
    failed = []

    def key(path):
        if world.ingestor._active_source is not None and not failed:
            failed.append(path)
            raise OSError("injected")
        return world.first_key
    monkeypatch.setattr(ledger_ingest, "path_key", key)
    with monkeypatch.context() as patch:
        fail_stat(patch, world, 1)
        result = world.run()
    assert failed and not result.get("stopped") and world.failures() == 1


@pytest.mark.parametrize("compat", [False, True], ids=["normal", "compat"])
def test_a_log_moved_to_a_folder_without_it(tmp_path, monkeypatch, compat):
    world = Swapped(tmp_path, monkeypatch)
    world.run()
    before = world.everything()
    empty = tmp_path / "empty"
    empty.mkdir()
    with monkeypatch.context() as patch:
        at(world, patch, "before the file", lambda: world.swap(empty))
        result = world.run(compat)
    if compat:
        assert not result.get("stopped") and world.failures() == 1
    else:
        assert result.get("retryAfterChange") and world.everything() == before


def test_lines_added_between_the_two_stats_are_read_once_by_the_next_pass(tmp_path, monkeypatch):
    world = Swapped(tmp_path, monkeypatch)
    world.run()
    with monkeypatch.context() as patch:
        fired = at(world, patch, "after its stat",
                   lambda: append_jsonl(world.first / "log.jsonl", [claude_response(40, "d", output=1)]))
        assert not world.run().get("stopped")
    assert fired and world.requests() == 1
    for _ in range(3):
        world.now[0] += ledger_ingest.IDLE_VERIFY_SECONDS  # a grown log is verified once it is quiet
        world.run()
    assert world.requests() == 2


def test_another_writer_during_the_stat_of_an_idle_log_stops_the_pass(tmp_path, monkeypatch):
    world = Swapped(tmp_path, monkeypatch)
    world.run()
    other = store.connect(world.ledger.db_path)

    def write():
        with store.transaction(other):
            store.purge_provider(other, "Claude")
    try:
        with monkeypatch.context() as patch:
            fired = at(world, patch, "after its stat", write)
            result = world.run()
    finally:
        other.close()
    assert fired and result.get("retryAfterChange") and world.requests() == 0
    world.run()
    assert world.requests() == 1


def count_lookups(monkeypatch):
    calls, real = {}, ledger_ingest.path_key

    def key(path):
        calls[path] = calls.get(path, 0) + 1
        return real(path)
    monkeypatch.setattr(ledger_ingest, "path_key", key)
    return calls


@pytest.mark.parametrize("why", ["no cursor", "blocked", *UNFINISHED])
def test_only_a_finished_log_skips_the_lookups_around_its_cursor(tmp_path, monkeypatch, why):
    world = Swapped(tmp_path, monkeypatch)
    world.run()
    cursor = world.cursor(world.first_key)
    if why in UNFINISHED:
        cursor["state"][why] = {"open": True}
    identity = ("Claude", world.first_key)
    ingestor = world.ingestor
    monkeypatch.setattr(ingestor, "_pass_cursors", {} if why == "no cursor" else {identity: cursor})
    monkeypatch.setattr(ingestor, "_pass_version", world.ledger.conn.execute("PRAGMA data_version").fetchone()[0])
    monkeypatch.setattr(ingestor, "_pass_paths", {str(world.path): world.first_key})
    monkeypatch.setattr(ingestor, "_plan", lambda *args: (_ for _ in ()).throw(ledger_ingest._PassStopped))
    monkeypatch.setattr(ingestor, "_defer_ordered_source", lambda *args: 0)
    calls = count_lookups(monkeypatch)
    if why == "blocked":
        ingestor.ingest_file("Claude", world.path, None, None, block_events=True)
    else:
        with pytest.raises(ledger_ingest._PassStopped):
            ingestor.ingest_file("Claude", world.path, None, None)
    assert calls == {world.path: 2}


def test_lookups_per_file_in_one_pass(tmp_path, monkeypatch):
    data, claude, codex = make_roots(tmp_path)
    ledger = Ledger(data, claude_root=claude, codex_root=codex, clock=lambda: float(HOUR_START + 7200))
    idle, growing, rollout = claude_file(claude, "idle"), claude_file(claude, "growing"), codex_file(codex, "T1")
    write_jsonl(idle, [claude_response(10, "a", output=1)])
    write_jsonl(growing, [claude_response(20, "b", output=1)])
    write_jsonl(rollout, codex_meta("T1", 1) + [codex_count(2, input_tokens=10, output_tokens=0)])
    for _ in range(3):
        ledger.ingest(ALL)
    calls = count_lookups(monkeypatch)
    ledger.ingest(ALL)
    assert calls == {idle: 2, growing: 2, rollout: 2}  # once to remember, once at the last check
    append_jsonl(growing, [claude_response(30, "c", output=1)])
    calls.clear()
    ledger.ingest(ALL)
    # Also before its cursor is used and before the write.
    assert calls[idle] == calls[rollout] == 2 and calls[growing] >= 4


@pytest.mark.parametrize("compat, boundary", [(False, "after the files"), (True, "before pending"),
                                              (True, "after the files")])
def test_a_log_skipped_for_budget_is_still_checked(tmp_path, monkeypatch, compat, boundary):
    data_first = tmp_path / "other.jsonl"
    write_jsonl(data_first, [claude_response(5, "first", output=1)])
    world = Swapped(tmp_path, monkeypatch)
    world.run()
    world.files.insert(0, ("Claude", data_first))
    pending = world.meta("pendingBytes")
    with monkeypatch.context() as patch:
        at(world, patch, boundary, world.swap)
        result = world.run(compat, budget_bytes=1)
    assert world.swaps == 1
    if compat:
        assert not result.get("stopped")
    else:
        assert result.get("retryAfterChange") and world.meta("pendingBytes") == pending
        assert world.cursor(world.second_key) is None


def swap_before_lookup(world, monkeypatch, number):
    """Point the link at the other folder right before the pass looks up its n-th path."""
    real, count = ledger_ingest.path_key, [0]

    def key(path):
        count[0] += 1
        if count[0] == number:
            world.swap()
        return real(path)
    monkeypatch.setattr(ledger_ingest, "path_key", key)


def stored_under(world, key):
    return {row[0] for row in world.ledger.conn.execute("SELECT fact_key FROM source_facts WHERE source_key=?", (key,))}


@pytest.mark.parametrize("case", ["one log", "between two logs", "overdue, other log known"])
def test_a_path_that_moves_before_any_lookup_never_fails_a_compat_pass(tmp_path, monkeypatch, case):
    swapped = 0
    for number in range(1, 200):
        folder = tmp_path / str(number)
        folder.mkdir()
        world = Swapped(folder, monkeypatch)
        early, late = folder / "early.jsonl", folder / "late.jsonl"
        if case == "overdue, other log known":
            world.files.append(("Claude", world.second / "log.jsonl"))
        elif case == "between two logs":
            write_jsonl(early, [claude_response(5, "early", output=1)])
            write_jsonl(late, [claude_response(50, "late", output=1)])
            world.files[:] = [("Claude", early), ("Claude", world.path), ("Claude", late)]
        world.run()
        own = stored_under(world, world.first_key)
        assert len(own) == 1
        if case == "overdue, other log known":
            append_jsonl(world.first / "log.jsonl", [claude_response(40, "d", output=1)])
            world.run()
            assert world.cursor(world.first_key)["state"].get("verification_debt")
            world.now[0] += ledger_ingest.IDLE_VERIFY_SECONDS
        elif case == "between two logs":
            for path in (early, late):
                append_jsonl(path, [claude_response(60, f"{path.stem} 2", output=1)])
            world.now[0] += ledger_ingest.IDLE_VERIFY_SECONDS
        with monkeypatch.context() as patch:
            swap_before_lookup(world, patch, number)
            result = world.run(compat=True)
        assert not result.get("stopped") and world.failures() == 0, number
        if case == "between two logs":  # the logs around the moved one were still visited
            for path in (early, late):
                cursor = world.cursor(ledger_ingest.path_key(path))
                assert (cursor["state"].get("verification_debt")
                        or cursor["byte_offset"] == path.stat().st_size), (number, path.stem)
        fired = world.swaps
        for _ in range(4):
            first, second = (stored_under(world, key) for key in (world.first_key, world.second_key))
            assert own <= first and len(first) <= 2 and len(second) in (0, 2) and not first & second, number
            world.now[0] += ledger_ingest.IDLE_VERIFY_SECONDS
            world.run()
        if fired:
            swapped += 1
            cursor = world.cursor(world.second_key)
            assert cursor["byte_offset"] == (world.second / "log.jsonl").stat().st_size, number
            assert len(stored_under(world, world.second_key)) == 2, number
        assert world.meta("pendingBytes") == "0", number
        world.ledger.conn.close()
        if not fired:
            break
    assert not fired and swapped >= 5


@pytest.mark.parametrize("earlier", [False, True], ids=["later log", "earlier and later log"])
def test_a_moved_codex_path_keeps_its_threads_order(tmp_path, monkeypatch, earlier):
    world = Swapped(tmp_path, monkeypatch)
    write_jsonl(world.first / "log.jsonl", codex_meta("A", 1) + [codex_count(2, input_tokens=7, output_tokens=0)])
    write_jsonl(world.second / "log.jsonl", codex_meta("T", 10) + [
        codex_count(11, input_tokens=10, output_tokens=0), codex_count(12, input_tokens=20, output_tokens=0)])
    before, after = tmp_path / "before.jsonl", tmp_path / "after.jsonl"
    world.files[:] = [("Codex", world.path)]
    if earlier:
        write_jsonl(before, codex_meta("T", 3) + [codex_count(4, input_tokens=5, output_tokens=0)])
        world.files.insert(0, ("Codex", before))
    world.run()
    if earlier:
        append_jsonl(before, [codex_count(5, input_tokens=8, output_tokens=0)])
        world.run()
    write_jsonl(after, codex_meta("T", 20) + [codex_count(21, input_tokens=30, output_tokens=0, last={
        "input_tokens": 10, "cached_input_tokens": 0, "output_tokens": 0, "reasoning_output_tokens": 0,
        "total_tokens": 10})])
    world.files.append(("Codex", after))
    keys = [world.second_key, ledger_ingest.path_key(after)]
    with monkeypatch.context() as patch:
        real = world.ingestor._refresh_pass_cursors

        def refresh(*args, **kwargs):  # first reached after the ordering, before a log is visited
            world.swap()
            return real(*args, **kwargs)
        patch.setattr(world.ingestor, "_refresh_pass_cursors", refresh)
        assert not world.run(compat=True).get("stopped")
    assert world.swaps == 1
    assert not any(stored_under(world, key) for key in keys)
    for _ in range(5):
        world.now[0] += ledger_ingest.IDLE_VERIFY_SECONDS
        world.run()
    total = "SELECT SUM(input_total) FROM facts WHERE provider='Codex' AND thread_id=?"
    assert world.ledger.conn.execute(total, ("T",)).fetchone()[0] == 30
    assert world.ledger.conn.execute(total, ("A",)).fetchone()[0] == 7
    assert not world.rows("gaps") and world.meta("pendingBytes") == "0"


def test_two_paths_to_one_log_are_read_once(tmp_path, monkeypatch):
    world = Swapped(tmp_path, monkeypatch)
    world.files.append(("Claude", world.first / "log.jsonl"))
    world.run()
    append_jsonl(world.first / "log.jsonl", [claude_response(40, "d", output=1)])
    for _ in range(3):
        assert not world.run().get("stopped")
        world.now[0] += ledger_ingest.IDLE_VERIFY_SECONDS
    assert world.requests() == 2 and len(world.rows("sources")) == 1


def forget_fill(world):
    with store.transaction(world.ledger.conn) as conn:
        conn.execute("DELETE FROM meta WHERE key LIKE 'fill%'")
        conn.execute("UPDATE facts SET break_reload=NULL, reasoning_output=NULL")


def fill_keys(world):
    return [row[0] for row in world.ledger.conn.execute("SELECT key FROM meta WHERE key LIKE 'fill%'")]


@pytest.mark.parametrize("covered", [False, True], ids=["to fill", "covered"])
def test_a_folder_swapped_before_the_fill(tmp_path, monkeypatch, covered):
    world = Swapped(tmp_path, monkeypatch)
    world.run()
    world.run()
    if not covered:
        forget_fill(world)
    before = world.everything()
    with monkeypatch.context() as patch:
        fired = at(world, patch, "before the fill", world.swap)
        world.run()
    assert fired and world.everything() == before


@pytest.mark.parametrize("compat", [False, True], ids=["normal", "compat"])
def test_a_folder_swapped_between_two_fill_steps(tmp_path, monkeypatch, compat):
    world = Swapped(tmp_path, monkeypatch)
    append_jsonl(world.first / "log.jsonl", [claude_response(40, "d", output=1)])
    world.run()
    forget_fill(world)
    monkeypatch.setattr(ledger_ingest, "_FILL_STEP", 64)
    steps = []
    real = world.ingestor._fill_step

    def step(*args):
        real(*args)
        steps.append(args[0])
        world.swap()
    monkeypatch.setattr(world.ingestor, "_fill_step", step)
    world.run(compat)
    assert steps == [world.first_key]
    assert all(world.first_key in name for name in fill_keys(world))


def test_the_fill_checks_the_path_right_before_it_opens_the_log(tmp_path, monkeypatch):
    world = Swapped(tmp_path, monkeypatch)
    world.run()
    forget_fill(world)
    before = world.everything()
    # Equal stamps, so only the path can tell the two logs apart.
    monkeypatch.setattr(ledger_ingest, "_file_stamp", lambda info: json.loads(json.dumps(
        world.cursor(world.first_key)["state"]["file_stamp"])))
    with monkeypatch.context() as patch:
        at(world, patch, "before the fill", world.swap)
        result = world.run()
    assert world.swaps == 1 and result.get("retryAfterChange") and world.everything() == before


def test_a_log_too_old_to_fill_costs_no_extra_lookup(tmp_path, monkeypatch):
    world = Swapped(tmp_path, monkeypatch)
    world.run()
    forget_fill(world)
    world.now[0] += (ledger_ingest._FILL_DAYS + 40000) * 86400
    calls = count_lookups(monkeypatch)
    world.run()
    assert calls == {world.path: 2} and not fill_keys(world)
