"""Token totals from the chats Codex has compressed (.jsonl.zst)."""
import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import date, datetime, timedelta, timezone

import pytest

from token_tracker import providers
from token_tracker.providers import CodexProvider

zstandard = pytest.importorskip("zstandard")

TODAY = date(2026, 9, 4)
RATE = {"primary": {"used_percent": 7}}


def _meta(parent=None, **extra):
    payload = {"id": "root", "timestamp": "2026-09-01T00:00:00Z", **extra}
    if parent:
        payload["parent_thread_id"] = parent
    return {"type": "session_meta", "payload": payload}


def _context(model="gpt-5.6-sol"):
    return {"type": "turn_context", "payload": {"model": model}}


def _count(timestamp, total, last=None, rate=None):
    info = {"total_token_usage": {"total_tokens": total, "input_tokens": total - 1, "output_tokens": 1}}
    if last:
        info["last_token_usage"] = last
    return {"timestamp": timestamp, "type": "event_msg",
            "payload": {"type": "token_count", "info": info, "rate_limits": rate}}


def _text(rows, end="\n"):
    return ("\n".join(json.dumps(row) for row in rows) + end).encode()


def _simple(total=100):
    return _text([_meta(), _context(), _count("2026-09-03T12:00:00Z", total)])


CHATS = {
    "a main chat with repeats, a reset and two models": _text([
        _meta(), _context(), _count("2026-09-02T12:00:00Z", 100, rate=RATE),
        _count("2026-09-03T13:30:00Z", 100), _context("gpt-5.6-terra"),
        _count("2026-09-03T14:00:00Z", 175), _count("2026-09-03T14:10:00Z", 15)]),
    "a subagent": _text([_meta(parent="root"), _context(), _count("2026-09-03T12:00:00Z", 40)]),
    "a fork with copied history": _text([
        _meta(timestamp="2026-09-03T10:00:00Z"), _context(),
        _count("2026-09-02T12:00:00Z", 500, rate=RATE), _count("2026-09-03T12:00:00Z", 620)]),
    "a request over the long-context limit": _text([
        _meta(), _context(), _count("2026-09-03T12:00:00Z", 400_000,
                                    last={"input_tokens": 390_000, "total_tokens": 400_000}),
        _count("2026-09-03T12:05:00Z", 400_100, last={"input_tokens": 50, "total_tokens": 100})]),
    "an unfinished last line": _text([_meta(), _context(), _count("2026-09-03T12:00:00Z", 40),
                                      _count("2026-09-03T13:00:00Z", 60)], end=""),
    "broken lines and a day outside the window": _text([_meta(), _context(), _count("2026-06-03T12:00:00Z", 40)])
        + b'{"total_token_usage" oops\n\xff\xfe\n[1]\n\n' + _text([_count("2026-09-03T13:00:00Z", 60)]),
    "no first record": _text([_context(), _count("2026-09-03T12:00:00Z", 40)]),
    "keys written with escapes": _simple(40)
        + _text([_context("gpt-5.6-terra")]).replace(b"turn_context", b"turn\\u005Fcontext")
        + _text([_count("2026-09-03T13:00:00Z", 60)]).replace(b"total_token_usage", b"total\\u005ftoken_\\u0075sage"),
    "keys with invalid bytes": _simple(40)
        + _text([_context("gpt-5.6-terra")]).replace(b"turn_context", b"turn_\xffcontext")
        + _text([_count("2026-09-03T13:00:00Z", 60)]).replace(b"total_token_usage", b"total_\xfftoken_usage")
        + "caf\u00e9\n".encode() + b"\xff\n"
        + _text([_count("2026-09-03T14:00:00Z", 90)], end="").replace(b"total_token", b"total\xc3_token"),
}


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(providers, "_local_today", lambda: TODAY)
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    monkeypatch.setattr(CodexProvider, "_compressed_usage", {})
    folder = tmp_path / "sessions" / "2026" / "09" / "03"
    folder.mkdir(parents=True)
    return folder


@pytest.fixture
def reads(monkeypatch):
    """Every time a compressed chat is actually decoded."""
    seen = []
    summarize = providers._summarize_compressed_rollout

    def counted(handle, *rest):
        seen.append(os.path.basename(handle.name))
        return summarize(handle, *rest)
    monkeypatch.setattr(providers, "_summarize_compressed_rollout", counted)
    return seen


def _date(path, when=datetime(2026, 9, 3, 18, tzinfo=timezone.utc)):
    os.utime(path, (when.timestamp(), when.timestamp()))
    return path


def _save(folder, data, name="rollout-a.jsonl", **options):
    path = folder / name
    if name.endswith(".zst"):
        data = zstandard.ZstdCompressor(level=3, **options).compress(data)
    path.write_bytes(data)
    return _date(path)


def _total(usage=None):
    return (usage or CodexProvider()._local_usage())["totals"].get("total_tokens", 0)


def _comparable(usage):
    return json.loads(json.dumps({key: value for key, value in usage.items() if key != "paths"}))


@pytest.mark.parametrize("name", CHATS)
@pytest.mark.parametrize("block", (7, 1024 * 1024))
def test_a_compressed_chat_counts_exactly_like_the_plain_one(home, monkeypatch, name, block):
    monkeypatch.setattr(providers, "_COMPRESSED_READ_BYTES", block)
    plain = _save(home, CHATS[name])
    expected = _comparable(CodexProvider()._local_usage())
    assert expected["totals"]["total_tokens"] > 0
    plain.unlink()
    _save(home, CHATS[name], "rollout-a.jsonl.zst")
    assert _comparable(CodexProvider()._local_usage()) == expected


def test_a_chat_present_in_both_forms_counts_once_from_the_plain_file(home, reads):
    _save(home, _simple(100))
    _save(home, _simple(70), "rollout-a.jsonl.zst")
    _save(home, _simple(5), "rollout-b.jsonl.zst")
    usage = CodexProvider()._local_usage()
    assert _total(usage) == 105
    assert sorted(row["id"] for row in usage["insightsData"]["sessions"]) == ["rollout-a", "rollout-b"]
    assert reads == ["rollout-b.jsonl.zst"]


def test_other_readers_only_get_plain_files(home):
    plain = _save(home, _simple())
    _save(home, _simple(), "rollout-b.jsonl.zst")
    (home / "rollout-compress-locked-x.tmp").write_bytes(b"x")
    assert list(providers._codex_session_inventory()) == [plain]
    assert CodexProvider()._local_usage()["paths"] == [plain]


def test_an_unchanged_chat_is_read_once_even_across_a_one_day_total(home, reads):
    path = _save(home, _simple(100), "rollout-a.jsonl.zst")
    assert _total() == 100
    CodexProvider()._local_usage(days=1)
    assert _total() == 100
    assert len(reads) == 1
    _date(_save(home, _simple(130), "rollout-a.jsonl.zst"), datetime(2026, 9, 3, 19, tzinfo=timezone.utc))
    assert _total() == 130
    assert len(reads) == 2
    path.unlink()
    assert _total() == 0
    assert not CodexProvider._compressed_usage


def test_a_chat_older_than_the_window_is_never_opened(home, reads):
    _date(_save(home, _simple(), "rollout-a.jsonl.zst"),
          datetime(2026, 9, 4, tzinfo=timezone.utc) - timedelta(days=40))
    assert _total() == 0
    assert reads == []


def _packed(data, **options):
    return zstandard.ZstdCompressor(level=3, **options).compress(data)


def _year(value):
    return _text([_meta(), _context(), _count(value, 100)])


DAMAGED = {
    "cut off": lambda: _packed(_simple() + os.urandom(400_000).hex().encode())[:-200_000],
    "not zstd": lambda: b"plain text, not zstd",
    "empty": lambda: b"",
    "garbage after a good start": lambda: _packed(_simple()) + b"garbage",
    "two frames": lambda: _packed(_simple()) + _packed(_simple()),
    "a checksum cut off": lambda: _packed(_simple(), write_checksum=True)[:-4],
    "half a checksum": lambda: _packed(_simple(), write_checksum=True)[:-2],
    "the start of another frame": lambda: _packed(_simple()) + _packed(_simple())[:5],
    "no stated size": lambda: _packed(_simple(), write_content_size=False),
    "nested too deeply": lambda: _packed(_simple() + b'{"session_meta":' + b"[" * 200_000 + b"\n"),
    "a number with 5000 digits": lambda: _packed(_simple() + b'{"turn_context":' + b"9" * 5000 + b"}\n"),
    "counters that are words": lambda: _packed(_simple() + _text([{"payload": {"info": {
        "total_token_usage": {"total_tokens": "many"}}}}])),
    "a year no calendar has": lambda: _packed(_simple() + _year("9999-12-31T23:59:59Z")),
    "a model name past the limit": lambda: _packed(_simple() + _text([_context("m" * 300)])),
    "a limits record past the limit": lambda: _packed(
        _text([_meta(), _count("2026-09-03T12:00:00Z", 9, rate={"x": "y" * 20_000})])),
    "a counter no chat reaches": lambda: _packed(_simple() + _text([_count("2026-09-03T13:00:00Z", 10 ** 400)])),
    "limits the app cannot show": lambda: _packed(_text([_meta(), _count("2026-09-03T12:00:00Z", 9, rate={
        "primary": {"used_percent": 7, "window_minutes": 300, "resets_at": 10 ** 400}})])),
    "a model name that is not valid text": lambda: _packed(
        _text([_meta(), _context("gpt\ud800"), _count("2026-09-03T12:00:00Z", 9)])),
    "a limits time that is not valid text": lambda: _packed(_text([_meta(), _count("z\ud800", 9, rate=RATE)])),
    "a giant timestamp": lambda: _packed(_text([_meta(), _count("z" * 1000, 9, rate=RATE)])),
}


@pytest.mark.parametrize("name", DAMAGED)
def test_a_damaged_chat_counts_nothing_is_not_read_again_and_spares_the_rest(home, reads, name):
    _save(home, _simple(30), "rollout-good.jsonl.zst")
    bad = home / "rollout-bad.jsonl.zst"
    bad.write_bytes(DAMAGED[name]())
    _date(bad)
    for _ in range(3):
        assert _total() == 30
    assert reads.count(bad.name) == 1
    _date(_save(home, _simple(12), bad.name), datetime(2026, 9, 3, 19, tzinfo=timezone.utc))
    assert _total() == 42


@pytest.mark.parametrize(("limit", "value", "reason"), (
    ("_COMPRESSED_MAX_BYTES", 2_000_000, "over the limit"),
    ("_COMPRESSED_MAX_WINDOW", 1024, "memory"),
    ("_COMPRESSED_MAX_BUCKETS", 0, "too many models or hours"),
    ("_COMPRESSED_MAX_RECORDS", 2, "too many records"),
    ("_COMPRESSED_MAX_LINE", 10, "first line over the limit"),
))
def test_each_limit_rejects_the_chat_once(home, reads, monkeypatch, limit, value, reason):
    # Random text keeps the window and the blocks large.
    filler = json.dumps({"type": "response_item", "payload": os.urandom(1_500_000).hex()}).encode() + b"\n"
    path = _save(home, _simple() + filler, "rollout-a.jsonl.zst")
    assert _total() == 100
    monkeypatch.setattr(CodexProvider, "_compressed_usage", {})
    monkeypatch.setattr(providers, "_COMPRESSED_READ_BYTES", 50)
    monkeypatch.setattr(providers, limit, value)
    with path.open("rb") as handle, pytest.raises(Exception, match=reason):
        providers._summarize_compressed_rollout(handle, path.stat().st_mtime, zstandard)
    reads.clear()
    assert (_total(), _total(), len(reads)) == (0, 0, 1)


def test_two_folders_with_the_same_chat_name_keep_the_later_activity(home):
    other = home.parent / "02"
    other.mkdir()
    _save(home, _text([_meta(), _context(), _count("2026-09-03T09:00:00Z", 10)]))
    _save(other, _text([_meta(), _context(), _count("2026-09-03T01:00:00Z", 20)]))
    usage = CodexProvider()._local_usage()
    assert _total(usage) == 30
    assert [row["lastActivityAt"] for row in usage["insightsData"]["sessions"]] == ["2026-09-03T09:00:00Z"]


def test_a_giant_line_is_dropped_and_the_records_around_it_count(home, monkeypatch):
    monkeypatch.setattr(providers, "_COMPRESSED_READ_BYTES", 1000)
    monkeypatch.setattr(providers, "_COMPRESSED_MAX_LINE", 5000)
    giant = b'{"total_token_usage":"' + b"x" * 50_000 + b'"}\n'
    _save(home, _simple(100) + giant + _text([_count("2026-09-03T13:00:00Z", 160)]), "rollout-a.jsonl.zst")
    assert _total() == 160


def test_a_failed_disk_read_is_tried_again(home, monkeypatch):
    _save(home, _simple(100), "rollout-a.jsonl.zst")
    summarize = providers._summarize_compressed_rollout

    class Broken:
        def __init__(self, handle):
            self.handle = handle

        def read(self, size=-1):
            raise OSError("device not ready")

    monkeypatch.setattr(providers, "_summarize_compressed_rollout",
                        lambda handle, *rest: summarize(Broken(handle), *rest))
    assert _total() == 0
    monkeypatch.setattr(providers, "_summarize_compressed_rollout", summarize)
    assert _total() == 100


@pytest.mark.parametrize("tail", (b"", b"\x50\x2a\x4d\x18\x03\x00\x00\x00abc"))
def test_a_whole_chat_with_a_checksum_counts(home, tail):
    block = _simple() + json.dumps({"type": "response_item", "payload": os.urandom(300_000).hex()}).encode()
    path = home / "rollout-a.jsonl.zst"
    path.write_bytes(_packed(block, write_checksum=True) + tail)
    _date(path)
    assert _total() == 100


def test_a_failed_seek_is_tried_again(home, monkeypatch):
    _save(home, _simple(100), "rollout-a.jsonl.zst")
    summarize = providers._summarize_compressed_rollout

    class Broken:
        def __init__(self, handle):
            self.handle = handle

        def read(self, size=-1):
            return self.handle.read(size)

        def seek(self, *args):
            raise OSError("device not ready")

    monkeypatch.setattr(providers, "_summarize_compressed_rollout",
                        lambda handle, *rest: summarize(Broken(handle), *rest))
    assert _total() == 0
    monkeypatch.setattr(providers, "_summarize_compressed_rollout", summarize)
    assert _total() == 100


def test_callers_at_once_decode_a_chat_once_and_other_chats_do_not_wait(home, monkeypatch):
    held = _save(home, _simple(100), "rollout-a.jsonl.zst")
    free = _save(home, _simple(5), "rollout-b.jsonl.zst")
    summarize = providers._summarize_compressed_rollout
    started, release, seen = threading.Event(), threading.Event(), []

    def slow(handle, *rest):
        seen.append(os.path.basename(handle.name))
        if seen[-1] == held.name:
            started.set()
            assert release.wait(10)
        return summarize(handle, *rest)
    monkeypatch.setattr(providers, "_summarize_compressed_rollout", slow)
    with ThreadPoolExecutor(3) as pool:
        try:
            first = pool.submit(CodexProvider._compressed_summary, held)
            assert started.wait(10)
            second = pool.submit(CodexProvider._compressed_summary, held)
            other = pool.submit(CodexProvider._compressed_summary, free)
            assert other.result(5) is not None
            assert not wait([second], 0.2).done
        finally:
            release.set()
        assert first.result(5) is second.result(5)
    assert sorted(seen) == [held.name, free.name]


def test_a_chat_changed_while_it_is_read_is_not_kept(home, monkeypatch):
    path = _save(home, _simple(100), "rollout-a.jsonl.zst")
    summarize = providers._summarize_compressed_rollout

    def touched(*args):
        summary = summarize(*args)
        _date(path, datetime(2026, 9, 3, 20, tzinfo=timezone.utc))
        return summary
    monkeypatch.setattr(providers, "_summarize_compressed_rollout", touched)
    assert _total() == 0
    monkeypatch.setattr(providers, "_summarize_compressed_rollout", summarize)
    assert _total() == 100


@pytest.mark.parametrize(("listed", "now"), (("rollout-a.jsonl", "rollout-a.jsonl.zst"),
                                             ("rollout-a.jsonl.zst", "rollout-a.jsonl")))
def test_a_chat_that_switches_form_after_the_listing_still_counts_once(home, listed, now):
    before = _save(home, _simple(100), listed)
    inventory = providers._codex_session_inventory()
    before.unlink()
    _save(home, _simple(100), now)
    usage = CodexProvider()._local_usage(session_paths=inventory)
    assert _total(usage) == 100
    assert [row["id"] for row in usage["insightsData"]["sessions"]] == ["rollout-a"]


def test_a_plain_chat_compressed_between_its_stat_and_its_read_still_counts(home, monkeypatch):
    plain = _save(home, _simple(100))

    def compressed_meanwhile(self, path):
        if path.exists():
            _save(home, _simple(100), "rollout-a.jsonl.zst")
            path.unlink()
        return []
    monkeypatch.setattr(CodexProvider, "_token_events", compressed_meanwhile)
    assert _total(CodexProvider()._local_usage()) == 100
    assert not plain.exists()


def test_a_new_time_zone_regroups_the_days(home, reads, monkeypatch):
    _save(home, _simple(100), "rollout-a.jsonl.zst")
    assert _total() == 100
    path, (state, summary) = next(iter(CodexProvider._compressed_usage.items()))
    CodexProvider._compressed_usage[path] = ((state[0], timedelta(hours=-7), "elsewhere"), summary)
    assert _total() == 100
    assert len(reads) == 2


def test_quitting_stops_a_compressed_read(home, monkeypatch):
    _save(home, _simple(100), "rollout-a.jsonl.zst")
    monkeypatch.setattr(providers, "_snapshot_shutdown", True)
    with pytest.raises(providers.SnapshotShutdown):
        CodexProvider()._local_usage()
    assert not CodexProvider._compressed_usage


def test_without_the_library_plain_chats_still_count(home, monkeypatch):
    _save(home, _simple(100))
    _save(home, _simple(50), "rollout-b.jsonl.zst")
    monkeypatch.setitem(__import__("sys").modules, "zstandard", None)
    assert _total() == 100
    monkeypatch.undo()


def test_a_line_full_of_escapes_is_named_once():
    line = rb"\u0060" * 1000 + b"\n"
    block = b"plain\n" + line + b"plain\n" + line
    found = list(providers._hidden_key_lines(block, 0, len(block)))
    assert found == [6, 6 + len(line) + 6]
