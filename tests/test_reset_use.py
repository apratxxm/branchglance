"""Limit resets: reading them, using one, and never spending a second by accident.

Everything here is faked. The guard below fails any test that opens a socket or
starts a process.
"""
import json
import os
import socket
import subprocess
import threading
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from token_tracker import claude_identity as identity, claude_statusline as sl
from token_tracker import claude_usage_api as api, limit_reset as lr, product, providers, reset_use as ru

SECRETS = ("SENTINEL_TOKEN", "grant_secret_1", "credit-secret-1", "org-secret", "account-secret")


@pytest.fixture(autouse=True)
def no_real_connections(monkeypatch):
    attempts = []

    def refuse(*args, **kwargs):
        attempts.append(args)
        raise AssertionError("a real connection or process was attempted")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(subprocess, "Popen", refuse)
    yield
    assert attempts == []


def iso(at):
    return datetime.fromtimestamp(at, timezone.utc).isoformat()


def grant(ident="grant_secret_1", left=2, ends=None, **extra):
    value = {"id": ident, "resets_left": left, "usable_now": True, "clears": ["five_hour"], **extra}
    if ends is not None:
        value["ends_at"] = iso(ends)
    return value


def credit(ident="credit-secret-1", status="available", expires=None, **extra):
    return {"id": ident, "status": status, "resetType": "codexRateLimits", "title": "Full reset",
            "description": "Refills Codex.", "expiresAt": expires, **extra}


class FakeCodex:
    def __init__(self, world):
        self.world = world

    def request(self, method, params=None, *, timeout=None):
        world = self.world
        world.codex_calls.append((method, params))
        assert 0 < timeout <= 20
        if method == "account/read":
            if world.codex_email is None:
                return {"result": {"account": {"type": "apiKey"}}}
            return {"result": {"account": {"type": "chatgpt", "email": world.codex_email}}}
        if method == "account/rateLimits/read":
            if world.limits_fail:
                raise RuntimeError("closed")
            credits = world.credits
            total = world.total
            if total is None:
                total = len([c for c in credits or () if c["status"] == "available"])
            return {"result": {"rateLimits": {"primary": {"usedPercent": world.codex_used}},
                               "rateLimitResetCredits": {"availableCount": total, "credits": credits}}}
        assert method == "account/rateLimitResetCredit/consume"
        return world.consume(params)

    def close(self, timeout=None):
        self.world.codex_closed += 1


@pytest.fixture
def world(tmp_path, monkeypatch):
    now = time.time()
    w = SimpleNamespace(
        now=now, root=tmp_path / "state", calls=[], posts=[], codex_calls=[], logged=[], refreshed=[],
        identity=someone("account-secret", "generation", now - 100),
        eligible=True, grants=[grant()], cedar=200, profile=None, used=43,
        post=lambda payload: (True, 200, {"result": "reset"}),
        codex_email="person@example.com", credits=[credit()], total=None, codex_used=90,
        limits_fail=False, codex_closed=0, on_disk_at_send=[],
        consume=lambda params: {"result": {"outcome": "reset"}}, continues=0,
        allowed={"Claude": True, "Codex": True})
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("TOKEN_TRACKER_CLAUDE_LIVE_USAGE", "1")
    monkeypatch.setattr(identity, "current_identity", lambda: w.identity)
    monkeypatch.setattr(identity, "read_claude_code_usage", lambda *a, **k: {})
    monkeypatch.setattr(product, "state_root", lambda: w.root)
    policy = lambda name, *a: SimpleNamespace(allows=lambda action: w.allowed[name])
    monkeypatch.setattr(api, "policy_for", policy)
    monkeypatch.setattr(ru, "policy_for", policy)
    monkeypatch.setattr(sl, "_BOUND_SEEN", {})
    (tmp_path / ".credentials.json").write_text(json.dumps({"claudeAiOauth": {
        "accessToken": "SENTINEL_TOKEN_abc", "expiresAt": (now + 3600) * 1000, "scopes": ["user:profile"]}}))

    def usage(used):
        stamp = iso(now + 3600)
        return {"five_hour": {"utilization": used, "resets_at": stamp},
                "seven_day": {"utilization": used, "resets_at": stamp}}

    def request(path, token):
        w.calls.append(path)
        if path.endswith("profile"):
            if w.profile:
                return w.profile
            return 200, {}, {"account": {"uuid": w.identity.account_uuid},
                             "organization": {"uuid": w.identity.org_id}}
        if path == api.RESET_USAGE_PATH:
            if w.cedar == "raise":
                raise RuntimeError("Claude usage request failed")
            if w.cedar == "malformed":
                return 200, {}, ["nonsense"]
            body = usage(w.used)
            body["cedar_ember"] = {"eligible": w.eligible, "grants": w.grants}
            return w.cedar, {}, body
        return 200, {}, usage(w.used)

    def post(org_id, token, payload):
        w.posts.append(payload)
        w.on_disk_at_send.append(saved("claude"))
        return w.post(payload)

    def saved(provider):
        path = w.root / f"limit-reset-{provider}.json"
        return path.read_text() if path.exists() else ""

    def consume_spy(method_self, method, params=None, *, timeout=None):
        if method.endswith("consume"):
            w.on_disk_at_send.append(saved("codex"))
        return real_request(method_self, method, params, timeout=timeout)

    real_request = FakeCodex.request
    monkeypatch.setattr(FakeCodex, "request", consume_spy)
    w.saved = saved
    w.refresher = api.ClaudeUsageRefresher(w.root, clock=lambda: w.now, request=request, post=post,
                                           read_resets=True)
    monkeypatch.setattr(api, "REFRESHER", w.refresher)
    w.make = lambda: ru.ResetService(
        w.root, clock=lambda: w.now, refresher=w.refresher, codex=lambda: FakeCodex(w),
        usage=lambda provider: {"fiveHour": 43, "weekly": 43}, continues=lambda provider: w.continues,
        log=lambda *row: w.logged.append(row), refreshed=lambda: w.refreshed.append(1),
        sleep=lambda seconds: None)
    w.service = w.make()
    yield w
    if w.refresher._owner is not None:
        w.refresher._owner_context.__exit__(None, None, None)


def click(w, provider, service=None):
    service = service or w.service
    offer = service.offer(provider)
    assert offer["resets"], offer
    reply = service.use(offer["resets"][0]["token"])
    if service.follow_up:
        service.follow_up.join(5)
    return reply


def attempt(w, provider):
    text = w.saved(provider)
    entries = json.loads(text)["accounts"].values() if text else []
    found = [entry["attempt"] for entry in entries if entry["attempt"]]
    return found[0] if found else None


def notice(w, provider):
    text = w.saved(provider)
    entries = json.loads(text)["accounts"].values() if text else []
    found = [entry["notice"]["code"] for entry in entries if entry["notice"]]
    return found[0] if found else None


def _raise(error):
    raise error


def answer(w, provider, outcome):
    """Make the next send end in ``outcome``."""
    if provider == "claude":
        w.profile, w.cedar = None, 200
        posted = {"not_sent": (False, None, None), "timeout": (True, None, None),
                  "http500": (True, 500, None), "unreadable": (True, 200, None),
                  "redirect": (True, 302, None)}
        if outcome in posted:
            w.post = lambda payload: posted[outcome]
        elif outcome.startswith("http"):
            w.post = lambda payload: (True, int(outcome[4:]), None)
        elif outcome == "raises":
            w.post = lambda payload: _raise(RuntimeError("closed"))
        else:
            w.post = lambda payload: (True, 200, {"result": outcome})
        return
    w.limits_fail = False
    if outcome == "not_sent":
        # account/read works, the limits read before sending does not.
        def fail_on_use():
            w.limits_fail = True
        w.before_use = fail_on_use
    elif outcome == "timeout":
        w.consume = lambda params: _raise(TimeoutError())
    elif outcome == "method_not_found":
        w.consume = lambda params: {"error": {"code": -32601, "message": "Method not found"}}
    elif outcome == "other_error":
        w.consume = lambda params: {"error": {"code": -32000, "message": "backend failed"}}
    elif outcome == "unreadable":
        w.consume = lambda params: {"result": {}}
    else:
        w.consume = lambda params: {"result": {"outcome": outcome}}


# (provider, outcome, first status, kept after first, resumed status, kept after resumed)
TABLE = [
    ("claude", "reset", "reset", False, "reset", False),
    ("claude", "already_used", "already_used", False, "went_through", False),
    ("claude", "not_sent", "not_sent", False, "not_sent", True),
    ("claude", "http401", "sign_in", False, "sign_in", True),
    ("claude", "http403", "refused", False, "refused", True),
    ("claude", "http429", "server_cooldown", False, "server_cooldown", True),
    ("claude", "http400", "refused", False, "refused", True),
    ("claude", "http404", "refused", False, "refused", True),
    ("claude", "cooldown", "server_cooldown", False, "server_cooldown", True),
    ("claude", "not_limited", "nothing_to_reset", False, "nothing_to_reset", True),
    ("claude", "ineligible", "ineligible", False, "may_have_used", False),
    ("claude", "timeout", "unconfirmed", True, "unconfirmed", True),
    ("claude", "raises", "unconfirmed", True, "unconfirmed", True),
    ("claude", "http500", "unconfirmed", True, "unconfirmed", True),
    ("claude", "redirect", "unconfirmed", True, "unconfirmed", True),
    ("claude", "unreadable", "unconfirmed", True, "unconfirmed", True),
    ("claude", "unavailable", "unconfirmed", True, "unconfirmed", True),
    ("codex", "reset", "reset", False, "reset", False),
    ("codex", "alreadyRedeemed", "already_used", False, "went_through", False),
    ("codex", "not_sent", "not_sent", False, "not_sent", True),
    ("codex", "method_not_found", "update_codex", False, "update_codex", True),
    ("codex", "nothingToReset", "nothing_to_reset", False, "nothing_to_reset", True),
    ("codex", "noCredit", "no_credit", False, "may_have_used", False),
    ("codex", "timeout", "unconfirmed", True, "unconfirmed", True),
    ("codex", "other_error", "unconfirmed", True, "unconfirmed", True),
    ("codex", "unreadable", "unconfirmed", True, "unconfirmed", True),
]


def run(w, provider, outcome):
    answer(w, provider, outcome)
    offer = w.service.offer(provider)
    hook, w.before_use = getattr(w, "before_use", None), None
    if hook:
        hook()
    reply = w.service.use(offer["resets"][0]["token"])
    if w.service.follow_up:
        w.service.follow_up.join(5)
    w.limits_fail = False
    return reply


@pytest.mark.parametrize("provider,outcome,first,kept,_resumed,_resumed_kept", TABLE)
def test_state_table_first_send(world, provider, outcome, first, kept, _resumed, _resumed_kept):
    reply = run(world, provider, outcome)
    assert reply["status"] == first
    assert bool(attempt(world, provider)) is kept
    assert reply["resumable"] is kept
    # Codex failing its own preflight saved nothing, so there is nothing to report later.
    nothing_saved = (provider, outcome) == ("codex", "not_sent")
    assert bool(notice(world, provider)) is (not kept and not nothing_saved)
    assert world.logged == [(provider, "fiveHour" if provider == "claude" else "codex", first)]


@pytest.mark.parametrize("provider,outcome,_first,_kept,resumed,resumed_kept", TABLE)
def test_state_table_resumed(world, provider, outcome, _first, _kept, resumed, resumed_kept):
    assert run(world, provider, "timeout")["status"] == "unconfirmed"
    before = attempt(world, provider)
    offer = world.service.offer(provider)
    assert [row["resume"] for row in offer["resets"]] == [True]
    assert offer["resets"][0]["resumeText"] == ru.RESUME_TEXT
    reply = run(world, provider, outcome)
    assert reply["status"] == resumed
    assert bool(attempt(world, provider)) is resumed_kept
    if resumed_kept:
        assert attempt(world, provider) == before
        # The earlier try may have used one, so nothing here may say that none was used.
        assert "Nothing was used" not in reply["message"]
        assert ("earlier try still isn't confirmed" in reply["message"]) is (resumed != "unconfirmed")
    else:
        assert notice(world, provider) == resumed
    if provider == "claude" and outcome != "not_sent":
        assert world.posts[0] == world.posts[-1]  # same grant and request id
    if provider == "codex":
        sent = [p for m, p in world.codex_calls if m.endswith("consume")]
        assert all(params == sent[0] for params in sent)


@pytest.mark.parametrize("provider", ru.PROVIDERS)
def test_attempt_is_on_disk_and_marked_before_anything_is_sent(world, provider):
    click(world, provider)
    saved = json.loads(world.on_disk_at_send[0])["accounts"]
    (entry,) = saved.values()
    assert entry["attempt"]["maybe_sent"] is True
    assert set(entry["attempt"]) >= {"provider", "account", "item", "request_id", "kind", "expires",
                                     "count", "created", "maybe_sent"}


@pytest.mark.parametrize("provider", ru.PROVIDERS)
def test_write_failure_sends_nothing(world, provider, monkeypatch):
    offer = world.service.offer(provider)
    monkeypatch.setattr(product, "atomic_write_bytes", lambda *a, **k: _raise(OSError("full")))
    reply = world.service.use(offer["resets"][0]["token"])
    assert reply["status"] == "not_saved"
    assert world.posts == [] and not any(m.endswith("consume") for m, _ in world.codex_calls)


@pytest.mark.parametrize("provider", ru.PROVIDERS)
def test_restart_with_an_unresolved_attempt_repeats_the_same_request(world, provider):
    run(world, provider, "timeout")
    request_id = attempt(world, provider)["request_id"]
    restarted = world.make()
    answer(world, provider, "reset")
    assert click(world, provider, restarted)["status"] == "reset"
    sent = (world.posts[-1]["request_id"] if provider == "claude"
            else [p for m, p in world.codex_calls if m.endswith("consume")][-1]["idempotencyKey"])
    assert sent == request_id and attempt(world, provider) is None


def someone(name, generation, changed_at):
    return identity.Identity(name, "org-secret", generation, changed_at=changed_at,
                             fingerprint=identity.account_fingerprint(name, "org-secret"))


def switch(w, provider, name):
    if provider == "claude":
        w.identity = someone(name, "generation-" + name, w.now - 1)
    else:
        w.codex_email = name + "@example.com"


@pytest.mark.parametrize("provider", ru.PROVIDERS)
def test_account_switch_and_back_keeps_each_accounts_attempt(world, provider):
    """F23: one account's unresolved entry is never overwritten by another's."""
    switch(world, provider, "first")
    run(world, provider, "timeout")
    first = attempt(world, provider)
    switch(world, provider, "second")
    offer = world.service.offer(provider)
    assert offer["notice"] is None and [row["resume"] for row in offer["resets"]] == [False]
    answer(world, provider, "reset")
    assert click(world, provider)["status"] == "reset"
    switch(world, provider, "first")
    offer = world.service.offer(provider)
    assert [row["resume"] for row in offer["resets"]] == [True]
    assert attempt(world, provider) == first


@pytest.mark.parametrize("provider", ru.PROVIDERS)
def test_account_change_between_offer_and_use_sends_nothing(world, provider):
    offer = world.service.offer(provider)
    switch(world, provider, "other")
    reply = world.service.use(offer["resets"][0]["token"])
    assert reply["status"] == "account_changed"
    assert world.posts == [] and not any(m.endswith("consume") for m, _ in world.codex_calls)


def test_claude_profile_must_prove_the_same_account_just_before_sending(world):
    offer = world.service.offer("claude")
    world.profile = 200, {}, {"account": {"uuid": "other"}, "organization": {"uuid": "org-secret"}}
    assert world.service.use(offer["resets"][0]["token"])["status"] == "account_changed"
    assert world.posts == [] and attempt(world, "claude") is None


def test_claude_token_near_expiry_asks_for_sign_in(world, tmp_path):
    offer = world.service.offer("claude")
    (tmp_path / ".credentials.json").write_text(json.dumps({"claudeAiOauth": {
        "accessToken": "SENTINEL_TOKEN_abc", "expiresAt": (world.now + 59) * 1000,
        "scopes": ["user:profile"]}}))
    reply = world.service.use(offer["resets"][0]["token"])
    assert reply["message"] == "Open Claude Code to refresh your sign-in." and world.posts == []


@pytest.mark.parametrize("provider", ru.PROVIDERS)
def test_double_click_sends_once(world, provider):
    release, entered = threading.Event(), threading.Event()

    def slow(value):
        entered.set()
        assert release.wait(5)
        return (True, 200, {"result": "reset"}) if provider == "claude" else {"result": {"outcome": "reset"}}

    world.post = world.consume = slow
    token = world.service.offer(provider)["resets"][0]["token"]
    replies = []
    first = threading.Thread(target=lambda: replies.append(world.service.use(token)))
    first.start()
    assert entered.wait(5)
    assert world.service.use(token)["status"] == "working"
    assert world.service.offer(provider)["status"] == "working"
    assert world.service.status(provider)["message"] == "Still working."
    release.set()
    first.join(5)
    assert replies[0]["status"] == "reset"
    assert world.service.use(token)["status"] == "reset"  # later: the real result
    assert len(world.posts) + sum(m.endswith("consume") for m, _ in world.codex_calls) == 1


@pytest.mark.parametrize("provider", ru.PROVIDERS)
def test_another_process_holding_the_lock(world, provider):
    token = world.service.offer(provider)["resets"][0]["token"]
    with ru.Store(world.root, provider).lock():
        reply = world.service.use(token)
        assert reply["message"] == "Another Branchglance window is checking or using a reset."
        assert world.service.offer(provider)["status"] == "busy"
    assert world.posts == [] and attempt(world, provider) is None


@pytest.mark.parametrize("provider", ru.PROVIDERS)
def test_consent_withdrawn_before_sending(world, provider):
    token = world.service.offer(provider)["resets"][0]["token"]
    world.allowed[ru.NAMES[provider]] = False
    assert world.service.use(token)["status"] == "off"
    assert world.service.offer(provider)["status"] == "off"
    assert world.posts == [] and attempt(world, provider) is None


def test_codex_consent_withdrawn_after_sending_keeps_the_attempt(world):
    def consume(params):
        world.allowed["Codex"] = False
        return {"result": {"outcome": "reset"}}

    world.consume = consume
    assert click(world, "codex")["status"] == "unconfirmed"
    assert attempt(world, "codex")


@pytest.mark.parametrize("provider", ru.PROVIDERS)
def test_token_is_single_use_and_expires(world, provider):
    token = world.service.offer(provider)["resets"][0]["token"]
    world.now += 121
    assert world.service.use(token)["status"] == "expired_offer"
    assert world.service.use("made-up")["status"] == "expired_offer"
    older = world.service.offer(provider)["resets"][0]["token"]
    world.service.offer(provider)
    assert world.service.use(older)["status"] == "expired_offer"
    assert world.posts == []


@pytest.mark.parametrize("provider", ru.PROVIDERS)
def test_one_token_per_row_and_using_one_cancels_the_others(world, provider):
    world.grants = [grant(), grant("weekly_one", clears=["seven_day"])]
    world.credits = [credit(), credit("credit-2", title="Weekly reset")]
    rows = world.service.offer(provider)
    assert "resets" in rows, rows
    rows = rows["resets"]
    assert len(rows) == 2 and rows[0]["token"] != rows[1]["token"]
    world.service.use(rows[0]["token"])
    assert world.service.use(rows[1]["token"])["status"] == "expired_offer"
    assert len(world.posts) + sum(m.endswith("consume") for m, _ in world.codex_calls) == 1


# --- ending rules (F20, F22) ----------------------------------------------

@pytest.mark.parametrize("change,ends", [
    (lambda w: setattr(w, "grants", []), "gone"),
    (lambda w: setattr(w, "grants", [grant(left=1)]), "gone"),
    (lambda w: setattr(w, "grants", [grant(paused=True)]), None),
    (lambda w: setattr(w, "grants", [grant(usable_now=False)]), None),
    (lambda w: setattr(w, "grants", [grant(), {"id": "BAD ID"}]), None),
    (lambda w: setattr(w, "grants", "nonsense"), None),
    (lambda w: (setattr(w, "grants", []), setattr(w, "eligible", False)), None),
    (lambda w: (setattr(w, "grants", []), setattr(w, "cedar", 503)), None),
    (lambda w: (setattr(w, "grants", []), setattr(w, "cedar", "raise")), None),
])
def test_claude_ending_rules(world, change, ends):
    run(world, "claude", "timeout")
    world.cedar = 200
    change(world)
    offer = world.service.offer("claude")
    if ends:
        assert offer["notice"]["code"] == ends and attempt(world, "claude") is None
        assert offer["notice"]["message"] == (
            "This reset is no longer available. Your last try or another app used it.")
    else:
        assert offer["notice"] is None and attempt(world, "claude")


@pytest.mark.parametrize("credits,total,ends", [
    ([credit(status="redeemed")], 0, "gone"),
    ([credit(status="redeeming")], 0, None),
    ([credit(status="unknown")], 0, None),
    ([credit()], 1, None),
    ([credit(status="available")], 0, None),      # the total alone settles nothing
    ([credit("credit-2")], 1, "gone"),
    ([], 0, "gone"),
    ([credit("credit-2")], 2, None),             # a partial list proves nothing
    (None, 0, None),
    ([credit("credit-2"), {"status": "available"}], 1, None),
])
def test_codex_ending_rules(world, credits, total, ends):
    run(world, "codex", "timeout")
    world.credits, world.total = credits, total
    offer = world.service.offer("codex")
    assert (offer["notice"] or {}).get("code") == ends
    assert bool(attempt(world, "codex")) is (ends is None)


@pytest.mark.parametrize("status", ["redeeming", "redeemed", "unknown"])
def test_codex_resume_skips_the_still_available_check(world, status):
    """F22: the saved request is repeated even when the list no longer says available."""
    run(world, "codex", "timeout")
    if status == "redeemed":
        token = world.service.offer("codex")["resets"][0]["token"]
        world.credits = [credit(status=status)]
    else:
        world.credits = [credit(status=status)]
        token = world.service.offer("codex")["resets"][0]["token"]
    answer(world, "codex", "alreadyRedeemed")
    assert world.service.use(token)["status"] == "went_through"


def test_codex_first_send_needs_the_credit_still_available(world):
    token = world.service.offer("codex")["resets"][0]["token"]
    world.credits = [credit(status="redeemed")]
    assert world.service.use(token)["status"] == "credit_gone"
    assert not any(m.endswith("consume") for m, _ in world.codex_calls)


@pytest.mark.parametrize("provider", ru.PROVIDERS)
def test_expired_grant_ends_the_attempt_and_the_notice_waits_to_be_acknowledged(world, provider):
    """F20: saved, shown before "Use reset" on every offer until the page acknowledges it."""
    world.grants = [grant(ends=world.now + 600)]
    world.credits = [credit(expires=world.now + 600)]
    run(world, provider, "timeout")
    world.now += 601
    world.grants = [grant(ends=world.now + 600)]
    world.credits = [credit("credit-2")]
    offer = world.service.offer(provider)
    assert offer["notice"]["message"] == "Your last try was never confirmed. It may have been used."
    assert attempt(world, provider) is None
    restarted = world.make()
    again = restarted.offer(provider)
    assert again["notice"]["id"] == offer["notice"]["id"]
    assert restarted.acknowledge(provider, "wrong")["ok"] and notice(world, provider)
    restarted.manage({"action": "acknowledge", "provider": provider, "notice": offer["notice"]["id"]})
    assert restarted.offer(provider)["notice"] is None


@pytest.mark.parametrize("provider", ru.PROVIDERS)
def test_an_unacknowledged_outcome_is_a_saved_notice(world, provider):
    reply = click(world, provider)
    assert reply["notice"] and world.make().offer(provider)["notice"]["code"] == "reset"


@pytest.mark.parametrize("provider", ru.PROVIDERS)
def test_stop_retrying(world, provider):
    run(world, provider, "timeout")
    row = world.service.offer(provider)["resets"][0]
    assert row["stopWarning"] == "It may already have been used. A new try could use another reset."
    reply = world.service.manage({"action": "stop", "token": row["token"]})
    assert reply["status"] == "stopped" and attempt(world, provider) is None
    offer = world.service.offer(provider)
    assert offer["notice"]["code"] == "stopped" and not offer["resets"][0]["resume"]
    fresh = offer["resets"][0]["token"]
    assert world.service.stop_retrying(fresh)["status"] == "expired_offer"


# --- F21 -------------------------------------------------------------------

@pytest.mark.parametrize("provider", ru.PROVIDERS)
def test_a_token_that_does_not_resume_the_kept_attempt_is_refused(world, provider):
    token = world.service.offer(provider)["resets"][0]["token"]
    other = world.make()
    run_other = world.service
    world.service = other
    run(world, provider, "timeout")
    world.service = run_other
    sends = len(world.posts) + sum(m.endswith("consume") for m, _ in world.codex_calls)
    reply = world.service.use(token)
    assert reply["status"] == "stale" and reply["offer"]["resets"][0]["resume"] is True
    assert len(world.posts) + sum(m.endswith("consume") for m, _ in world.codex_calls) == sends


@pytest.mark.parametrize("provider", ru.PROVIDERS)
def test_a_token_made_before_a_notice_is_refused(world, provider):
    token = world.service.offer(provider)["resets"][0]["token"]
    click(world, provider, world.make())
    reply = world.service.use(token)
    assert reply["status"] == "stale" and reply["offer"]["notice"]["code"] == "reset"


@pytest.mark.parametrize("provider", ru.PROVIDERS)
def test_a_resume_token_whose_attempt_is_gone_is_refused(world, provider):
    run(world, provider, "timeout")
    token = world.service.offer(provider)["resets"][0]["token"]
    other = world.make()
    other.manage({"action": "stop", "token": other.offer(provider)["resets"][0]["token"]})
    assert world.service.use(token)["status"] == "stale"


# --- F23, F24 --------------------------------------------------------------

@pytest.mark.parametrize("content", [b"{", b"[]", b'{"accounts": []}',
                                     b'{"accounts": {"a": {"attempt": {"item": 1}}}}'])
@pytest.mark.parametrize("provider", ru.PROVIDERS)
def test_an_unreadable_store_refuses_until_cleared(world, provider, content):
    token = world.service.offer(provider)["resets"][0]["token"]
    path = world.root / f"limit-reset-{provider}.json"
    path.write_bytes(content)
    assert world.service.use(token)["status"] == "unreadable"
    offer = world.service.offer(provider)
    assert offer["status"] == "unreadable" and offer["resets"] == [] and offer["clearWarning"]
    assert world.service.acknowledge(provider, "x")["status"] == "unreadable"
    assert path.read_bytes() == content and world.posts == []
    assert world.service.manage({"action": "clear", "provider": provider})["status"] == "cleared"
    assert world.service.offer(provider)["status"] == "ready"
    assert world.service.clear_unreadable(provider)["status"] == "stale"


def test_claude_icon_stays_while_an_attempt_or_notice_exists(world):
    run(world, "claude", "timeout")
    world.grants = [grant(paused=True)]
    world.service.offer("claude")
    shown = ru.claude_public(world.identity, now=world.now)
    assert shown == {"available": 0, "items": [], "canUse": ru.sys.platform != "darwin", "pending": True}
    world.grants = []
    world.service.offer("claude")  # settles into a notice; still shown
    assert ru.claude_public(world.identity, now=world.now)["pending"] is True
    switch(world, "claude", "other")
    assert ru.claude_public(world.identity, now=world.now) is None


def test_codex_icon_stays_while_an_attempt_exists(world):
    run(world, "codex", "timeout")
    asked = []
    mine = ru.codex_account_key({"result": {"account": {"type": "chatgpt", "email": world.codex_email}}})

    def account(key=mine):
        asked.append(1)
        return key

    empty = {"available": 0, "items": []}
    shown = ru.codex_public(empty, {}, account)
    assert shown == {**empty, "canUse": ru.sys.platform != "darwin", "pending": True} and asked
    assert ru.codex_public(None, {}, account)["pending"] is True
    assert ru.codex_public(None, {}, lambda: None)["pending"] is True
    assert ru.codex_public(None, {}, lambda: "someone-else") is None


def test_codex_account_is_not_asked_without_a_saved_entry(world):
    limits = {"rateLimitResetCredits": {"availableCount": 1, "credits": [credit()]}}
    banked = providers._banked_resets(limits)
    shown = ru.codex_public(banked, limits, lambda: pytest.fail("not needed"))
    assert shown["available"] == 1 and shown["canUse"] is (ru.sys.platform != "darwin") and shown["pending"] is False


def test_mac_shows_a_count_only(world, monkeypatch):
    monkeypatch.setattr(ru.sys, "platform", "darwin")
    limits = {"rateLimitResetCredits": {"availableCount": 1, "credits": [credit()]}}
    assert ru.codex_public(providers._banked_resets(limits), limits, None)["canUse"] is False


def test_count_without_details_cannot_be_used(world):
    world.credits, world.total = None, 3
    offer = world.service.offer("codex")
    assert offer["resets"] == [] and offer["count"] == 3 and offer["status"] == "none"
    limits = {"rateLimitResetCredits": {"availableCount": 3, "credits": None}}
    banked = providers._banked_resets(limits)
    assert banked == {"available": 3, "items": []}
    assert ru.codex_public(banked, limits, None)["canUse"] is False


def test_codex_without_a_chatgpt_account_offers_nothing(world):
    run(world, "codex", "timeout")
    before = attempt(world, "codex")
    world.codex_email, world.credits = None, []
    offer = world.service.offer("codex")
    assert offer["status"] == "codex_sign_in" and offer["resets"] == []
    assert attempt(world, "codex") == before and world.codex_closed


# --- kinds and offer details ------------------------------------------------

@pytest.mark.parametrize("extra,kind", [
    ({"gives_back_weekly": True, "type": "full"}, "fable"),
    ({"type": "session", "clears": ["seven_day"]}, "fiveHour"),
    ({"type": "weekly"}, "weekly"),
    ({"type": "full"}, "full"),
    ({"clears": ["five_hour"]}, "fiveHour"),
    ({"clears": ["seven_day", "seven_day_opus"]}, "weekly"),
    ({"clears": ["five_hour", "seven_day"]}, "full"),
    ({"clears": ["something_new"]}, None),
    ({"clears": []}, None),
])
def test_claude_kinds(extra, kind):
    block = {"eligible": True, "grants": [grant(**{"clears": None, **extra})]}
    rows, count, _ = ru.claude_grants(block, time.time())
    assert [row["kind"] for row in rows] == ([kind] if kind else [])
    assert count == 2  # an unknown kind is still counted


@pytest.mark.parametrize("extra", [{"paused": True}, {"usable_now": False}, {"left": 0},
                                   {"ends": 1}, {"ends_at": "soon"}])
def test_claude_unusable_grants_are_not_offered(extra):
    block = {"eligible": True, "grants": [grant(**extra)]}
    assert ru.claude_grants(block, time.time())[:2] == ([], 0)
    assert ru.claude_grants({"eligible": False, "grants": [grant()]}, time.time())[:2] == ([], 0)


def test_offer_reply(world):
    world.continues = 2
    world.grants = [grant(ends=world.now + 600), grant("fable_1", gives_back_weekly=True)]
    offer = world.service.offer("claude")
    assert offer["status"] == "ready" and offer["continues"] == 2
    assert offer["usage"] == {"fiveHour": 43, "weekly": 43}
    rows = {row["kind"]: row for row in offer["resets"]}
    assert rows["fiveHour"]["left"] == 2 and rows["fiveHour"]["expiresAt"] == pytest.approx(world.now + 600)
    assert rows["fable"]["text"] == "Refills your Fable allowance; doesn't reset your whole week."


def test_offer_during_the_shared_cooldown(world):
    world.cedar = 429
    offer = world.service.offer("claude")
    assert offer["status"] == "cooldown" and offer["resets"] == [] and offer["retryAt"] > world.now
    assert offer["message"] == "Try again at " + time.strftime("%H:%M", time.localtime(offer["retryAt"])) + "."


def test_claude_429_on_use_leaves_polling_alone(world):
    answer(world, "claude", "http429")
    click(world, "claude")
    assert world.refresher._retry_until == 0 and world.refresher._rejected is None
    offer = world.service.offer("claude")
    reply = world.service.use(offer["resets"][0]["token"])
    assert reply["status"] == "cooldown" and len(world.posts) == 1


def test_after_a_confirmed_use_usage_is_read_until_it_drops(world):
    def post(payload):
        world.used = 1
        return True, 200, {"result": "reset"}

    world.post = post
    token = world.service.offer("claude")["resets"][0]["token"]
    before = len(world.calls)
    world.service.use(token)
    world.service.follow_up.join(5)
    assert [path for path in world.calls[before:] if "usage" in path] == [api.RESET_USAGE_PATH]
    assert world.refreshed == [1]
    assert world.refresher.read(world.identity)["five_hour"]["used_percentage"] == 1


def test_after_a_confirmed_use_at_most_three_forced_reads(world):
    token = world.service.offer("claude")["resets"][0]["token"]
    before = len(world.calls)
    world.service.use(token)
    world.service.follow_up.join(5)
    assert len([path for path in world.calls[before:] if "usage" in path]) == 3
    assert world.refreshed == [1]


@pytest.mark.parametrize("request_", [None, "x", {}, {"action": "nope"}, {"action": "status"},
                                      {"action": "acknowledge", "provider": "claude", "notice": 4},
                                      {"action": "clear", "provider": "gemini"}])
def test_bad_requests(world, request_):
    assert world.service.manage(request_)["ok"] is False
    assert world.service.offer("gemini")["ok"] is False


def test_status_is_only_shown_to_the_same_claude_account(world):
    click(world, "claude")
    assert world.service.status("claude")["status"] == "reset"
    switch(world, "claude", "other")
    assert world.service.status("claude")["status"] == "idle"


# --- reading ----------------------------------------------------------------

@pytest.mark.parametrize("failure", [403, 500, 503, "raise", "malformed"])
def test_polling_is_unchanged_when_the_reset_read_fails(world, failure):
    world.cedar = failure
    assert world.refresher.acquire()
    world.refresher.poll()
    assert world.calls == ["/api/oauth/profile", api.RESET_USAGE_PATH, "/api/oauth/usage"]
    assert world.refresher.read(world.identity)["five_hour"]["used_percentage"] == 43
    assert world.refresher.read_resets(world.identity) is None
    assert (world.refresher._failures, world.refresher._retry_until, world.refresher._rejected) == (0, 0, None)
    assert 165 <= world.refresher._next - world.now <= 195


def test_resets_are_read_when_due_and_usage_alone_otherwise(world):
    assert world.refresher.acquire()
    world.refresher.poll()
    world.now += 200
    world.refresher.poll()
    assert world.calls[-2:] == [api.RESET_USAGE_PATH, "/api/oauth/usage"]
    assert world.refresher.read_resets(world.identity)
    world.now += 1700
    world.refresher.poll()
    assert world.calls[-1] == api.RESET_USAGE_PATH


def test_reset_read_429_sets_the_shared_cooldown(world):
    world.cedar = 429
    assert world.refresher.acquire()
    world.refresher.poll()
    assert world.refresher._retry_until > world.now and world.calls[-1] == api.RESET_USAGE_PATH


def test_reset_reply_without_usage_fetches_plain_usage(world):
    real = world.refresher.request

    def request(path, token):
        if path == api.RESET_USAGE_PATH:
            world.calls.append(path)
            return 200, {}, {"cedar_ember": {"eligible": True, "grants": world.grants}}
        return real(path, token)

    world.refresher.request = request
    assert world.refresher.acquire()
    world.refresher.poll()
    assert world.calls[-2:] == [api.RESET_USAGE_PATH, "/api/oauth/usage"]
    assert world.refresher.read_resets(world.identity)
    assert world.refresher.read(world.identity)


@pytest.mark.parametrize("ends_in", [3600, 18000, None], ids=["same-reset-time", "new-reset-time", "no-reset-time"])
def test_a_used_reset_drops_both_figures_and_older_readings_stay_down(world, monkeypatch, ends_in):
    """The poll's own reading, through merge_usage: 90% drops at once and cannot come back."""
    reset_at = world.now + ends_in if ends_in else None

    def reading(used, at, resets_at):
        window = {"used_percentage": used, "resets_at": resets_at, "receivedAt": at}
        return {"five_hour": dict(window), "seven_day": dict(window)}

    def shown(*bound, idle=None):
        monkeypatch.setattr(sl, "read", lambda path, *a, **kw: idle if idle and path == "idle" else {})
        merged = sl.merge_usage(dict.fromkeys(("fiveHour", "weekly", "fiveHourPercent",
                                               "weeklyPercent", "observedAt")),
                                paths=["idle"], now=world.now, identity_fingerprint=world.identity.fingerprint,
                                identity_generation="generation", org_id="org-secret",
                                extra_samples=list(bound))
        return merged["fiveHourPercent"], merged["weeklyPercent"]

    older = reading(90, world.now - 60, world.now + 3600)
    window = {"utilization": 0, "resets_at": iso(reset_at) if reset_at else None}
    world.refresher.request = lambda path, token: (200, {}, (
        {"account": {"uuid": "account-secret"}, "organization": {"uuid": "org-secret"}}
        if path.endswith("profile") else {"five_hour": window, "seven_day": window}))
    assert shown(older) == (90, 90)
    assert world.refresher.acquire()
    world.refresher.poll()
    polled = world.refresher.read(world.identity)
    assert shown(older, polled) == (0, 0)
    assert shown(older) == (0, 0)  # an older bound reading, after the poll's own is gone
    assert shown(idle=reading(90, world.now - 5, world.now + 3600)) == (0, 0)  # an idle status line


def test_claude_snapshot_carries_the_count_and_no_ids(world, tmp_path, monkeypatch):
    monkeypatch.setattr(sl, "read", lambda *a, **k: {})
    monkeypatch.setattr(providers.ClaudeDesktopProvider, "_usage", lambda self: ([], {}))
    world.grants = [grant(ends=world.now + 600)]
    assert world.refresher.acquire()
    world.refresher.poll()
    result = providers.ClaudeLimitsProvider(str(tmp_path)).snapshot()
    assert result["bankedResets"] == {
        "available": 2, "canUse": ru.sys.platform != "darwin", "pending": False,
        "items": [{"title": "5-hour reset", "expiresAt": pytest.approx(world.now + 600), "count": 2}]}
    assert not any(secret in json.dumps(result) for secret in SECRETS)


def test_each_grant_is_its_own_item_with_what_it_holds(world):
    world.grants = [grant("a", 2, world.now + 600), grant("b", 1, world.now + 9000),
                    grant("c", 3, clears=["something_new"])]
    assert world.refresher.acquire()
    world.refresher.poll()
    shown = ru.claude_public(world.identity, refresher=world.refresher, root=world.root, now=world.now)
    assert shown["available"] == 6
    assert [(item["title"], item["count"]) for item in shown["items"]] == [
        ("5-hour reset", 2), ("5-hour reset", 1), ("Limit reset", 3)]


@pytest.mark.parametrize("verified,expected", [(True, {"fiveHour": 7, "weekly": None}), (False, {}), (None, {})])
def test_the_panel_shows_only_the_verified_accounts_overlaid_usage(monkeypatch, verified, expected):
    from token_tracker import widget
    claude = {"name": "Claude", "identityVerified": True, "fiveHour": {"percent": 90}}
    monkeypatch.setattr(widget.CACHE, "get_background", lambda: {"providers": [claude, {
        "name": "Codex", "fiveHour": {"percent": 3}, "weekly": {"percent": 4}}]})
    monkeypatch.setattr(widget.FAST_CLAUDE_LIMITS, "overlay", lambda snapshot: {"providers": [
        {**claude, "identityVerified": verified, "fiveHour": {"percent": 7}}, *snapshot["providers"][1:]]})
    assert widget._reset_usage("claude") == expected
    assert widget._reset_usage("codex") == {"fiveHour": 3, "weekly": 4}
    monkeypatch.setattr(widget.CACHE, "get_background", lambda: None)
    assert widget._reset_usage("claude") == {}


@pytest.mark.parametrize("building", [False, True])
@pytest.mark.parametrize("quitting", [False, True])
def test_after_a_use_the_page_reads_the_rebuilt_snapshot(monkeypatch, quitting, building):
    from token_tracker import widget
    seen = []
    app = widget.WidgetApp.__new__(widget.WidgetApp)
    app.quitting = quitting
    app.window = SimpleNamespace(evaluate_js=lambda script: seen.append(script))
    monkeypatch.setattr(widget.CACHE, "get", lambda **kw: seen.append(kw))
    monkeypatch.setattr(widget.CACHE, "building", building)
    app._show_after_reset()
    builds = 1 + building  # one already running started too early to count
    assert seen[:builds] == [{"force": True}] * builds  # finished before the page asks for it
    assert ["tokenTrackerRefresh" in script for script in seen[builds:]] == ([] if quitting else [True])


def test_an_unverified_snapshot_drops_the_count():
    from token_tracker import server
    value = {"providers": [{"name": "Claude", "identityVerified": False, "bankedResets": {"available": 1}}]}
    assert "bankedResets" not in server.SnapshotCache._egress(value, {})["providers"][0]


# --- nothing private leaves -------------------------------------------------

def test_no_ids_or_tokens_in_replies_log_snapshot_or_report(world, tmp_path):
    from token_tracker import debug_report
    watcher = lr.LimitResetService(sources={}, senders={}, state_path=tmp_path / "s.json",
                                   log_path=tmp_path / "limit-reset.jsonl")
    world.service.log = watcher.record_reset_use
    replies = []
    for provider in ru.PROVIDERS:
        replies += [world.service.offer(provider), run(world, provider, "timeout"),
                    world.service.offer(provider), world.service.status(provider),
                    run(world, provider, "reset"), world.service.offer(provider)]
    log = (tmp_path / "limit-reset.jsonl").read_text()
    rows = [json.loads(line) for line in log.splitlines()]
    assert [set(row) for row in rows] == [{"at", "provider", "event", "kind", "outcome"}] * 4
    limits = {"rateLimitResetCredits": {"availableCount": 1, "credits": [credit()]}}
    banked = ru.codex_public(providers._banked_resets(limits), limits, lambda: None)
    public = json.dumps([replies, banked, ru.claude_public(world.identity, now=world.now),
                         world.logged]) + log + json.dumps(watcher.status(), default=str)
    request_ids = [payload["request_id"] for payload in world.posts]
    request_ids += [p["idempotencyKey"] for m, p in world.codex_calls if m.endswith("consume")]
    for secret in (*SECRETS, *request_ids, world.identity.fingerprint, "person@example.com"):
        assert secret not in public
    assert "token_tracker.reset_use" in debug_report.COMPONENTS


# --- the one POST -----------------------------------------------------------

class FakeSocket:
    def __init__(self, reply=b"", on_send=None):
        self.sent = bytearray()
        self.reply = reply
        self.on_send = on_send

    def sendall(self, data):
        if self.on_send:
            self.on_send()
        self.sent.extend(data)

    def makefile(self, *args, **kwargs):
        import io
        return io.BytesIO(self.reply)

    def settimeout(self, value):
        pass

    def shutdown(self, how):
        pass

    def close(self):
        pass


def response(status=200, body=b'{"result":"reset"}', headers=b""):
    return (b"HTTP/1.1 %d X\r\n" % status + headers
            + b"Content-Length: %d\r\n\r\n" % len(body) + body)


def fake_connect(monkeypatch, sock):
    monkeypatch.setattr(api._ResetConnection, "connect", lambda self: setattr(self, "sock", sock))


PAYLOAD = {"program": "cedar_ember", "grant_id": "g", "request_id": "r"}


def test_post_sends_one_branchglance_request(world, monkeypatch):
    sock = FakeSocket(response())
    fake_connect(monkeypatch, sock)
    assert api._post_reset("org/../x", "SENTINEL_TOKEN_abc", PAYLOAD) == (True, 200, {"result": "reset"})
    sent = sock.sent.decode()
    assert sent.startswith("POST /api/organizations/org%2F..%2Fx/reset_rate_limits HTTP/1.1")
    assert "User-Agent: Branchglance/" + product.VERSION in sent and "claude-cli" not in sent
    assert "anthropic-beta: oauth-2025-04-20" in sent and json.loads(sent.split("\r\n\r\n")[1]) == PAYLOAD
    assert not api._active_connections


def test_post_does_not_follow_a_redirect(world, monkeypatch):
    sock = FakeSocket(response(302, b"", b"Location: https://example.com/\r\n"))
    fake_connect(monkeypatch, sock)
    assert api._post_reset("o", "t", PAYLOAD) == (True, 302, None)


def test_post_that_never_connects_was_not_transmitted(world, monkeypatch):
    monkeypatch.setattr(api._ResetConnection, "connect", lambda self: _raise(OSError("no network")))
    assert api._post_reset("o", "t", PAYLOAD) == (False, None, None)
    world.allowed["Claude"] = False
    assert api._post_reset("o", "t", PAYLOAD) == (False, None, None)


@pytest.mark.parametrize("how", ["send", "consent", "closing"])
def test_post_interrupted_after_transmission_began(world, monkeypatch, how):
    def interrupt():
        if how == "send":
            raise OSError("reset by peer")

    sock = FakeSocket(response(), interrupt)
    if how != "send":
        real = sock.makefile

        def makefile(*args):
            if how == "consent":
                world.allowed["Claude"] = False
            else:
                api._revoke_transports()
            return real(*args)

        sock.makefile = makefile
    fake_connect(monkeypatch, sock)
    assert api._post_reset("o", "t", PAYLOAD) == (True, None, None)


def test_the_shared_refresher_reads_resets_and_others_do_not():
    assert api.REFRESHER._reads_resets is True
    assert api.ClaudeUsageRefresher()._reads_resets is False


# --- the bridge -------------------------------------------------------------

def test_bridge_operations_need_a_current_receipt(world):
    from token_tracker import widget
    trusted = "http://127.0.0.1:8765/runway.html"
    authority = widget.BridgeAuthority({"/runway.html"})
    window = object()
    authority.install(window)
    authority.enable(8765)
    authority.install(window)
    authority.activate(window, None, trusted)
    authority.begin_navigation(trusted, 1)
    authority.complete_navigation(1, True, trusted)
    app = widget.WidgetApp.__new__(widget.WidgetApp)
    app.quitting, app._bridge_authority, app.window = False, authority, window
    app.resets = world.service
    plain = widget.WindowApi(None, None, None)
    for operation, value in (("reset_offer", "claude"), ("reset_use", "t"), ("reset_manage", {})):
        assert operation in widget._RECEIPTED_OPERATIONS and operation in widget.BRIDGE_REFUSAL_DEADLINES
        assert getattr(plain, operation)(value)["ok"] is False
    def receipt(operation):
        return authority.receive(window, operation, trusted, trusted, widget._MAIN_BRIDGE_OPERATIONS)
    offer = app.reset_offer("claude", receipt("reset_offer"), window)
    assert offer["status"] == "ready"
    assert app.reset_use(offer["resets"][0]["token"], receipt("reset_offer"), window)["ok"] is False
    assert world.posts == []
    assert app.reset_use(offer["resets"][0]["token"], receipt("reset_use"), window)["status"] == "reset"
    world.service.follow_up.join(5)
    assert app.reset_manage({"action": "status", "provider": "claude"},
                            receipt("reset_manage"), window)["status"] == "reset"
    stale = receipt("reset_offer")
    authority.begin_navigation(trusted, 1)
    assert app.reset_offer("claude", stale, window)["ok"] is False


def test_continue_count_is_for_an_armed_codex_continue():
    from token_tracker import widget
    app = widget.WidgetApp.__new__(widget.WidgetApp)
    action = {"mode": "continue", "armed": True, "threadIds": ["a", "b"]}
    app.limit_reset = SimpleNamespace(get_reset_action=lambda: action)
    assert app._reset_continues("codex") == 2 and app._reset_continues("claude") == 0
    action["armed"] = False
    assert app._reset_continues("codex") == 0


@pytest.mark.parametrize("oauth", [{"expiresAt": 1}, {"scopes": ["user:inference"]}])
def test_an_unusable_claude_sign_in_says_so_when_the_panel_opens(world, tmp_path, oauth):
    (tmp_path / ".credentials.json").write_text(json.dumps({"claudeAiOauth": {
        "accessToken": "SENTINEL_TOKEN_abc", "expiresAt": (world.now + 3600) * 1000,
        "scopes": ["user:profile"], **oauth}}))
    offer = world.service.offer("claude")
    assert offer["status"] == "sign_in" and offer["message"] == "Open Claude Code to refresh your sign-in."
    assert world.calls == [] and world.posts == []


def test_a_failed_unlock_does_not_hide_the_outcome(world, monkeypatch):
    offer = world.service.offer("claude")
    if os.name == "nt":
        import msvcrt as module
        name, unlock = "locking", module.LK_UNLCK
    else:
        import fcntl as module
        name, unlock = "flock", module.LOCK_UN
    real = getattr(module, name)

    def fail_unlock(handle, mode, *rest):
        if mode == unlock:
            raise OSError("unlock failed")
        return real(handle, mode, *rest)

    monkeypatch.setattr(module, name, fail_unlock)
    assert world.service.use(offer["resets"][0]["token"])["status"] == "reset"
    assert len(world.posts) == 1


def test_a_failed_raw_codex_request_drops_the_connection(monkeypatch):
    from token_tracker.codex_client import CodexAppServer
    server, dropped = CodexAppServer.__new__(CodexAppServer), []
    server.executable, server.timeout, server._persistent_lock = "codex", 5, threading.Lock()

    def fail():
        raise RuntimeError("initialize timed out")

    monkeypatch.setattr(server, "_ensure_persistent", lambda: None)
    monkeypatch.setattr(server, "_initialize_persistent", fail)
    monkeypatch.setattr(server, "_discard_persistent", lambda: dropped.append(True))
    with pytest.raises(RuntimeError):
        server.request("account/read")
    assert dropped == [True]
