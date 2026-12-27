"""The breakdown payload's job cost, chat peak, thinking share and break reloads."""

from __future__ import annotations

import pytest

from test_ledger_breakdown import NOW, Db, call, records, utc_and_fresh_cache  # noqa: F401  (autouse fixture)
from test_ledger_support import HOUR_START, ledger_guard  # noqa: F401  (autouse)

from token_tracker import ledger, ledger_model, ledger_store as store
from token_tracker.providers import ChatNames

OPUS, HAIKU = "claude-opus-5-6", "claude-haiku-5-5"


class Ledgerish(Db):
    """Db with the new columns: a thinking count and a break reload per request."""

    @staticmethod
    def observation(provider, key, *, think=None, reload=None, **kwargs):
        item = Db.observation(provider, key, **kwargs)
        item["fields"]["reasoning_output"] = think
        item["break_reload"] = reload
        return item


def payload_of(db, monkeypatch, **kwargs):
    ledger.BREAKDOWN_CACHE = ledger.BreakdownCache()
    return call(db, now=NOW, monkeypatch=monkeypatch, **kwargs)


def table(payload, name):
    return [dict(zip(payload[name + "Columns"] if name == "job" else payload[name]["columns"], row))
            for row in (payload["jobs"] if name == "job" else payload[name]["rows"])]


def rows(payload):
    return [dict(zip(payload["columns"], row)) for row in payload["rows"]]


def jobs(payload):
    """Jobs by the chat they belong to and their kind."""
    return {(payload["chats"][job["chat"]]["id"], payload["kinds"][job["kind"]]): job for job in table(payload, "job")}


def usd(model, *, inp=1000, out=100, cached=500, w5=0, w1=0, tier="standard"):
    sums = {"input_total": inp, "output_total": out, "total": inp + out, "cached_read": cached,
            "cache_write_5m": w5, "cache_write_1h": w1, "cache_write_unknown": 0, "reasoning_output": 0}
    return ledger_model.price_parts("Claude", model, tier, sums)


def test_columns_match_the_contract(tmp_path, monkeypatch):
    payload = payload_of(Ledgerish(tmp_path / "data"), monkeypatch)
    assert payload["schemaVersion"] == 1
    assert payload["columns"] == ["h", "model", "kind", "chat", "past", "requests", "tokOut", "tokNew", "tokRead",
                                  "costOut", "costNew", "costRead", "flags", "peak", "thinkTok", "thinkOf",
                                  "type", "extra"]
    assert payload["jobColumns"] == ["h", "provider", "model", "kind", "chat", "result", "high", "medium", "low",
                                     "cost", "tokens", "flags", "end"]
    assert payload["breaks"] == {"columns": ["h", "model", "kind", "chat", "past", "tokens", "cost", "count"],
                                 "rows": [], "tracked": 0, "requests": 0}


def test_two_jobs_in_one_thread_split_its_cost(tmp_path, monkeypatch):
    db = Ledgerish(tmp_path / "data")
    db.fact("Claude", "a", thread="c", model=OPUS, segment="one")
    db.fact("Claude", "b", thread="c", model=HAIKU, segment="one", out=300)
    db.fact("Claude", "c", thread="c", model=OPUS, segment="two", out=700, hour=HOUR_START + 3600)
    db.fact("Claude", "lead", thread="c", model=OPUS)
    db.segment("Claude", "one", "c", kind="build", results=[("status", "done", HOUR_START)])
    db.segment("Claude", "two", "c", kind="check", epoch=HOUR_START + 3600)
    found = jobs(payload_of(db, monkeypatch))
    build, check = found[("c", "build")], found[("c", "check")]
    assert build["cost"] == round((sum(usd(OPUS)) + sum(usd(HAIKU, out=300))) * 1e6)
    assert check["cost"] == round(sum(usd(OPUS, out=700)) * 1e6)
    assert (build["tokens"], check["tokens"]) == (1100 + 1300, 1700)
    assert (build["end"], check["end"]) == ("finished", None)


def test_mixed_priced_and_unpriced_models_and_a_job_without_facts(tmp_path, monkeypatch):
    db = Ledgerish(tmp_path / "data")
    db.fact("Claude", "a", thread="c", model=OPUS, segment="mixed")
    db.fact("Claude", "b", thread="c", model="mystery-model", segment="mixed", out=900)
    db.fact("Claude", "c", thread="d", model="mystery-model", segment="unpriced")
    db.segment("Claude", "mixed", "c")
    db.segment("Claude", "unpriced", "d")
    db.segment("Claude", "empty", "e")
    found = {chat: job for (chat, _kind), job in jobs(payload_of(db, monkeypatch)).items()}
    assert found["c"]["cost"] == round(sum(usd(OPUS)) * 1e6) and found["c"]["flags"] & ledger.FLAG_UNPRICED
    assert found["c"]["tokens"] == 1100 + 1900
    assert found["d"]["cost"] is None and found["d"]["tokens"] == 1100 and found["d"]["flags"] & ledger.FLAG_UNPRICED
    empty = [job for job in found.values() if job["model"] is None]
    assert [(job["cost"], job["tokens"], job["flags"], job["end"]) for job in empty] == [(None, None, 0, None)]


@pytest.mark.parametrize("result,end", [
    (("status", "done"), "finished"), (("verdict", "no_material_issues"), "finished"),
    (("verdict", "changes_needed"), "finished"), (("status", "partial"), "unfinished"),
    (("status", "blocked"), "unfinished"), (("verdict", "blocked"), "unfinished"), (None, None)])
def test_end_of_a_job(tmp_path, monkeypatch, result, end):
    db = Ledgerish(tmp_path / "data")
    db.fact("Claude", "a", thread="c", segment="s")
    db.segment("Claude", "s", "c", results=[(*result, HOUR_START + 5)] if result else [])
    assert [job["end"] for job in table(payload_of(db, monkeypatch), "job")] == [end]


def test_peak_is_the_chats_own_thread_and_never_codex(tmp_path, monkeypatch):
    db = Ledgerish(tmp_path / "data")
    db.fact("Claude", "small", thread="root", prompt=20_000)
    db.fact("Claude", "big", thread="root", prompt=150_000, inp=150_000)  # another price tier, same row
    db.fact("Claude", "no-size", thread="root", prompt=None)
    db.fact("Claude", "kid", thread="agent-kid", prompt=900_000, inp=900_000)
    db.fact("Claude", "unknown", thread="other", prompt=None)
    db.fact("Codex", "x", thread="cx")
    db.stage("Claude", "staged", thread="root", prompt=170_000, inp=170_000)
    names = {"Claude": ChatNames(roots={"root": "root", "agent-kid": "root"}, titles={}, agents={})}
    payload = payload_of(db, monkeypatch, names=names)
    peaks = {}
    for row in rows(payload):
        chat = payload["chats"][row["chat"]]
        peaks.setdefault((chat["provider"], chat["id"]), []).append(row["peak"])
    best = {key: max((value for value in values if value is not None), default=None) for key, values in peaks.items()}
    assert best == {("Claude", "root"): 170_000, ("Claude", "other"): None, ("Codex", "cx"): None}


def test_peak_of_a_subagent_only_row_is_null(tmp_path, monkeypatch):
    db = Ledgerish(tmp_path / "data")
    db.fact("Claude", "kid", thread="agent-kid", prompt=900_000, inp=900_000)
    names = {"Claude": ChatNames(roots={"agent-kid": "root"}, titles={}, agents={})}
    assert [row["peak"] for row in rows(payload_of(db, monkeypatch, names=names))] == [None]


def test_thinking_counts_only_requests_with_a_known_value(tmp_path, monkeypatch):
    db = Ledgerish(tmp_path / "data")
    db.fact("Claude", "known", thread="c", out=100, think=40)
    db.fact("Claude", "zero", thread="c", out=50, think=0)
    db.fact("Claude", "unknown", thread="c", out=1000)
    db.fact("Claude", "long", thread="c", out=200, think=20, inp=150_000, prompt=150_000)
    db.stage("Claude", "new", thread="c", out=10, think=5)
    db.stage("Claude", "unknown", thread="c", out=1000, merge=True)
    found = rows(payload_of(db, monkeypatch))
    assert sum(row["thinkTok"] for row in found) == 65
    assert sum(row["thinkOf"] for row in found) == 100 + 50 + 200 + 10
    assert sum(row["tokOut"] for row in found) == 1360


def test_break_cost_is_part_of_new_input_and_follows_overrides(tmp_path, monkeypatch):
    db = Ledgerish(tmp_path / "data")
    db.fact("Claude", "part", thread="c", model=OPUS, inp=10_000, cached=2000, w5=6000, reload=4000)
    db.fact("Claude", "clamped", thread="c", model=OPUS, inp=3000, cached=1000, reload=50_000)
    db.fact("Claude", "none", thread="c", model=OPUS, reload=0)
    db.fact("Claude", "untracked", thread="c", model=OPUS)
    db.fact("Claude", "unpriced", thread="d", model="mystery-model", cached=0, reload=10)
    db.fact("Codex", "x", thread="x")
    db.override("Claude", "c", "research")
    payload = payload_of(db, monkeypatch)
    assert (payload["breaks"]["tracked"], payload["breaks"]["requests"]) == (4, 5)
    found = {payload["chats"][item["chat"]]["id"]: item for item in table(payload, "breaks")}
    part = usd(OPUS, inp=10_000, cached=2000, w5=6000)[1] * 4000 / 8000
    clamped = usd(OPUS, inp=3000, cached=1000)[1]
    assert found["c"]["tokens"] == 4000 + 2000 and found["c"]["count"] == 2
    assert found["c"]["cost"] == pytest.approx((part + clamped) * 1e6, abs=1)
    assert found["d"]["cost"] is None and found["d"]["count"] == 1
    assert payload["kinds"][found["c"]["kind"]] == "research"
    new_cost = sum(row["costNew"] for row in rows(payload) if payload["chats"][row["chat"]]["id"] == "c")
    assert 0 < found["c"]["cost"] <= new_cost
    keys = {(row["h"], row["model"], row["kind"], row["chat"], row["past"]) for row in rows(payload)}
    assert {(item["h"], item["model"], item["kind"], item["chat"], item["past"])
            for item in table(payload, "breaks")} <= keys
    hidden = payload_of(db, monkeypatch, show={"Claude": False, "Codex": True})
    assert hidden["breaks"]["rows"] == [] and hidden["breaks"]["requests"] == 0


def build(tmp_path, name, *, staged):
    """The same requests, either promoted into facts or still waiting for verification."""
    db = Ledgerish(tmp_path / name)
    db.fact("Claude", "base", thread="c", model=OPUS, segment="s", out=20, cached=None, prompt=1000)
    db.fact("Claude", "kept", thread="c", model=OPUS, segment="s", reload=300, think=7)
    db.segment("Claude", "s", "c", results=[("status", "done", HOUR_START)])
    later = [("base", dict(out=900, think=400, reload=200, cached=300, inp=150_000, prompt=150_000, merge=True)),
             ("kept", dict(reload=999, think=7, merge=True)),
             ("new", dict(reload=450, think=3, out=60)),
             ("new-zero", dict(reload=0))]
    for key, extra in later:
        args = dict(thread="c", model=OPUS, segment="s", **extra)
        if staged:
            db.stage("Claude", key, **args)
        else:
            with store.transaction(db.conn) as conn:
                store.upsert_fact(conn, Ledgerish.observation("Claude", key, **args), merge=True, overrides={})
                db.bump(conn)
    return db


def test_staged_facts_give_the_same_payload_as_promoted_ones(tmp_path, monkeypatch):
    promoted = payload_of(build(tmp_path, "promoted", staged=False), monkeypatch)
    staged = payload_of(build(tmp_path, "staged", staged=True), monkeypatch)
    for name in ("models", "kinds", "chats", "rows", "jobs", "breaks"):
        assert staged[name] == promoted[name], name
    assert sum(item["count"] for item in table(staged, "breaks")) == 3


def test_extra_is_what_the_long_prompt_price_added(tmp_path, monkeypatch):
    db = Ledgerish(tmp_path / "data")
    db.fact("Claude", "short", thread="c", model=HAIKU)
    db.fact("Claude", "long", thread="c", model=HAIKU, prompt=150_000)  # the size sets Claude's tier
    db.fact("Claude", "opus", thread="c", model=OPUS)
    db.fact("Codex", "gpt", thread="x", model="gpt-6.1-terra", tier="long-context")
    db.fact("Codex", "gpt-short", thread="x", model="gpt-6.1-terra")
    db.fact("Codex", "unpriced", thread="x", model="no-such-model", tier="long-context")
    found = {}
    for row in records(payload_of(db, monkeypatch)):
        found.setdefault(row["modelId"], []).append(row)
    short, long = sorted(found[HAIKU], key=lambda row: row["extra"])
    added = sum(usd(HAIKU, tier="long-context")) - sum(usd(HAIKU))
    assert added > 0 and (short["extra"], long["extra"]) == (0, round(added * 1e6))
    assert [row["extra"] for row in found[OPUS]] == [0]
    gpt, = found["gpt-6.1-terra"]  # both tiers share this row
    sums = {"input_total": 1000, "output_total": 100, "cached_read": 500}
    long_cost, short_cost = (sum(ledger_model.price_parts("Codex", "gpt-6.1-terra", tier, sums))
                             for tier in ("long-context", "standard"))
    assert gpt["requests"] == 2 and gpt["extra"] == round((long_cost - short_cost) * 1e6) > 0
    assert [row["extra"] for row in found["no-such-model"]] == [None]
