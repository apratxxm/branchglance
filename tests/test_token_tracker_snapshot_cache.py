from __future__ import annotations

import threading
import time
import json
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import pytest

from token_tracker import server


HANG_SECONDS = 30  # only ends a test that is stuck; nothing is measured against it


def _wait_idle(cache: server.SnapshotCache) -> None:
    with cache.condition:
        assert cache.condition.wait_for(lambda: not cache.building, timeout=HANG_SECONDS)


def test_timed_out_requests_do_not_replace_blocked_builder(monkeypatch):
    cache = server.SnapshotCache()
    cache.REQUEST_TIMEOUT_SECONDS = 0.05
    started, release = threading.Event(), threading.Event()
    calls = []

    def build():
        calls.append(1)
        started.set()
        release.wait(HANG_SECONDS)
        return {"providers": []}

    monkeypatch.setattr(server, "build_snapshot", build)
    try:
        assert cache.get() is None
        assert started.wait(HANG_SECONDS)
        assert cache.get() is None
        assert calls == [1]
        assert cache.building
    finally:
        release.set()
        _wait_idle(cache)


def test_publication_error_releases_waiters(monkeypatch):
    cache = server.SnapshotCache()
    monkeypatch.setattr(server, "build_snapshot", lambda: {"providers": []})
    monkeypatch.setattr(server, "_record_insights_peaks", lambda value: (_ for _ in ()).throw(ValueError("publication")))
    with pytest.raises(ValueError, match="publication"):
        cache.get()
    assert not cache.building
    assert cache.last_failure_category == "invalid_snapshot"


def test_superseded_builder_cannot_replace_newer_snapshot(monkeypatch):
    cache = server.SnapshotCache()
    cache.REQUEST_TIMEOUT_SECONDS = 0.05
    started, release = threading.Event(), threading.Event()
    def build():
        started.set()
        release.wait(HANG_SECONDS)
        return {"providers": [], "marker": "old"}
    monkeypatch.setattr(server, "build_snapshot", build)
    assert cache.get() is None
    assert started.wait(HANG_SECONDS)
    cache.value = {"providers": [], "marker": "new"}
    release.set()
    _wait_idle(cache)
    assert cache.value["marker"] == "new"


def test_superseded_build_never_records_peaks(monkeypatch):
    cache = server.SnapshotCache()
    started, release = threading.Event(), threading.Event()
    peaks = []
    def build():
        started.set()
        release.wait(HANG_SECONDS)
        return {"providers": [], "marker": "old"}
    monkeypatch.setattr(server, "build_snapshot", build)
    monkeypatch.setattr(server, "_record_insights_peaks", lambda value: peaks.append(value["marker"]))
    cache.get_background()
    assert started.wait(HANG_SECONDS)
    cache.value = {"providers": [], "marker": "new"}
    release.set()
    _wait_idle(cache)
    assert peaks == []


def test_epoch_change_waits_for_guarded_durable_commit(tmp_path, monkeypatch):
    cache = server.SnapshotCache(persist_path=tmp_path / "snapshot.json", compatibility="test")
    cache._restore_pending = False
    original_key = cache._ensure_persistence_key()
    entered, release, changed = threading.Event(), threading.Event(), threading.Event()
    disk = cache.persist_path
    monkeypatch.setattr(server, "build_snapshot", lambda: {"providers": [], "marker": "old"})
    monkeypatch.setattr(server, "_record_insights_peaks", lambda value: None)
    monkeypatch.setattr(cache, "_persistable", lambda value: True)
    def write(_snapshot, _generation, _built_at):
        entered.set()
        assert release.wait(HANG_SECONDS)
        disk.write_text("old", encoding="utf-8")
    monkeypatch.setattr(cache, "_write_persisted", write)
    cache.get_background()
    assert entered.wait(HANG_SECONDS)
    def change():
        cache.value = {"providers": [], "marker": "new"}
        changed.set()
    thread = threading.Thread(target=change)
    thread.start()
    try:
        assert not changed.wait(.05)
    finally:
        release.set()
    thread.join(HANG_SECONDS)
    _wait_idle(cache)
    assert changed.is_set() and cache.value["marker"] == "new"
    assert disk.exists()
    assert cache._read_persistence_key() != original_key


def test_rotated_epoch_rejects_old_authenticated_snapshot_on_restart(tmp_path, monkeypatch):
    path = tmp_path / "snapshot.json"
    cache = server.SnapshotCache(persist_path=path, compatibility="test")
    stamp = datetime.now(timezone.utc).isoformat()
    old = {"generatedAt": stamp, "enabledProviders": ["Codex"], "providers": [
        {"name": "Codex", "connected": True, "chats": []}]}
    monkeypatch.setattr(server.SnapshotCache, "_shown_provider_names", staticmethod(lambda: {"Codex"}))
    cache._write_persisted(old, 1, stamp)
    assert path.exists()
    cache.value = {"providers": [], "marker": "new"}
    assert path.exists(), "correctness cannot rely on deleting the old record"
    restored = server.SnapshotCache(persist_path=path, compatibility="test")
    restored._ensure_restored()
    assert restored.value is None


def test_host_overlay_is_not_persisted_or_restored(tmp_path, monkeypatch):
    path = tmp_path / "snapshot.json"
    stamp = datetime.now(timezone.utc).isoformat()
    cache = server.SnapshotCache(persist_path=path, compatibility="test")
    monkeypatch.setattr(server.SnapshotCache, "_shown_provider_names", staticmethod(lambda: {"Codex"}))
    value = {"generatedAt": stamp, "enabledProviders": ["Codex"], "providers": [
        {"name": "Codex", "connected": True, "chats": [{"id": "child"}]}],
        "graph": {"revision": 500, "edges": {}}, "hostEdges": {"Codex:child": "Codex:parent"},
        "hostOverlay": {"instance": "test", "generation": 1, "seq": 1, "edges": {"Codex:child": "Codex:parent"}, "titles": {"Codex:child": "Override"}}}
    cache._write_persisted(value, 1, stamp)
    envelope = json.loads(path.read_text(encoding="utf-8"))
    assert "hostEdges" not in envelope["snapshot"]
    assert "hostOverlay" not in envelope["snapshot"]
    envelope["snapshot"]["hostEdges"] = value["hostEdges"]
    envelope["snapshot"]["hostOverlay"] = value["hostOverlay"]
    envelope["snapshot"]["graph"]["edges"] = {"Codex:child": "Codex:parent"}
    envelope["snapshot"]["graph"]["edgeSources"] = {"Codex:child": "t3-host"}
    envelope["snapshot"]["providers"][0]["chats"][0]["parentKey"] = "Codex:parent"
    envelope["mac"] = cache._snapshot_mac(envelope, cache._read_persistence_key())
    path.write_text(json.dumps(envelope), encoding="utf-8")
    restored = server.SnapshotCache(persist_path=path, compatibility="test")
    restored._ensure_restored()
    assert "hostEdges" not in restored._value
    assert "hostOverlay" not in restored._value
    assert restored._value["graph"]["revision"] == -1
    assert restored._value["graph"]["edges"]["Codex:child"] is None
    assert restored._value["providers"][0]["chats"][0]["parentKey"] is None


def test_prior_title_source_snapshot_schema_is_not_restored(tmp_path, monkeypatch):
    path = tmp_path / "snapshot.json"
    stamp = datetime.now(timezone.utc).isoformat()
    cache = server.SnapshotCache(persist_path=path, compatibility="test")
    monkeypatch.setattr(server.SnapshotCache, "_shown_provider_names", staticmethod(lambda: {"Codex"}))
    value = {"generatedAt": stamp, "enabledProviders": ["Codex"], "providers": [
        {"name": "Codex", "connected": True, "chats": [{"id": "a", "title": "Old override"}]}]}
    cache._write_persisted(value, 1, stamp)
    envelope = json.loads(path.read_text(encoding="utf-8"))
    envelope["schemaVersion"] = 1
    envelope["mac"] = cache._snapshot_mac(envelope, cache._read_persistence_key())
    path.write_text(json.dumps(envelope), encoding="utf-8")
    restored = server.SnapshotCache(persist_path=path, compatibility="test")
    restored._ensure_restored()
    assert restored._value is None


def test_restore_and_epoch_change_are_serialized(tmp_path, monkeypatch):
    path = tmp_path / "snapshot.json"
    stamp = datetime.now(timezone.utc).isoformat()
    old = {"generatedAt": stamp, "enabledProviders": ["Codex"], "providers": [
        {"name": "Codex", "connected": True, "chats": []}]}
    monkeypatch.setattr(server.SnapshotCache, "_shown_provider_names", staticmethod(lambda: {"Codex"}))
    server.SnapshotCache(persist_path=path, compatibility="test")._write_persisted(old, 1, stamp)
    cache = server.SnapshotCache(persist_path=path, compatibility="test")
    read_key = cache._read_persistence_key
    entered, release, changed = threading.Event(), threading.Event(), threading.Event()

    def paused_read():
        entered.set()
        assert release.wait(HANG_SECONDS)
        return read_key()

    monkeypatch.setattr(cache, "_read_persistence_key", paused_read)
    restore = threading.Thread(target=cache._ensure_restored)
    restore.start()
    assert entered.wait(HANG_SECONDS)

    def change():
        cache.value = {"providers": [], "marker": "new"}
        changed.set()

    setter = threading.Thread(target=change)
    setter.start()
    try:
        assert not changed.wait(.05)
    finally:
        release.set()
        restore.join(HANG_SECONDS)
        setter.join(HANG_SECONDS)
    assert changed.is_set()
    assert cache.value["marker"] == "new"


def test_timeout_returns_stale_snapshot_and_disables_restored_actions(monkeypatch):
    cache = server.SnapshotCache(ttl=0)
    cache.REQUEST_TIMEOUT_SECONDS = 0.05
    cache.value = {"providers": [{"name": "Codex", "chats": [{"id": "x", "status": "running"}]}]}
    started, release = threading.Event(), threading.Event()
    def build():
        started.set()
        release.wait(HANG_SECONDS)
        return {"providers": []}
    monkeypatch.setattr(server, "build_snapshot", build)
    try:
        result = cache.get(force=True)
        assert started.wait(HANG_SECONDS)
        assert result["snapshotCache"]["stale"] is True
        assert result["snapshotCache"]["staleReason"] == "request_timeout"
        assert result["snapshotCache"]["identityGeneration"] is None
        assert result["providers"][0]["chats"][0]["status"] == "unknown"
    finally:
        release.set()
        _wait_idle(cache)


def test_blocked_publication_does_not_hold_request_lock(monkeypatch):
    cache = server.SnapshotCache()
    cache.REQUEST_TIMEOUT_SECONDS = 0.05
    started, release = threading.Event(), threading.Event()
    monkeypatch.setattr(server, "build_snapshot", lambda: {"providers": []})
    def block(_value):
        started.set()
        release.wait(HANG_SECONDS)
    monkeypatch.setattr(server, "_record_insights_peaks", block)
    try:
        assert cache.get() is None
        assert started.wait(HANG_SECONDS)
        assert cache.get() is None
        assert cache.building
    finally:
        release.set()
        _wait_idle(cache)


def test_concurrent_forced_builds_publish_one_generation(monkeypatch):
    cache = server.SnapshotCache()
    started, release = threading.Event(), threading.Event()
    calls = []

    def build():
        calls.append(1)
        started.set()
        assert release.wait(HANG_SECONDS)
        return {"generatedAt": "provider-time", "nested": {"items": [1]}}

    monkeypatch.setattr(server, "build_snapshot", build)
    results, errors = [], []
    waiter_count = 4
    waiting = threading.Event()
    waiting_count = 0
    waiting_lock = threading.Lock()
    original_wait = cache.condition.wait

    def observed_wait(timeout=None):
        nonlocal waiting_count
        with waiting_lock:
            waiting_count += 1
            if waiting_count == waiter_count + 1:
                waiting.set()
        return original_wait(timeout)

    cache.condition.wait = observed_wait

    def get_forced():
        try:
            results.append(cache.get(force=True))
        except Exception as exc:  # make worker-thread failures visible
            errors.append(exc)

    first = threading.Thread(target=get_forced)
    waiters = [threading.Thread(target=get_forced) for _ in range(waiter_count)]
    first.start()
    assert started.wait(HANG_SECONDS)
    for waiter in waiters:
        waiter.start()
    assert waiting.wait(HANG_SECONDS)
    release.set()
    first.join(HANG_SECONDS)
    for waiter in waiters:
        waiter.join(HANG_SECONDS)

    assert not first.is_alive() and all(not waiter.is_alive() for waiter in waiters)
    assert errors == []
    assert calls == [1]
    assert len(results) == 5
    assert {item["snapshotCache"]["generation"] for item in results} == {1}
    assert {item["generatedAt"] for item in results} == {"provider-time"}


def test_background_failure_keeps_last_good_generation_and_marks_stale(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(server.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(server, "build_snapshot", lambda: {"nested": {"value": 1}})
    cache = server.SnapshotCache(ttl=10)
    original = cache.get()
    original_built_at = original["snapshotCache"]["builtAt"]
    clock[0] = 111.0
    failure_calls = []

    def fail():
        failure_calls.append(1)
        raise OSError("private path and provider details")

    monkeypatch.setattr(server, "build_snapshot", fail)
    cache.get(force=True, background=True)
    _wait_idle(cache)
    failed = cache.get(background=True)

    assert failed["nested"] == {"value": 1}
    assert datetime.fromisoformat(failed["snapshotCache"]["lastFailureAt"]).tzinfo is not None
    assert failed["snapshotCache"] == {
        "generation": 1,
        "builtAt": original_built_at,
        "ageSeconds": 11.0,
        "building": False,
        "stale": True,
        "lastFailureAt": failed["snapshotCache"]["lastFailureAt"],
        "lastFailureCategory": "io_error",
        "identityGeneration": None,
    }
    assert "private path" not in repr(failed)
    assert cache.generation == 1 and cache.at == 100.0

    # Automatic stale reads during the retry window do not start another build.
    cache.get(background=True)
    assert failure_calls == [1]
    assert cache.generation == 1


def test_repeated_forced_background_refreshes_respect_retry_cooldown(monkeypatch):
    clock = [200.0]
    monkeypatch.setattr(server.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(server, "build_snapshot", lambda: {"generationData": "first"})
    cache = server.SnapshotCache(ttl=5)
    initial = cache.get()
    clock[0] = 206.0
    failure_calls = []

    def fail_once():
        failure_calls.append(1)
        raise RuntimeError("private provider detail")

    monkeypatch.setattr(server, "build_snapshot", fail_once)
    first_stale = cache.get(force=True, background=True)
    _wait_idle(cache)
    second_stale = cache.get(force=True, background=True)
    clock[0] = 208.0
    third_stale = cache.get(force=True, background=True)

    assert failure_calls == [1]
    for result in (first_stale, second_stale, third_stale):
        assert result["generationData"] == "first"
        assert result["snapshotCache"]["generation"] == initial["snapshotCache"]["generation"]
        assert result["snapshotCache"]["builtAt"] == initial["snapshotCache"]["builtAt"]
        assert result["snapshotCache"]["stale"] is True
    assert third_stale["snapshotCache"]["ageSeconds"] == 8.0

    clock[0] = 211.0  # five seconds after the failed attempt
    monkeypatch.setattr(server, "build_snapshot", lambda: {"generationData": "recovered"})
    cache.get(force=True, background=True)
    _wait_idle(cache)
    recovered = cache.get(background=True)
    assert recovered["generationData"] == "recovered"
    assert recovered["snapshotCache"]["generation"] == 2
    assert recovered["snapshotCache"]["stale"] is False
    assert recovered["snapshotCache"]["lastFailureCategory"] is None


def test_cold_failure_raises_and_recovery_clears_failure(monkeypatch):
    cache = server.SnapshotCache()
    failure_calls = []

    def fail():
        failure_calls.append(1)
        raise RuntimeError("private provider detail")

    monkeypatch.setattr(server, "build_snapshot", fail)
    with pytest.raises(RuntimeError, match="private provider detail"):
        cache.get()
    assert cache.value is None
    assert cache.building is False
    assert cache.last_failure_category == "build_failed"
    with pytest.raises(RuntimeError, match="private provider detail"):
        cache.get(force=True, background=True)
    assert failure_calls == [1]
    with pytest.raises(RuntimeError, match="private provider detail"):
        cache.get()

    monkeypatch.setattr(server, "build_snapshot", lambda: {"generatedAt": "provider-time"})
    recovered = cache.get(force=True)
    assert recovered["snapshotCache"]["generation"] == 1
    assert recovered["snapshotCache"]["stale"] is False
    assert recovered["snapshotCache"]["lastFailureAt"] is None
    assert recovered["snapshotCache"]["lastFailureCategory"] is None
    assert recovered["generatedAt"] == "provider-time"


def test_background_thread_start_failure_is_stale_and_cooldown_limited(monkeypatch):
    monkeypatch.setattr(server, "build_snapshot", lambda: {"nested": {"value": 1}})
    cache = server.SnapshotCache()
    good = cache.get()
    clock = [cache.at + cache.ttl + 1]
    monkeypatch.setattr(server.time, "monotonic", lambda: clock[0])
    thread_class = threading.Thread

    class FailedThread:
        def __init__(self, **_kwargs):
            pass

        def start(self):
            raise RuntimeError("private thread start detail")

    monkeypatch.setattr(server.threading, "Thread", FailedThread)
    stale = cache.get(background=True, force=True)
    assert stale["nested"] == good["nested"]
    assert stale["snapshotCache"]["generation"] == good["snapshotCache"]["generation"]
    assert stale["snapshotCache"]["building"] is False
    assert stale["snapshotCache"]["stale"] is True
    assert stale["snapshotCache"]["lastFailureCategory"] == "worker_start_failed"
    assert "private thread start detail" not in repr(stale)

    cache.get(background=True)
    assert cache.generation == 1
    clock[0] += cache.RETRY_COOLDOWN_SECONDS + 0.01
    monkeypatch.setattr(server.threading, "Thread", thread_class)
    recovered = cache.get(background=True)
    _wait_idle(cache)
    assert recovered["snapshotCache"]["generation"] == 1
    assert cache.generation == 2
    assert cache.last_failure_category is None


def test_caller_and_builder_mutations_cannot_change_published_cache(monkeypatch):
    built = {"nested": {"items": ["kept"]}}
    monkeypatch.setattr(server, "build_snapshot", lambda: built)
    cache = server.SnapshotCache()
    first = cache.get()
    built["nested"]["items"].append("builder mutation")
    first["nested"]["items"].append("caller mutation")

    second = cache.get()
    assert second["nested"]["items"] == ["kept"]
    second["snapshotCache"]["generation"] = 999
    assert cache.get()["snapshotCache"]["generation"] == 1


def test_age_and_generation_do_not_advance_on_repeated_cached_reads(monkeypatch):
    clock = [20.0]
    monkeypatch.setattr(server.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(server, "build_snapshot", lambda: {"generatedAt": "provider-time"})
    cache = server.SnapshotCache(ttl=100)
    first = cache.get()
    clock[0] += 7.25
    second = cache.get()

    assert first["generatedAt"] == second["generatedAt"] == "provider-time"
    assert first["snapshotCache"]["generation"] == second["snapshotCache"]["generation"] == 1
    assert first["snapshotCache"]["builtAt"] == second["snapshotCache"]["builtAt"]
    assert second["snapshotCache"]["ageSeconds"] == 7.25
    assert second["snapshotCache"]["stale"] is False


def _persistable_snapshot(*, status="running", pending="Choose?"):
    return {
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "enabledProviders": ["Codex"],
        "limitProviders": [],
        "providers": [{
            "name": "Codex", "connected": True,
            "fiveHour": {"percent": 23, "resetAt": 1_800_000_000},
            "weekly": {"percent": 41, "resetAt": 1_800_100_000},
            "limitsUpdatedAt": datetime.now(timezone.utc).isoformat(),
            "_quotaWindowObservedAt": {"fiveHour": "old-five", "weekly": "old-weekly"},
            "chats": [{
                "id": "persisted-only", "status": status, "statusSource": "app",
                "executionStatus": status, "executionSource": "app",
                "executionObservedAt": datetime.now(timezone.utc).isoformat(),
                "pendingQuestion": pending, "pendingOptions": ["yes", "no"],
                "latestRequest": "private old request", "tokens": 42,
            }],
        }],
    }


def test_persisted_snapshot_is_display_only_stale_and_refreshes(monkeypatch, tmp_path):
    path = tmp_path / "stats-snapshot.json"
    compatibility = "policy-and-source-a"
    original = _persistable_snapshot()
    monkeypatch.setattr(server, "build_snapshot", lambda: original)
    writer = server.SnapshotCache(persist_path=path, compatibility=compatibility)
    built = writer.get()
    assert built["snapshotCache"]["stale"] is False
    assert path.is_file()
    key_path = path.parent / server.SnapshotCache.PERSISTED_KEY_NAME
    key_info = key_path.lstat()
    assert key_info.st_size == server.SnapshotCache.PERSISTED_KEY_BYTES
    assert not (getattr(key_info, "st_file_attributes", 0) & getattr(server.stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))

    started, release = threading.Event(), threading.Event()
    refreshed = _persistable_snapshot(status="idle", pending=None)

    def slow_build():
        started.set()
        assert release.wait(HANG_SECONDS)
        return refreshed

    monkeypatch.setattr(server, "build_snapshot", slow_build)
    restored = server.SnapshotCache(persist_path=path, compatibility=compatibility)
    assert restored.value is None  # Cached chat IDs cannot authorize actions.
    shown = restored.get_background()
    assert started.wait(HANG_SECONDS)
    assert shown["snapshotCache"]["stale"] is True
    assert shown["snapshotCache"]["building"] is True
    assert shown["providers"][0]["stale"] is True
    assert shown["providers"][0]["fiveHour"]["percent"] is None
    assert shown["providers"][0]["weekly"]["percent"] is None
    assert shown["providers"][0]["limitsUpdatedAt"] is None
    assert "_quotaWindowObservedAt" not in shown["providers"][0]
    chat = shown["providers"][0]["chats"][0]
    assert chat["status"] == "unknown" and chat["telemetryUnavailable"] is True
    assert chat["executionStatus"] == "unavailable"
    assert chat["pendingQuestion"] is None and chat["pendingOptions"] == []
    assert "latestRequest" not in chat

    release.set()
    _wait_idle(restored)
    assert restored.value["providers"][0]["chats"][0]["status"] == "idle"
    assert restored.get_background()["snapshotCache"]["stale"] is False


def test_disk_snapshot_rejects_mismatched_compatibility_and_malformed_data(tmp_path, monkeypatch):
    path = tmp_path / "stats-snapshot.json"
    snapshot = _persistable_snapshot()
    monkeypatch.setattr(server, "build_snapshot", lambda: snapshot)
    server.SnapshotCache(persist_path=path, compatibility="source-a").get()
    assert server.SnapshotCache(persist_path=path, compatibility="source-b").value is None

    envelope = json.loads(path.read_text(encoding="utf-8"))
    envelope["compatibility"] = "source-a"
    envelope["snapshot"] = {"providers": "not-a-list"}
    key = (path.parent / server.SnapshotCache.PERSISTED_KEY_NAME).read_bytes()
    envelope["mac"] = server.SnapshotCache._snapshot_mac(envelope, key)
    path.write_text(json.dumps(envelope), encoding="utf-8")
    assert server.SnapshotCache(persist_path=path, compatibility="source-a").value is None


def test_tampered_snapshot_with_valid_key_is_deleted(tmp_path, monkeypatch):
    path = tmp_path / "stats-snapshot.json"
    snapshot = _persistable_snapshot()
    monkeypatch.setattr(server, "build_snapshot", lambda: snapshot)
    server.SnapshotCache(persist_path=path, compatibility="source-a").get()
    envelope = json.loads(path.read_text(encoding="utf-8"))
    assert (path.parent / server.SnapshotCache.PERSISTED_KEY_NAME).stat().st_size == 32
    envelope["snapshot"]["providers"][0]["chats"][0]["tokens"] = 999
    path.write_text(json.dumps(envelope), encoding="utf-8")

    restored = server.SnapshotCache(persist_path=path, compatibility="source-a")
    assert restored.value is None
    assert not path.exists()


def test_hidden_provider_with_valid_mac_is_rejected(monkeypatch, tmp_path):
    from token_tracker import provider_policy

    path = tmp_path / "stats-snapshot.json"
    snapshot = _persistable_snapshot()
    monkeypatch.setattr(server, "build_snapshot", lambda: snapshot)
    server.SnapshotCache(persist_path=path, compatibility="source-a").get()
    envelope = json.loads(path.read_text(encoding="utf-8"))
    envelope["snapshot"]["providers"].append({"name": "Claude", "connected": True, "chats": []})
    key = (path.parent / server.SnapshotCache.PERSISTED_KEY_NAME).read_bytes()
    envelope["mac"] = server.SnapshotCache._snapshot_mac(envelope, key)
    path.write_text(json.dumps(envelope), encoding="utf-8")
    monkeypatch.setattr(provider_policy, "POLICIES", provider_policy.load_policies(environ={}))

    restored = server.SnapshotCache(persist_path=path, compatibility="source-a")
    assert restored.value is None
    assert not path.exists()


@pytest.mark.parametrize("key_state", ["missing", "short"])
def test_missing_or_short_key_rejects_and_deletes_snapshot(monkeypatch, tmp_path, key_state):
    path = tmp_path / "stats-snapshot.json"
    monkeypatch.setattr(server, "build_snapshot", lambda: _persistable_snapshot())
    server.SnapshotCache(persist_path=path, compatibility="source-a").get()
    key_path = path.parent / server.SnapshotCache.PERSISTED_KEY_NAME
    if key_state == "missing":
        key_path.unlink()
    else:
        key_path.write_bytes(b"short")

    restored = server.SnapshotCache(persist_path=path, compatibility="source-a")
    assert restored.value is None
    assert not path.exists()


def test_extreme_built_at_is_rejected_without_escaping(tmp_path, monkeypatch):
    path = tmp_path / "stats-snapshot.json"
    monkeypatch.setattr(server, "build_snapshot", lambda: _persistable_snapshot())
    server.SnapshotCache(persist_path=path, compatibility="source-a").get()
    envelope = json.loads(path.read_text(encoding="utf-8"))
    envelope["builtAt"] = "0001-01-01T00:00:00+01:00"
    key = (path.parent / server.SnapshotCache.PERSISTED_KEY_NAME).read_bytes()
    envelope["mac"] = server.SnapshotCache._snapshot_mac(envelope, key)
    path.write_text(json.dumps(envelope), encoding="utf-8")

    restored = server.SnapshotCache(persist_path=path, compatibility="source-a")
    assert restored.value is None


def test_restored_codex_id_does_not_authorize_open(monkeypatch, tmp_path):
    snapshot = _persistable_snapshot(status="idle", pending=None)
    snapshot["providers"][0]["chats"][0]["id"] = "12345678-1234-1234-1234-123456789abc"
    path = tmp_path / "stats-snapshot.json"
    monkeypatch.setattr(server, "build_snapshot", lambda: snapshot)
    server.SnapshotCache(persist_path=path, compatibility="source-a").get()
    restored = server.SnapshotCache(persist_path=path, compatibility="source-a")
    monkeypatch.setattr(server, "CACHE", restored)
    monkeypatch.setattr(server, "_codex_allows", lambda _action: True)
    monkeypatch.setattr(server.LIVE_CACHE, "value", None)
    httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        request = urllib.request.Request(
            f"http://127.0.0.1:{httpd.server_port}/api/open?thread=12345678-1234-1234-1234-123456789abc"
        )
        with pytest.raises(urllib.error.HTTPError) as response:
            urllib.request.urlopen(request, timeout=HANG_SECONDS)
        assert response.value.code == 404
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_failed_refresh_keeps_prior_persisted_snapshot(monkeypatch, tmp_path):
    path = tmp_path / "stats-snapshot.json"
    compatibility = "source-a"
    original = _persistable_snapshot(status="idle", pending=None)
    monkeypatch.setattr(server, "build_snapshot", lambda: original)
    server.SnapshotCache(persist_path=path, compatibility=compatibility).get()
    before = path.read_bytes()

    def fail():
        raise OSError("temporary source failure")

    monkeypatch.setattr(server, "build_snapshot", fail)
    restored = server.SnapshotCache(persist_path=path, compatibility=compatibility)
    assert restored.get_background()["snapshotCache"]["stale"] is True
    _wait_idle(restored)
    assert path.read_bytes() == before
    assert server.SnapshotCache(persist_path=path, compatibility=compatibility).value is None


def test_unavailable_provider_does_not_replace_cached_snapshot(monkeypatch, tmp_path):
    path = tmp_path / "stats-snapshot.json"
    compatibility = "source-a"
    original = _persistable_snapshot(status="idle", pending=None)
    monkeypatch.setattr(server, "build_snapshot", lambda: original)
    server.SnapshotCache(persist_path=path, compatibility=compatibility).get()
    before = path.read_bytes()

    degraded = _persistable_snapshot(status="unknown", pending=None)
    degraded["providers"][0]["connected"] = False
    monkeypatch.setattr(server, "build_snapshot", lambda: degraded)
    restored = server.SnapshotCache(persist_path=path, compatibility=compatibility)
    result = restored.get(force=True)
    assert result["providers"][0]["connected"] is False
    assert path.read_bytes() == before


def test_fast_claude_limits_overlay_only_quota_fields(monkeypatch, tmp_path):
    from token_tracker import provider_policy, providers, claude_identity

    identity = claude_identity.Identity("account", "org", "epoch", "Account")
    monkeypatch.setattr(claude_identity, "current_identity", lambda: identity)
    monkeypatch.setattr(claude_identity.AUTHORITY, "capture_nonblocking", lambda: (identity.generation, identity))

    class EnabledClaude:
        def allows(self, action):
            return action in {"collect", "show"}

    monkeypatch.setattr(provider_policy, "policy_for", lambda name, policies=None: EnabledClaude())
    calls = []

    def limits_snapshot():
        calls.append(1)
        return {"identityVerified": True, "identityGeneration": "epoch",
                "fiveHour": {"percent": 17}, "weekly": {"percent": 8},
                "limitsUpdatedAt": "observed", "chats": []}

    class FakeLimitsProvider:
        def __init__(self):
            self.root = tmp_path

        def snapshot(self):
            return limits_snapshot()

    history = tmp_path / "plan-usage-history.json"
    # The bounded reader checks this metadata before entering the provider.
    history.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(providers, "ClaudeLimitsProvider", FakeLimitsProvider)
    cache = server.FastClaudeLimits()
    snapshot = {"providers": [{"name": "Claude", "fiveHour": None, "weekly": None,
                               "limitsUpdatedAt": None, "chats": [{"id": "chat"}]}]}
    cache.overlay(snapshot)
    with cache.condition:
        assert cache.condition.wait_for(lambda: not cache.loading, timeout=HANG_SECONDS)
    first = cache.overlay(snapshot)
    second = cache.overlay(snapshot)
    assert snapshot["providers"][0]["fiveHour"] is None
    provider = first["providers"][0]
    assert provider["fiveHour"] == {"percent": 17}
    assert provider["weekly"] == {"percent": 8}
    assert provider["limitsUpdatedAt"] == "observed"
    assert provider["chats"] == [{"id": "chat"}]
    assert second["providers"][0]["fiveHour"] == {"percent": 17}
    assert calls == [1]

    owned = cache.overlay(snapshot, owned=True)
    assert owned is snapshot
    assert owned["providers"][0]["fiveHour"] == {"percent": 17}
    owned["providers"][0]["fiveHour"]["percent"] = 99
    assert cache.overlay({"providers": [{"name": "Claude"}]}, owned=True)["providers"][0]["fiveHour"] == {"percent": 17}


def test_cold_background_stats_and_quota_requests_do_not_wait_for_full_build(monkeypatch, tmp_path):
    from token_tracker import limit_reset

    cache = server.SnapshotCache(persist_path=tmp_path / "stats-snapshot.json", compatibility="test")
    cache.REQUEST_TIMEOUT_SECONDS = 4 * HANG_SECONDS
    monkeypatch.setattr(server, "CACHE", cache)
    started, release = threading.Event(), threading.Event()

    def slow_build():
        started.set()
        assert release.wait(4 * HANG_SECONDS)
        return _persistable_snapshot(status="idle", pending=None)

    monkeypatch.setattr(server, "build_snapshot", slow_build)
    monkeypatch.setattr(limit_reset, "codex_quota_http_view", lambda: {"providers": {"Codex": {}}, "quotaCache": {"ready": False}})
    httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{httpd.server_port}"
    try:
        # The build is held until both have answered, so a request that waited for it would time out here.
        with pytest.raises(urllib.error.HTTPError) as pending:
            urllib.request.urlopen(base + "/api/stats?background=1", timeout=HANG_SECONDS)
        assert pending.value.code == 503
        assert started.wait(HANG_SECONDS)

        with urllib.request.urlopen(base + "/api/quota", timeout=HANG_SECONDS) as response:
            quota = json.loads(response.read())
        assert response.status == 200 and quota["quotaCache"]["ready"] is False
        assert cache.building is True
    finally:
        release.set()
        httpd.shutdown()
        httpd.server_close()


def test_persisted_cache_construction_reads_no_policy_before_first_use(tmp_path, monkeypatch):
    # The app module builds its cache at import, before the Install gate allows a policy read.
    def forbidden():
        raise RuntimeError("policy read before Install mutex gate")

    monkeypatch.setattr(server, "_snapshot_cache_compatibility", forbidden)
    cache = server.SnapshotCache(persist_path=tmp_path / "stats-snapshot.json")
    assert cache._compatibility is None and cache._restore_pending


def test_lazy_restore_never_overwrites_a_fresh_build(monkeypatch, tmp_path):
    path = tmp_path / "stats-snapshot.json"
    compatibility = "policy-and-source-a"
    monkeypatch.setattr(server, "build_snapshot", lambda: _persistable_snapshot())
    server.SnapshotCache(persist_path=path, compatibility=compatibility).get()
    assert path.is_file()

    fresh = _persistable_snapshot(status="idle", pending=None)
    monkeypatch.setattr(server, "build_snapshot", lambda: fresh)
    cache = server.SnapshotCache(persist_path=path, compatibility=compatibility)
    restore = cache._restore_persisted
    entered, publish = threading.Event(), threading.Event()

    def paused_restore():
        entered.set()
        assert publish.wait(HANG_SECONDS)
        restore()

    monkeypatch.setattr(cache, "_restore_persisted", paused_restore)
    first = threading.Thread(target=cache.get_background)
    first.start()
    assert entered.wait(HANG_SECONDS)
    # A concurrent first-use caller must wait for the restore rather than build around it.
    second_done = threading.Event()
    second = threading.Thread(target=lambda: (cache.get(force=True), second_done.set()))
    second.start()
    assert not second_done.wait(0.2)
    publish.set()
    first.join(HANG_SECONDS)
    second.join(HANG_SECONDS)
    _wait_idle(cache)
    assert cache.value["providers"][0]["chats"][0]["status"] == "idle"

    # Even a late restore cannot replace an already published fresh build.
    restore()
    assert cache.value is not None
    assert cache.value["providers"][0]["chats"][0]["status"] == "idle"


def test_claude_snapshot_identity_must_match_at_egress(monkeypatch):
    from token_tracker import claude_identity
    from token_tracker.server import SnapshotCache
    provider = {"name": "Claude", "identityVerified": True, "identityGeneration": "a",
                "fiveHour": {"percent": 20}, "weekly": {"percent": 10}}
    monkeypatch.setattr(claude_identity.AUTHORITY, "capture_nonblocking", lambda: ("a", claude_identity.Identity("acct", "org", "a", "Account")))
    assert SnapshotCache._egress({"providers": [provider]}, {})["providers"][0]["identityVerified"] is True
    monkeypatch.setattr(claude_identity.AUTHORITY, "capture_nonblocking", lambda: ("b", claude_identity.Identity("acct2", "org", "b")))
    assert SnapshotCache._egress({"providers": [provider]}, {})["providers"][0]["identityVerified"] is False
    monkeypatch.setattr(claude_identity.AUTHORITY, "capture_nonblocking", lambda: (None, None))
    assert SnapshotCache._egress({"providers": [provider]}, {})["providers"][0]["identityVerified"] is False


def test_codex_snapshot_publishes_when_claude_identity_unavailable(monkeypatch, tmp_path):
    from token_tracker import claude_identity
    monkeypatch.setattr(claude_identity, "current_identity", lambda: None)
    monkeypatch.setattr(server, "build_snapshot", lambda: {"providers": [{"name": "Codex", "fiveHour": {"percent": 42}, "chats": [{"id": "run"}]}]})
    cache = server.SnapshotCache(persist_path=tmp_path / "snapshot.json")
    result = cache.get()
    assert result["providers"][0]["fiveHour"]["percent"] == 42
    assert result["providers"][0]["chats"][0]["id"] == "run"


def test_cached_egress_does_not_wait_for_identity_reader(monkeypatch):
    from token_tracker import claude_identity
    cache = server.SnapshotCache()
    cache.REQUEST_TIMEOUT_SECONDS = .01
    cache._value = {"providers": [{"name": "Codex", "chats": []}]}
    cache._at = time.monotonic()
    entered, release = threading.Event(), threading.Event()
    def stalled():
        entered.set()
        assert release.wait(4 * HANG_SECONDS)
    monkeypatch.setattr(claude_identity, "current_identity", stalled)
    thread = threading.Thread(target=claude_identity.current_identity, daemon=True)
    thread.start()
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        assert entered.wait(HANG_SECONDS)
        # The reader stays stalled until the answer is in, so an answer that waited for it never comes.
        assert pool.submit(cache.get).result(timeout=HANG_SECONDS)["providers"][0]["name"] == "Codex"
        assert thread.is_alive()
    finally:
        release.set()
        pool.shutdown(wait=True)
        thread.join(HANG_SECONDS)


def test_identity_switch_during_build_keeps_codex(monkeypatch, tmp_path):
    from token_tracker import claude_identity
    account = tmp_path / ".claude.json"
    authority = claude_identity.IdentityAuthority(tmp_path / "identity.json")
    def set_account(name):
        account.write_text(json.dumps({"oauthAccount": {"accountUuid": name, "organizationUuid": "org"}}))
    set_account("a")
    first = authority.refresh_passive(account)
    monkeypatch.setattr(claude_identity, "AUTHORITY", authority)
    monkeypatch.setattr(claude_identity, "current_identity", lambda: authority.refresh_passive(account))
    def build():
        set_account("b")
        return {"providers": [{"name": "Claude", "identityVerified": True, "identityGeneration": first.generation},
                              {"name": "Codex", "fiveHour": {"percent": 35}, "chats": [{"id": "run"}]}]}
    monkeypatch.setattr(server, "build_snapshot", build)
    result = server.SnapshotCache().get()
    assert result["providers"][0]["identityVerified"] is False
    assert result["providers"][1]["fiveHour"]["percent"] == 35
    assert result["providers"][1]["chats"][0]["id"] == "run"
