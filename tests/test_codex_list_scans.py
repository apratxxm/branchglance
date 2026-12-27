"""The Codex chat list: read from Codex's database, with full file scans only when needed."""
import json
import queue
import sqlite3
import threading

import pytest

from token_tracker import codex_client, providers

ID = "0199aaaa-0000-7000-8000-00000000000{}"
STAMP = "2026-12-25T10-00-00"


class FakeAppServer:
    """Scripted app server. ``on_list(params)`` returns a reply body, or None for silence."""

    def __init__(self, on_list, on_limits=None):
        self.lines = queue.Queue()
        self.lists = []
        self.stderr = None
        outer = self

        class Stdin:
            def write(self, text):
                message = json.loads(text)
                method, ident = message.get("method"), message.get("id")
                if ident is None:
                    return
                if method == "thread/list":
                    outer.lists.append(message["params"])
                    body = on_list(message["params"])
                elif method == "account/rateLimits/read":
                    body = on_limits() if on_limits else {"result": {"rateLimits": {"primary": {"usedPercent": 42}}}}
                else:
                    body = {"result": {}}
                if body is not None:
                    outer.lines.put(json.dumps({"id": ident, **body}) + "\n")

            def flush(self):
                pass

            def close(self):
                outer.lines.put(None)

        self.stdin = Stdin()

    @property
    def stdout(self):
        while (line := self.lines.get()) is not None:
            yield line

    def wait(self, timeout=None):
        return 0


def ask(monkeypatch, server, timeout=5, **options):
    monkeypatch.setattr(codex_client, "resolve_codex", lambda _=None: codex_client.CodexExecutable("codex"))
    monkeypatch.setattr(codex_client.subprocess, "Popen", lambda *args, **kwargs: server)
    return codex_client.CodexAppServer(executable="codex", timeout=timeout).snapshot(**options)


ROWS = {"result": {"data": [{"id": "one"}]}}
ERROR = {"error": {"message": "failed to list threads from state database"}}


def test_a_database_list_sends_no_full_scan(monkeypatch):
    server = FakeAppServer(lambda params: ROWS)
    snap = ask(monkeypatch, server, full_scan=False)
    assert [params["useStateDbOnly"] for params in server.lists] == [True]
    assert (snap.threads, snap.threads_error, snap.full_scan) == ([{"id": "one"}], None, False)


def test_a_requested_scan_is_the_first_list_request(monkeypatch):
    server = FakeAppServer(lambda params: ROWS)
    assert ask(monkeypatch, server, full_scan=True).full_scan is True
    assert [params["useStateDbOnly"] for params in server.lists] == [False]


def test_a_database_error_falls_back_to_one_full_scan(monkeypatch):
    server = FakeAppServer(lambda params: ERROR if params["useStateDbOnly"] else ROWS)
    snap = ask(monkeypatch, server, full_scan=False)
    assert [params["useStateDbOnly"] for params in server.lists] == [True, False]
    assert snap.threads == [{"id": "one"}] and snap.full_scan is True
    assert snap.rate_limits["rateLimits"]["primary"]["usedPercent"] == 42


def test_the_source_filter_fallback_still_works_after_a_database_error(monkeypatch):
    def on_list(params):
        if params["useStateDbOnly"]:
            return ERROR
        return {"error": {"message": "unknown field `sourceKinds`"}} if "sourceKinds" in params else ROWS
    server = FakeAppServer(on_list)
    snap = ask(monkeypatch, server, full_scan=False)
    assert len(server.lists) == 3 and "sourceKinds" not in server.lists[-1]
    assert snap.threads == [{"id": "one"}]


def test_a_list_that_always_fails_keeps_the_limits(monkeypatch):
    server = FakeAppServer(lambda params: ERROR)
    snap = ask(monkeypatch, server, full_scan=False)
    assert len(server.lists) == 2
    assert snap.threads == [] and "state database" in snap.threads_error and snap.full_scan is False
    assert snap.rate_limits["rateLimits"]["primary"]["usedPercent"] == 42


def test_retries_share_one_deadline_and_keep_the_limits(monkeypatch):
    # The limits arrive late, so a retry with a deadline of its own would run well past the first one.
    def late_limits():
        reply = json.dumps({"id": 2, "result": {"rateLimits": {"primary": {"usedPercent": 42}}}}) + "\n"
        threading.Timer(0.6, server.lines.put, [reply]).start()
    server = FakeAppServer(lambda params: ERROR if params["useStateDbOnly"] else None, on_limits=late_limits)
    started = providers.time.monotonic()
    snap = ask(monkeypatch, server, timeout=1, full_scan=False)
    assert providers.time.monotonic() - started < 1.35
    assert [params["useStateDbOnly"] for params in server.lists] == [True, False]
    assert "timed out" in snap.threads_error and snap.rate_limits["rateLimits"]["primary"]["usedPercent"] == 42


def test_a_retry_that_cannot_be_written_keeps_the_limits(monkeypatch):
    server = FakeAppServer(lambda params: ERROR)
    write, waited = server.stdin.write, []

    def broken_write(text):
        if server.lists:
            raise BrokenPipeError("gone")
        write(text)

    def broken_close():
        server.lines.put(None)
        raise OSError("the unsent request could not be flushed")

    server.stdin.write, server.stdin.close = broken_write, broken_close
    server.wait = lambda timeout=None: waited.append(timeout) or 0
    snap = ask(monkeypatch, server, full_scan=False)
    assert snap.rate_limits["rateLimits"]["primary"]["usedPercent"] == 42
    assert snap.threads_error and waited


def test_a_process_that_dies_after_a_list_error_makes_codex_unavailable(monkeypatch):
    def on_list(params):
        if len(server.lists) > 1:
            raise OSError("the pipe is closed")
        server.lines.put(json.dumps({"id": 4, **ERROR}) + "\n")
        server.lines.put(None)
    server = FakeAppServer(on_list, on_limits=lambda: None)
    with pytest.raises(codex_client.CodexUnavailable):
        ask(monkeypatch, server, full_scan=False)
    assert len(server.lists) == 1


def test_failed_limits_still_make_codex_unavailable(monkeypatch):
    server = FakeAppServer(lambda params: ROWS, on_limits=lambda: {"error": {"message": "not signed in"}})
    with pytest.raises(codex_client.CodexUnavailable, match="not signed in"):
        ask(monkeypatch, server, full_scan=False)
    silent = FakeAppServer(lambda params: ROWS, on_limits=lambda: None)
    with pytest.raises(codex_client.CodexUnavailable, match="timed out"):
        ask(monkeypatch, silent, timeout=0.2, full_scan=False)


# When a full scan is due

@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    (tmp_path / "sessions").mkdir()
    with sqlite3.connect(tmp_path / "state_5.sqlite") as connection:
        connection.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, archived INTEGER)")
    connection.close()
    return tmp_path


def add_row(home, identity, archived=0):
    connection = sqlite3.connect(home / "state_5.sqlite")
    with connection:
        connection.execute("INSERT INTO threads VALUES (?, ?)", (identity, archived))
    connection.close()


def add_file(home, name, text="{}\n"):
    path = home / "sessions" / name
    path.write_text(text, encoding="utf-8")
    return path


class Scans:
    def __init__(self, home):
        self.home, self.policy, self.key = home, providers._CodexListScans(), "codex"

    def build(self, succeeds=True):
        asked, missing = self.policy.plan(self.key, providers._codex_session_inventory())
        self.policy.record(asked, missing, asked and succeeds)
        return asked


def test_only_the_first_build_scans_when_every_file_has_a_row(home):
    add_file(home, f"rollout-{STAMP}-{ID.format(1)}.jsonl")
    add_file(home, f"rollout-{STAMP}-{ID.format(2)}_{ID.format(9)}.jsonl")
    add_file(home, "rollout-something-else.jsonl")
    add_row(home, ID.format(1))
    add_row(home, ID.format(2))
    scans = Scans(home)
    assert [scans.build() for _ in range(3)] == [True, False, False]


def test_a_new_key_scans_again(home):
    scans = Scans(home)
    assert scans.build() and not scans.build()
    scans.key = "codex after an update"
    assert scans.build() and not scans.build()


def test_a_growing_file_without_a_row_stops_after_three_scans(home):
    scans = Scans(home)
    scans.build()
    path = add_file(home, f"rollout-{STAMP}-{ID.format(1)}.jsonl", "{")
    asked = []
    for _ in range(6):
        asked.append(scans.build())
        path.write_text(path.read_text(encoding="utf-8") + "more\n", encoding="utf-8")
    assert asked == [True, True, True, False, False, False]


def test_an_unchanged_file_without_a_row_is_scanned_once(home):
    scans = Scans(home)
    scans.build()
    add_file(home, f"rollout-{STAMP}-{ID.format(1)}.jsonl")
    assert [scans.build() for _ in range(3)] == [True, False, False]


def test_an_archived_row_counts_as_missing(home):
    scans = Scans(home)
    scans.build()
    add_file(home, f"rollout-{STAMP}-{ID.format(1)}.jsonl")
    add_row(home, ID.format(1), archived=1)
    assert scans.build() is True


def test_a_failed_scan_waits_before_the_next(home, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(providers.time, "monotonic", lambda: now[0])
    scans = Scans(home)
    assert scans.build(succeeds=False) is True
    now[0] += 119
    assert scans.build() is False
    now[0] += 2
    assert scans.build() is True


@pytest.mark.parametrize("broken", ["missing", "other schema", "no table", "locked"])
def test_an_unreadable_database_always_scans(home, broken):
    database = home / "state_5.sqlite"
    scans = Scans(home)
    scans.build()
    add_file(home, f"rollout-{STAMP}-{ID.format(1)}.jsonl")
    holder = None
    if broken == "locked":
        holder = sqlite3.connect(database, isolation_level=None)
        holder.execute("BEGIN EXCLUSIVE")
    else:
        database.unlink()
        if broken == "other schema":
            (home / "state_6.sqlite").write_bytes(b"")
        elif broken == "no table":
            sqlite3.connect(database).close()
    try:
        assert [scans.build() for _ in range(2)] == [True, True]
    finally:
        if holder is not None:
            holder.close()


# The provider

class Client:
    executable = None

    def __init__(self, answer):
        self.answer, self.asked, self.closed = answer, [], 0

    def snapshot(self, full_scan=True):
        self.asked.append(full_scan)
        if isinstance(self.answer, Exception):
            raise self.answer
        return codex_client.CodexSnapshot(full_scan=full_scan, **self.answer)

    def close(self):
        self.closed += 1


GOOD = {"rate_limits": {"rateLimits": {"primary": {"usedPercent": 42, "windowDurationMins": 300}}},
        "usage": {}, "threads": []}


def build(client):
    provider = providers.CodexProvider()
    provider.client = client
    return provider.snapshot()


def test_the_provider_scans_first_then_reads_the_database(home, monkeypatch):
    monkeypatch.setattr(providers, "_CODEX_LIST_SCANS", providers._CodexListScans())
    client = Client(GOOD)
    build(client)
    build(client)
    assert client.asked == [True, False]


def test_a_failed_list_keeps_live_limits_and_shows_local_chats(home, monkeypatch):
    monkeypatch.setattr(providers, "_CODEX_LIST_SCANS", providers._CodexListScans())
    local = {"id": "local", "updatedAt": "2026-12-25T10:00:00+00:00"}
    joined = []
    monkeypatch.setattr(providers.CodexProvider, "_local_threads", lambda self, **_: [local])
    monkeypatch.setattr(providers.CodexProvider, "_with_agents",
                        lambda self, chats, **options: joined.append(options["appserver_rows"]) or chats)
    result = build(Client({**GOOD, "threads_error": "timed out"}))
    assert result["fiveHour"]["percent"] == 42
    assert result["chats"] == [local] and joined == [False]


@pytest.mark.parametrize("answer", [GOOD, codex_client.CodexUnavailable("offline"), ValueError("unexpected")])
def test_the_client_is_closed_after_every_build(home, monkeypatch, answer):
    monkeypatch.setattr(providers, "_CODEX_LIST_SCANS", providers._CodexListScans())
    client = Client(answer)
    if isinstance(answer, ValueError):
        with pytest.raises(ValueError):
            build(client)
    else:
        build(client)
    assert client.closed == 1
