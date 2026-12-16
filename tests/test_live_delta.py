"""/api/live delta protocol: fixture from the real builder, reference rebuild, and HTTP contract."""
from __future__ import annotations

import copy
import gzip
import json
import sys
import threading
import time
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from token_tracker import server

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))
import make_live_delta_cases as gen  # noqa: E402

FIXTURE = TESTS / "fixtures" / "live_delta_cases.json"
PINNED = {"LIVE_REFRESH_TTL_SECONDS": 1e9, "LIVE_MAX_AGE_SECONDS": 1e9, "LIVE_DELTA_RING_SECONDS": 1e9}


def reference_rebuild(prev: dict, body: dict) -> dict:
    """Independent Python model of the page rebuild (does not call server code)."""
    out = {k: v for k, v in prev.items() if k != "chats"}
    for name in body.get("topRemoved", []):
        del out[name]
    out.update(body.get("top", {}))
    chats = {chat["key"]: chat for chat in prev["chats"]}
    for key in body.get("removed", []):
        del chats[key]
    for chat in body.get("chats", []):
        chats[chat["key"]] = chat
    order = body.get("order", [chat["key"] for chat in prev["chats"]])
    out["chats"] = [chats[key] for key in order]
    return out


@pytest.fixture
def pinned(monkeypatch):
    for name, value in PINNED.items():
        monkeypatch.setattr(server, name, value)


@pytest.fixture
def live(monkeypatch, pinned):
    """A fresh LiveCache with a mutable sample, installed as the server's LIVE_CACHE."""
    state = {"value": None}
    monkeypatch.setattr(server, "live_state", lambda *_a, **_k: copy.deepcopy(state["value"]))
    cache = server.LiveCache()
    monkeypatch.setattr(server, "LIVE_CACHE", cache)

    def publish(value):
        state["value"] = value
        cache._refresh()
        return cache._rev

    cache.publish = publish
    return cache


def _sample(keys, title="t", **top):
    value = {"generatedAt": "2026-12-16T10:00:00Z", "graph": {"edges": {}}, "complete": True,
             "chats": [{"key": k, "title": f"{title}-{k}"} for k in keys]}
    value.update(top)
    return value


@pytest.fixture
def http_port(monkeypatch, live):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield httpd.server_port
    httpd.shutdown()
    httpd.server_close()


def get_live(port, query="", accept="identity"):
    conn = HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request("GET", "/api/live" + query, headers={"Accept-Encoding": accept})
        response = conn.getresponse()
        body = response.read()
        return response.status, response.getheader("X-Live-Rev"), response.getheader("Content-Encoding"), body
    finally:
        conn.close()


def test_fixture_matches_the_real_builder_output():
    loaded = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert loaded == gen.generate(), "regenerate with: python tests/make_live_delta_cases.py"
    assert len(loaded) >= 40


def test_reference_rebuild_matches_next_full_for_every_case():
    cases = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert len(cases) >= 40
    for index, case in enumerate(cases):
        assert reference_rebuild(case["prev_full"], case["delta_body"]) == case["next_full"], f"case {index}"


def test_full_response_carries_the_revision_header(live, http_port):
    rev = live.publish(_sample(["a", "b"]))
    status, header, encoding, body = get_live(http_port)
    assert status == 200 and encoding is None
    assert header == rev and len(rev) == 32
    assert json.loads(body) == _sample(["a", "b"])


def test_since_current_revision_returns_unchanged_body(live, http_port):
    rev = live.publish(_sample(["a"]))
    status, header, _enc, body = get_live(http_port, f"?since={rev}")
    assert status == 200 and header == rev
    assert json.loads(body) == {"delta": True, "base": rev, "rev": rev}


def test_since_previous_revision_returns_a_delta_that_rebuilds_the_next_sample(live, http_port):
    rev1 = live.publish(_sample(["a", "b", "c"], title="old"))
    nxt = _sample(["c", "a", "d"], title="new", pendingChats=3)
    rev2 = live.publish(nxt)
    status, header, _enc, body = get_live(http_port, f"?since={rev1}")
    assert status == 200 and header == rev2
    delta = json.loads(body)
    assert delta["delta"] is True and delta["base"] == rev1 and delta["rev"] == rev2
    assert reference_rebuild(_sample(["a", "b", "c"], title="old"), delta) == nxt


@pytest.mark.parametrize("query", [
    "?since=" + "A" * 32,        # uppercase
    "?since=" + "a" * 31,        # too short
    "?since=" + "a" * 33,        # too long
    "?since=",                   # blank
    "?since=" + "g" * 32,        # not hex
])
def test_invalid_since_values_return_the_full_sample(live, http_port, query):
    rev = live.publish(_sample(["a"]))
    status, header, _enc, body = get_live(http_port, query)
    assert status == 200 and header == rev
    assert "delta" not in json.loads(body)


def test_two_since_parameters_return_the_full_sample(live, http_port):
    rev = live.publish(_sample(["a"]))
    status, header, _enc, body = get_live(http_port, f"?since={rev}&since={rev}")
    assert status == 200 and "delta" not in json.loads(body) and header == rev


def test_unknown_or_evicted_since_returns_the_full_sample(live, http_port):
    rev = live.publish(_sample(["a"]))
    live.publish(_sample(["a", "b"]))
    status, header, _enc, body = get_live(http_port, "?since=" + "0" * 32)
    assert status == 200 and header is not None and "delta" not in json.loads(body)
    assert header == live._rev and header != rev


@pytest.mark.parametrize("chats", [
    [{"title": "no key"}],
    [{"key": "a"}, {"key": "a"}],
    [{"key": 7}],
])
def test_keyless_or_duplicate_chats_return_full_without_a_revision(live, http_port, chats):
    value = {"generatedAt": "2026-12-16T10:00:00Z", "complete": True, "chats": chats}
    live.publish(value)
    assert live._rev is None
    status, header, _enc, body = get_live(http_port, "?since=" + "b" * 32)
    assert status == 200 and header is None
    assert json.loads(body) == value


def test_plain_none_path_has_no_revision_header(live, http_port):
    value = _sample(["a"])
    live.value = value
    live._encoded_value = None  # the served value is not the published revision
    live._plain = None
    live._gzip = None
    live.completed_at = time.monotonic()
    status, header, _enc, body = get_live(http_port)
    assert status == 200 and header is None
    assert json.loads(body) == value


def test_ring_is_capped_and_pruned_by_age_and_never_drops_the_current_revision(live):
    for index in range(12):
        live.publish(_sample([f"k{index}"], title=str(index)))
    assert len(live._ring) <= server.LIVE_DELTA_RING_MAX
    assert live._rev in live._ring
    with live.condition:
        live._prune_ring_locked(time.monotonic() + server.LIVE_DELTA_RING_SECONDS + 1)
    assert list(live._ring) == [live._rev]


def test_unchanged_chat_strings_are_shared_between_revisions(live):
    live.publish(_sample(["a", "b"], title="x"))
    first = live._record
    live.publish(_sample(["a", "b"], title="x", pendingChats=1))
    second = live._record
    assert second.chats["a"] is first.chats["a"]
    assert second.top["graph"] is first.top["graph"]


def test_delta_builder_failure_leaves_the_full_sample_intact(live, http_port, monkeypatch):
    def boom(*_args, **_kwargs):
        raise RuntimeError("builder failed")

    monkeypatch.setattr(server, "_live_delta_record", boom)
    value = _sample(["a"])
    live.publish(value)
    assert live._rev is None
    status, header, _enc, body = get_live(http_port)
    assert status == 200 and header is None and json.loads(body) == value


def test_delta_is_gzip_when_the_client_accepts_it(live, http_port):
    rev1 = live.publish(_sample(["a"], title="old"))
    rev2 = live.publish(_sample(["a", "b"], title="new"))
    status, header, encoding, body = get_live(http_port, f"?since={rev1}", accept="gzip")
    assert status == 200 and header == rev2 and encoding == "gzip"
    assert json.loads(gzip.decompress(body))["delta"] is True
