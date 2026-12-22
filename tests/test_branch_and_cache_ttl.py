"""The ``branch`` and ``cacheTtlSeconds`` row fields (synthetic files)."""

import json
from datetime import datetime, timezone

import pytest

from token_tracker import claude_provider, providers
from token_tracker.provider_policy import load_policies

CodexProvider = providers.CodexProvider


def _assistant(number, branch="main", model="claude-opus-5-6", usage=None, **creation):
    usage = dict(usage if usage is not None else {"input_tokens": 10, "output_tokens": 2})
    if creation:
        usage["cache_creation"] = {f"ephemeral_{key[1:]}_input_tokens": value for key, value in creation.items()}
    record = {"type": "assistant", "timestamp": f"2026-10-01T00:00:{number:02d}Z",
              "message": {"id": f"m{number}", "model": model, "usage": usage}}
    if branch is not None:
        record["gitBranch"] = branch
    return record


def _state(*records):
    state = claude_provider._new_transcript_state()
    for record in records:
        claude_provider._reduce_transcript(state, record)
    return state


@pytest.mark.parametrize("name", ["main", "feature/x", "user/ABC-12_fix.v2", "détaché", "b" * 120])
def test_branch_names_are_kept(name):
    assert providers.public_branch(name) == name


@pytest.mark.parametrize("name", [
    "HEAD", "", "b" * 121, "a b", "a\nb", "a\tb", "a\u00a0b", "a\u202eb", "a\u200bb", "a\u2028b", "a\u2029b",
    "a\x00b", "a\x7fb", "a\ud800b", "a\\b", "C:/x", "a~1", "a^", "a:b", "a?", "a*", "a[1]", None, 5,
])
def test_unsafe_or_detached_branch_names_are_rejected(name):
    assert providers.public_branch(name) is None


def test_missing_branch_keeps_and_head_or_invalid_clears():
    assert _state(_assistant(1, "feature/x"), _assistant(2, None))["branch"] == "feature/x"
    assert _state(_assistant(1, "feature/x"), _assistant(2, "HEAD"))["branch"] == ""
    assert _state(_assistant(1, "feature/x"), _assistant(2, "bad\u202ename"))["branch"] == ""
    assert _state(_assistant(1, None))["branch"] is None


@pytest.mark.parametrize("placeholder", [
    _assistant(2, "other", model="<synthetic>", usage={"input_tokens": 0, "output_tokens": 0}),
    _assistant(2, "other", model="<synthetic>", _1h=5),
    _assistant(2, "other", usage={"input_tokens": 0, "output_tokens": 0}),
    _assistant(2, "other", model="claude-haiku-5-5", usage={"input_tokens": 0, "output_tokens": 0}),
])
def test_placeholder_records_change_nothing(placeholder):
    before = _state(_assistant(1, "feature/x", _5m=50))
    after = _state(_assistant(1, "feature/x", _5m=50), placeholder)
    for key in ("usage", "usage_ts", "cache_ttl", "branch", "model"):
        assert after[key] == before[key], key


@pytest.mark.parametrize("creation,expected", [
    ({"_1h": 100, "_5m": 0}, 3600), ({"_5m": 100, "_1h": 0}, 300), ({"_5m": 4, "_1h": 4}, 3600),
    ({"_5m": 0, "_1h": 0}, None), ({}, None),
])
def test_cache_ttl_from_the_usage_record(creation, expected):
    assert _state(_assistant(1, **creation))["cache_ttl"] == expected


def test_a_request_without_a_cache_write_keeps_the_previous_ttl():
    assert _state(_assistant(1, _1h=9), _assistant(2))["cache_ttl"] == 3600
    assert _state(_assistant(1, _1h=9), _assistant(2, _5m=9))["cache_ttl"] == 300
    switched = _assistant(2)
    switched["message"]["model"] = "glm-5.4"
    assert _state(_assistant(1, _1h=9), switched)["cache_ttl"] is None  # a new model has no warm cache yet


def test_branch_is_remembered_across_a_rewrite_until_cleared():
    claude_provider.reset_memo()
    remember = claude_provider._remembered_identity
    assert remember("s:", "T", None, "feature/x")[2] == "feature/x"
    assert remember("s:", None, None, None) == ("T", None, "feature/x")
    assert remember("s:", None, None, "")[2] == ""
    assert remember("s:", None, None, None)[2] == ""
    claude_provider.reset_memo()


def test_transcript_row_carries_both_fields(tmp_path):
    path = tmp_path / "s.jsonl"
    path.write_text(json.dumps(_assistant(1, "feature/x", _1h=10)) + "\n", encoding="utf-8")
    row = claude_provider.public_row(claude_provider._fallback_row(path, "s", path.stat().st_mtime))
    assert row["branch"] == "feature/x" and row["cacheTtlSeconds"] == 3600
    path.write_text(json.dumps(_assistant(2, "HEAD")) + "\n", encoding="utf-8")
    row = claude_provider._fallback_row(path, "s", path.stat().st_mtime)
    assert row["branch"] is None and row["cacheTtlSeconds"] is None


def test_unmatched_claude_live_row_clears_both_fields(monkeypatch):
    monkeypatch.setattr(claude_provider, "_cached_rows", lambda: [])
    row = claude_provider.live_row({"key": "Claude:x"}, {"id": "x"})
    assert row["branch"] is None and row["cacheTtlSeconds"] is None


def _rollout(path, git):
    meta = {"id": "thread", "cwd": "/work/project", **({"git": git} if git is not None else {})}
    path.write_text(json.dumps({"type": "session_meta", "timestamp": datetime.now(timezone.utc).isoformat(),
                                "payload": meta}) + "\n", encoding="utf-8")
    return path


@pytest.mark.parametrize("git,expected", [
    ({"branch": "feature/x"}, {"branch": "feature/x"}),
    ({"branch": "HEAD"}, {"branch": None}),
    ({"commit_hash": "abc"}, {}),
    (None, {}),
])
def test_codex_row_omits_a_branch_that_was_not_read(tmp_path, git, expected):
    path = _rollout(tmp_path / "rollout.jsonl", git)
    row = CodexProvider._thread({"id": "thread", "path": str(path)})
    assert {key: value for key, value in row.items() if key == "branch"} == expected
    assert "cacheTtlSeconds" not in row


@pytest.mark.parametrize("git,expected", [({"branch": "feature/x"}, {"branch": "feature/x"}), (None, {})])
def test_codex_live_and_deferred_rows(tmp_path, git, expected):
    path = _rollout(tmp_path / "rollout.jsonl", git)
    snapshot = [{"name": "Codex", "chats": [{"id": "thread", "path": str(path), **expected}]}]
    providers._index_live_paths(snapshot)
    live = next(row for row in providers.live_state()["chats"] if row["key"] == "Codex:thread")
    deferred = providers._deferred_live_row("Codex:thread", providers._LIVE_INDEX["Codex:thread"], 0.0)
    for row in (live, deferred):
        assert {key: value for key, value in row.items() if key == "branch"} == expected


def test_server_search_matches_branch(monkeypatch):
    monkeypatch.setattr(providers, "POLICIES", load_policies({
        "TOKEN_TRACKER_CODEX_COLLECT": "true", "TOKEN_TRACKER_CODEX_SHOW": "true"}))
    snapshot = {"providers": [{"name": "Codex", "chats": [
        {"id": "a", "title": "one", "branch": "feature/needle"}, {"id": "b", "title": "two", "branch": None}]}]}
    result = providers.trim_chats(snapshot, query="needle")
    assert [chat["id"] for chat in result["providers"][0]["chats"]] == ["a"]
