"""Stamp-keyed caches on the live poll path: same answers as an uncached read, rereads on change."""
import json
import os
import sys
import time
from collections import OrderedDict
from pathlib import Path

from token_tracker import claude_identity, providers


def _age(path: Path, seconds: float = 60) -> None:
    past = time.time() - seconds
    os.utime(path, (past, past))


def _claude_tree(tmp_path, monkeypatch) -> Path:
    claude_home = tmp_path / "claude"
    projects = claude_home / "projects"
    for rel in ("p1/s1/subagents", ".hidden/s2/subagents", "p1/s3", "p1/.s4/subagents", "p2"):
        (projects / rel).mkdir(parents=True)
    (projects / "p1" / "s3" / "subagents").write_text("", encoding="utf-8")  # a file still matches the glob
    (projects / "loose.jsonl").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude_home))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    monkeypatch.setattr(providers, "_STRUCTURE_LISTINGS", {})
    return projects


def _count(stamp: str) -> int:
    return int(stamp.split(":", 1)[0])


def test_structure_stamp_matches_the_glob_it_replaces(tmp_path, monkeypatch):
    projects = _claude_tree(tmp_path, monkeypatch)
    expected = 1 + len([p for p in projects.iterdir() if p.is_dir()]) + len(list(projects.glob("*/*/subagents")))
    stamp = providers._structure_stamp(("Claude",))
    assert _count(stamp) == expected + 1  # claude-code-sessions root (missing) is still counted
    assert providers._structure_stamp(("Claude",)) == stamp


def test_structure_stamp_reuses_settled_listings_and_sees_new_subagent_folders(tmp_path, monkeypatch):
    projects = _claude_tree(tmp_path, monkeypatch)
    for path in [projects, *projects.rglob("*")]:
        _age(path)
    before = providers._structure_stamp(("Claude",))
    scans = []
    real_scandir = os.scandir
    monkeypatch.setattr(providers.os, "scandir", lambda path: scans.append(str(path)) or real_scandir(path))
    assert providers._structure_stamp(("Claude",)) == before
    assert scans == []  # nothing moved, so nothing is listed again
    (projects / "p2" / "s9" / "subagents").mkdir(parents=True)  # moves p2's mtime to now
    after = providers._structure_stamp(("Claude",))
    assert _count(after) == _count(before) + 1  # the new subagents folder
    assert str(projects / "p2") in scans


def test_structure_stamp_does_not_keep_a_listing_from_the_current_clock_tick(tmp_path, monkeypatch):
    projects = _claude_tree(tmp_path, monkeypatch)
    _age(projects)
    providers._structure_stamp(("Claude",))
    assert (str(projects), True) in providers._STRUCTURE_LISTINGS
    assert (str(projects / "p2"), True) not in providers._STRUCTURE_LISTINGS  # mtime is too new to trust
    stamp = os.stat(projects / "p2").st_mtime_ns
    (projects / "p2" / "s5" / "subagents").mkdir(parents=True)
    os.utime(projects / "p2", ns=(stamp, stamp))  # a second change inside the same tick keeps the stamp
    assert _count(providers._structure_stamp(("Claude",))) == len(list(projects.glob("*/*/subagents"))) + 5


def test_codex_day_subagents_must_be_a_folder(tmp_path, monkeypatch):
    codex_home = tmp_path / "codex"
    day = codex_home / "sessions" / "2026" / "09" / "13"
    day.mkdir(parents=True)
    (day / "subagents").write_text("", encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    monkeypatch.setattr(providers, "_STRUCTURE_LISTINGS", {})
    as_file = _count(providers._structure_stamp(("Codex",)))
    (day / "subagents").unlink()
    (day / "subagents").mkdir()
    assert _count(providers._structure_stamp(("Codex",))) == as_file + 1


def _config(path: Path, account="acct-a", padding="") -> None:
    path.write_text(json.dumps({"oauthAccount": {"accountUuid": account, "organizationUuid": "org-1",
                                                 "emailAddress": "a@example.com"},
                                "projects": {"x": padding}}), encoding="utf-8")


def _counting_reads(monkeypatch) -> list:
    reads = []
    real = claude_identity._read_passive_document
    monkeypatch.setattr(claude_identity, "_read_passive_document", lambda path: reads.append(path) or real(path))
    monkeypatch.setattr(claude_identity, "_ACCOUNT_DOC_CACHE", {})
    return reads


def test_account_document_is_parsed_once_while_its_stamp_holds(tmp_path, monkeypatch):
    config = tmp_path / ".claude.json"
    _config(config)
    _age(config)
    reads = _counting_reads(monkeypatch)
    assert claude_identity.read_passive_account(config) == ("acct-a", "org-1", "a@example.com")
    assert claude_identity.read_passive_account(config) == ("acct-a", "org-1", "a@example.com")
    assert len(reads) == 1
    _config(config, account="acct-b", padding="more")
    _age(config, 30)
    assert claude_identity.read_passive_account(config)[0] == "acct-b"
    assert len(reads) == 2
    assert "projects" not in claude_identity._ACCOUNT_DOC_CACHE[os.path.abspath(config)][1]


def test_account_document_written_this_tick_is_not_cached(tmp_path, monkeypatch):
    config = tmp_path / ".claude.json"
    _config(config)
    reads = _counting_reads(monkeypatch)
    claude_identity.read_passive_account(config)
    claude_identity.read_passive_account(config)
    assert len(reads) == 2
    assert claude_identity._ACCOUNT_DOC_CACHE == {}


def test_account_document_cache_hands_out_copies(tmp_path, monkeypatch):
    config = tmp_path / ".claude.json"
    _config(config)
    _age(config)
    _counting_reads(monkeypatch)
    first = claude_identity._read_account_document(config)
    first["oauthAccount"]["accountUuid"] = "tampered"
    assert claude_identity._read_account_document(config)["oauthAccount"]["accountUuid"] == "acct-a"


def test_account_document_cache_drops_a_vanished_file(tmp_path, monkeypatch):
    config = tmp_path / ".claude.json"
    _config(config)
    _age(config)
    reads = _counting_reads(monkeypatch)
    claude_identity.read_passive_account(config)
    config.unlink()
    assert claude_identity.read_passive_account(config) is None
    assert claude_identity._ACCOUNT_DOC_CACHE == {}
    assert len(reads) == 2


def test_structure_stamp_drops_a_deleted_subagents_folder(tmp_path, monkeypatch):
    projects = _claude_tree(tmp_path, monkeypatch)
    for path in [projects, *projects.rglob("*")]:
        _age(path)
    before = providers._structure_stamp(("Claude",))
    (projects / "p1" / "s1" / "subagents").rmdir()  # moves s1's mtime to now
    assert _count(providers._structure_stamp(("Claude",))) == _count(before) - 1


def test_structure_listing_is_not_reused_for_a_different_folder_with_the_same_mtime(tmp_path, monkeypatch):
    projects = _claude_tree(tmp_path, monkeypatch)
    for path in [projects, *projects.rglob("*")]:
        _age(path)
    before = providers._structure_stamp(("Claude",))
    old = os.stat(projects / "p2").st_mtime_ns
    (projects / "p2").rename(projects / "p2-old")
    (projects / "p2").mkdir()
    (projects / "p2" / "s7" / "subagents").mkdir(parents=True)
    for path in (projects / "p2", projects / "p2-old"):
        os.utime(path, ns=(old, old))  # a restore that keeps timestamps
    _age(projects, 120)  # differs from the first _age even when both land in one coarse clock tick
    assert _count(providers._structure_stamp(("Claude",))) == _count(before) + 1 + 1  # p2-old and s7/subagents


def test_account_document_cache_is_bypassed_when_the_config_becomes_a_link(tmp_path, monkeypatch):
    import pytest
    config = tmp_path / ".claude.json"
    _config(config)
    _age(config)
    reads = _counting_reads(monkeypatch)
    claude_identity.read_passive_account(config)
    target = tmp_path / "elsewhere.json"
    config.rename(target)
    try:
        config.symlink_to(target)
    except OSError:
        pytest.skip("creating symlinks needs extra privileges here")
    assert claude_identity._account_doc_stamp(config) is None
    claude_identity.read_passive_account(config)
    assert len(reads) == 2  # the guarded read ran again instead of the cache answering


def _link_directory(link: Path, target: Path) -> None:
    """A directory link: a junction on Windows (no privilege needed), a symlink elsewhere."""
    import pytest
    try:
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(target), str(link))
        else:
            link.symlink_to(target, target_is_directory=True)
    except OSError:
        pytest.skip("directory links are not available here")


def test_account_document_cache_is_bypassed_when_an_ancestor_becomes_a_link(tmp_path, monkeypatch):
    folder = tmp_path / "home" / "cfg"
    folder.mkdir(parents=True)
    config = folder / ".claude.json"
    _config(config)
    _age(config)
    reads = _counting_reads(monkeypatch)
    assert claude_identity.read_passive_account(config)[0] == "acct-a"
    (tmp_path / "home").rename(tmp_path / "home-old")
    _link_directory(tmp_path / "home", tmp_path / "home-old")
    assert claude_identity._account_doc_stamp(config) is None
    claude_identity.read_passive_account(config)
    assert len(reads) == 2  # the guarded read ran again instead of the cache answering


def test_listings_that_contain_links_are_not_reused(tmp_path, monkeypatch):
    projects = _claude_tree(tmp_path, monkeypatch)
    outside = tmp_path / "outside"
    outside.mkdir()
    _link_directory(projects / "p2" / "linked", outside)
    for path in (projects, projects / "p1", projects / "p2", projects / "p1" / "s1", projects / "p1" / "s3"):
        _age(path)
    before = providers._structure_stamp(("Claude",))
    assert (str(projects / "p2"), True) not in providers._STRUCTURE_LISTINGS
    assert (str(projects / "p1"), True) in providers._STRUCTURE_LISTINGS  # ordinary folders are still reused
    (outside / "subagents").mkdir()  # p2's own mtime does not move
    assert _count(providers._structure_stamp(("Claude",))) == _count(before) + 1


def test_structure_stamp_checks_each_directory_once(tmp_path, monkeypatch):
    projects = _claude_tree(tmp_path, monkeypatch)
    for path in [projects, *projects.rglob("*")]:
        _age(path)
    before = providers._structure_stamp(("Claude",))
    checks = []
    real_stat = os.stat
    monkeypatch.setattr(providers.os, "stat", lambda path, *args, **kwargs: checks.append(str(path)) or real_stat(path, *args, **kwargs))
    assert providers._structure_stamp(("Claude",)) == before
    found = [path for path in checks if path.startswith(str(projects))]
    assert len(found) == len(set(found)) > 5


def test_structure_stamp_sees_a_folder_made_while_it_was_being_taken(tmp_path, monkeypatch):
    projects = _claude_tree(tmp_path, monkeypatch)
    for path in [projects, *projects.rglob("*")]:
        _age(path)
    before = providers._structure_stamp(("Claude",))
    real_stat, made = os.stat, []

    def stat_then_change(path, *args, **kwargs):
        result = real_stat(path, *args, **kwargs)
        if str(path) == str(projects / "p2") and not made:
            made.append(True)
            (projects / "p2" / "s9" / "subagents").mkdir(parents=True)
        return result

    monkeypatch.setattr(providers.os, "stat", stat_then_change)
    providers._structure_stamp(("Claude",))
    assert made
    after = providers._structure_stamp(("Claude",))
    assert after != before and _count(after) == _count(before) + 1


def test_checkpoint_size_counts_every_object_once():
    def reference(value, seen):
        if id(value) in seen:
            return 0
        seen.add(id(value))
        size = sys.getsizeof(value)
        if isinstance(value, dict):
            size += sum(reference(key, seen) + reference(item, seen) for key, item in value.items())
        elif isinstance(value, (list, tuple, set, frozenset)):
            size += sum(reference(item, seen) for item in value)
        return size

    shared = ["shared" * 20, {"n": 10 ** 30}]
    state = {"a": shared, "b": (shared, frozenset({"x" * 50, 2.5})), ("k", 1): OrderedDict(z=shared, y=None), "c": {1, 2, 3}}
    state["loop"] = state
    assert providers._jsonl_object_size(state, set()) == reference(state, set())
