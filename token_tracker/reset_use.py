"""Offer and use a limit reset the provider granted, without spending a second one by accident.

A use is saved to disk before it is sent and stays there until its result is known,
so a lost reply, a crash or a restart can only repeat the same request. Grant,
credit, organization and request ids stay in this module and in that file: they
never reach a page, a log, a report or the snapshot.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import re
import secrets
import sys
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

from . import claude_identity, claude_statusline, claude_usage_api, product
from .codex_client import CodexAppServer
from .provider_policy import policy_for

PROVIDERS = ("claude", "codex")
NAMES = {"claude": "Claude", "codex": "Codex"}
TOKEN_SECONDS = 120
CODEX_DEADLINE = 45.0
CODEX_REQUEST_TIMEOUT = 20.0

KINDS = {
    "fiveHour": ("5-hour reset", "Refills your 5-hour limit."),
    "weekly": ("Weekly reset", "Refills your weekly limit."),
    "full": ("Full reset", "Refills your 5-hour and weekly limits."),
    "fable": ("Fable reset", "Refills your Fable allowance; doesn't reset your whole week."),
}

MESSAGES = {
    "ready": "",
    "none": "No resets you can use right now.",
    "working": "Still working.",
    "busy": "Another Branchglance window is checking or using a reset.",
    "unreadable": "The saved reset record can't be read, so resets are paused.",
    "unavailable": "Couldn't read resets right now.",
    "off": "This is turned off, so nothing was sent.",
    "sign_in": "Open Claude Code to refresh your sign-in.",
    "codex_sign_in": "Sign in to Codex with ChatGPT to use resets here.",
    "account_changed": "Your account changed. Check the resets again.",
    "cooldown": "Try again at {time}.",
    "expired_offer": "That took too long. Check the resets again.",
    "stale": "Something changed. Check the resets again.",
    "reset": "Limit reset used.",
    "already_used": "This reset was already used.",
    "went_through": "Your earlier try went through.",
    "not_sent": "Not sent. Nothing was used.",
    "not_saved": "Couldn't save the request, so nothing was sent.",
    "unreachable": "Couldn't check your account with {name}, so nothing was sent.",
    "credit_gone": "That reset is no longer available. Nothing was sent.",
    "unconfirmed": "Couldn't confirm it. The reset may have been used.",
    "refused": "{name} refused the request.",
    "nothing_to_reset": "There's nothing to reset right now.",
    "server_cooldown": "{name} says to wait before using a reset.",
    "update_codex": "Update Codex to use resets here.",
    "ineligible": "This reset isn't available to your account.",
    "no_credit": "Codex says this reset isn't available.",
    "may_have_used": "It may already have been used.",
    "gone": "This reset is no longer available. Your last try or another app used it.",
    "expired": "Your last try was never confirmed. It may have been used.",
    "stopped": "Stopped retrying. The reset may already have been used.",
    "cleared": "Cleared.",
    "acknowledged": "",
    "idle": "",
    "bad_request": "That request wasn't understood.",
}
RESUME_TEXT = ("Your last try wasn't confirmed. This repeats the same request, "
               "so it shouldn't use a second reset.")
STOP_WARNING = "It may already have been used. A new try could use another reset."
CLEAR_WARNING = "Clearing it forgets any unfinished try. A new try could use another reset."


class Unreadable(Exception):
    pass


class Busy(Exception):
    pass


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def _parse_time(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.timestamp() if parsed.tzinfo else None
    except (ValueError, OverflowError, OSError):
        return None


def _text(value, limit):
    return " ".join(str(value).split())[:limit] if isinstance(value, str) else ""


class Store:
    """One provider's saved attempts and notices, keyed by account."""

    def __init__(self, root, provider):
        self.root = Path(root)
        self.path = self.root / f"limit-reset-{provider}.json"
        self.lock_path = self.root / f"limit-reset-{provider}.lock"

    def read(self):
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            return {}
        except OSError as exc:
            raise Unreadable() from exc
        try:
            accounts = json.loads(raw)["accounts"]
            for entry in accounts.values():
                attempt, notice = entry.get("attempt"), entry.get("notice")
                if attempt is not None and not (
                        (attempt.get("expires") is None or _finite(attempt["expires"]))
                        and all(isinstance(attempt[key], str) and attempt[key]
                            for key in ("item", "request_id", "kind"))
                        and _finite(attempt["created"]) and type(attempt["count"]) is int):
                    raise Unreadable()
                if notice is not None and not (isinstance(notice["id"], str)
                                               and isinstance(notice["code"], str)):
                    raise Unreadable()
            return accounts
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
            raise Unreadable() from exc

    def write(self, accounts):
        kept = {key: entry for key, entry in accounts.items()
                if entry.get("attempt") or entry.get("notice")}
        product.atomic_write_bytes(self.path, json.dumps({"version": 1, "accounts": kept}).encode())

    def clear(self):
        self.path.unlink(missing_ok=True)

    @contextlib.contextmanager
    def lock(self):
        """The cross-process lock; raises Busy when another process holds it."""
        # The guard's mkdir loses a race against another creator; the next pass finds it.
        with contextlib.suppress(FileExistsError):
            with claude_statusline._guard_directories(self.root, create=True):
                pass
        with claude_statusline._guard_directories(self.root, create=True):
            with claude_statusline._open_checked(self.lock_path, write=True, create=True) as stream:
                try:
                    if os.name == "nt":
                        import msvcrt
                        stream.seek(0)
                        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError as exc:
                    raise Busy() from exc
                try:
                    yield
                finally:
                    # Closing the file releases the lock anyway; a failure here must not hide the outcome.
                    with contextlib.suppress(OSError):
                        if os.name == "nt":
                            stream.seek(0)
                            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                        else:
                            fcntl.flock(stream, fcntl.LOCK_UN)


# --- Reading what a provider grants ---------------------------------------

def _claude_kind(grant):
    if grant.get("gives_back_weekly") is True:
        return "fable"
    named = {"session": "fiveHour", "weekly": "weekly", "full": "full"}.get(
        grant.get("type") if isinstance(grant.get("type"), str) else None)
    if named:
        return named
    clears = grant.get("clears")
    if not isinstance(clears, list) or not clears or not all(isinstance(c, str) for c in clears):
        return None
    session = [c == "five_hour" for c in clears]
    weekly = [c.startswith("seven_day") for c in clears]
    if not all(a or b for a, b in zip(session, weekly)):
        return None
    if all(session):
        return "fiveHour"
    return "weekly" if all(weekly) else "full"


def claude_grants(block, now):
    """(usable rows, total usable, ids to counts or None when the list can't settle anything)."""
    usable, counts = _usable_grants(block, now)
    rows = {}
    for row in usable:
        if row["kind"] is None:
            continue
        if row["kind"] not in rows:
            title, text = KINDS[row["kind"]]
            rows[row["kind"]] = {**row, "title": title, "text": text}
        else:
            rows[row["kind"]]["left"] += row["left"]
    return list(rows.values()), sum(row["left"] for row in usable), counts


def _usable_grants(block, now):
    """(one row per usable grant, ids to counts or None when the list can't settle anything)."""
    grants = block.get("grants") if isinstance(block, dict) else None
    if not isinstance(grants, list):
        return [], None
    counts, usable = {}, []
    formed = block.get("eligible") is True
    for grant in grants:
        ident = grant.get("id") if isinstance(grant, dict) else None
        left = grant.get("resets_left") if isinstance(grant, dict) else None
        if (not isinstance(ident, str) or not re.fullmatch(r"[a-z0-9_-]{1,40}", ident)
                or type(left) is not int or left < 0):
            formed = False
            continue
        counts[ident] = left
        ends = grant.get("ends_at")
        expires = _parse_time(ends)
        if (block.get("eligible") is not True or grant.get("paused") or grant.get("usable_now") is not True
                or left == 0 or (ends is not None and (expires is None or expires <= now))):
            continue
        usable.append({"item": ident, "kind": _claude_kind(grant), "left": left, "count": left,
                       "expires": expires})
    preferred = block.get("next_grant_id")
    usable.sort(key=lambda row: (row["item"] != preferred,
                                 row["expires"] if row["expires"] is not None else float("inf")))
    return usable, counts if formed else None


def codex_credits(rate_limits, now):
    """(usable rows, count the backend reports, listed credits or None, total)."""
    block = rate_limits.get("rateLimitResetCredits") if isinstance(rate_limits, dict) else None
    if not isinstance(block, dict):
        return [], 0, None, None
    total = block.get("availableCount")
    total = total if type(total) is int and total >= 0 else None
    credits = block.get("credits")
    if not isinstance(credits, list):
        return [], total or 0, None, total
    listed, usable, formed, count = {}, [], True, 0
    for credit in credits:
        ident = credit.get("id") if isinstance(credit, dict) else None
        if not isinstance(ident, str) or not ident:
            formed = False
            continue
        listed[ident] = credit.get("status")
        expires = credit.get("expiresAt")
        expires = expires if _finite(expires) else None
        if credit.get("status") != "available" or (expires is not None and expires <= now):
            continue
        count += 1
        if credit.get("resetType") == "codexRateLimits":
            usable.append({"item": ident, "kind": "codex", "count": 1, "expires": expires,
                           "title": _text(credit.get("title"), 60) or "Limit reset",
                           "text": _text(credit.get("description"), 200)})
    usable.sort(key=lambda row: row["expires"] if row["expires"] is not None else float("inf"))
    rows = {}
    for row in usable:
        key = (row["title"], row["text"])
        if key not in rows:
            rows[key] = {**row, "left": 1}
        else:
            rows[key]["left"] += 1
    return list(rows.values()), count, listed if formed else None, total


def codex_account_key(reply):
    result = reply.get("result") if isinstance(reply, dict) else None
    account = result.get("account") if isinstance(result, dict) else None
    if not isinstance(account, dict) or account.get("type") != "chatgpt":
        return None
    email = account.get("email")
    if not isinstance(email, str) or not email.strip():
        return None
    return hashlib.sha256(json.dumps(["codex", email.strip().lower()]).encode()).hexdigest()


def _method_missing(error):
    return isinstance(error, dict) and (error.get("code") == -32601
                                        or "unknown variant" in str(error.get("message", "")))


def _codex_allowed():
    return policy_for("Codex").allows("collect")


class _CodexSession:
    """A short-lived app server of its own under one overall deadline."""

    def __init__(self, factory, deadline=CODEX_DEADLINE):
        self.client = factory()
        self.deadline = time.monotonic() + deadline

    def request(self, method, params=None):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError()
        return self.client.request(method, params, timeout=min(CODEX_REQUEST_TIMEOUT, remaining))

    def account_key(self):
        try:
            return codex_account_key(self.request("account/read", {"refreshToken": False}))
        except Exception:
            return None

    def limits(self):
        reply = self.request("account/rateLimits/read")
        if "error" in reply or not isinstance(reply.get("result"), dict):
            raise RuntimeError("Codex limits unavailable")
        return reply["result"]

    def close(self):
        with contextlib.suppress(Exception):
            self.client.close(timeout=2)


def _default_codex():
    return CodexAppServer(timeout=int(CODEX_REQUEST_TIMEOUT))


# --- Settling a saved attempt ---------------------------------------------

def settle(provider, attempt, reading, now):
    """The notice code that ends a kept attempt, or None to keep it.

    Absence only counts against a well-formed list read after the attempt was made.
    """
    if attempt.get("expires") is not None and attempt["expires"] <= now:
        return "expired"
    if not reading or reading["listed"] is None or reading["at"] < attempt["created"]:
        return None
    listed, item = reading["listed"], attempt["item"]
    if provider == "claude":
        return "gone" if item not in listed or listed[item] < attempt["count"] else None
    if item in listed:
        return "gone" if listed[item] == "redeemed" else None
    total = reading["total"]
    return "gone" if total is not None and len(listed) >= total else None


def _notice(code):
    return {"id": secrets.token_hex(8), "code": code}


def _public_notice(notice):
    return {"id": notice["id"], "code": notice["code"],
            "message": MESSAGES.get(notice["code"], MESSAGES["may_have_used"])} if notice else None


class ResetService:
    """Offers, attempts and notices for both providers.

    ``usage(provider)`` returns the current percentages, ``continues(provider)`` how
    many chats an armed "continue" will resume, ``log(provider, kind, outcome)``
    records a use and ``refreshed()`` rebuilds the snapshot after a confirmed one.
    """

    def __init__(self, root=None, *, clock=time.time, refresher=None, codex=None, usage=None,
                 continues=None, log=None, refreshed=None, sleep=time.sleep):
        self.root = Path(root) if root is not None else product.state_root()
        self.clock = clock
        self._refresher = refresher
        self.codex = codex or _default_codex
        self.usage = usage or (lambda provider: {})
        self.continues = continues or (lambda provider: 0)
        self.log = log or (lambda provider, kind, outcome: None)
        self.refreshed = refreshed or (lambda: None)
        self.sleep = sleep
        self.stores = {provider: Store(self.root, provider) for provider in PROVIDERS}
        self._busy = {provider: threading.Lock() for provider in PROVIDERS}
        self._guard = threading.Lock()
        self._tokens = {}
        self._spent = {}
        self._last = {}
        self._flying = set()
        self._stopping = threading.Event()
        self.follow_up = None

    @property
    def refresher(self):
        return self._refresher or claude_usage_api.REFRESHER

    def stop(self):
        self._stopping.set()
        with self._guard:
            self._tokens.clear()

    # --- replies -----------------------------------------------------------

    def _reply(self, provider, status, *, retry_at=None, **extra):
        clock_time = time.strftime("%H:%M", time.localtime(retry_at)) if retry_at else "a later time"
        reply = {"ok": status != "bad_request", "provider": provider, "status": status,
                 "message": MESSAGES[status].format(time=clock_time, name=NAMES.get(provider, ""))}
        if retry_at:
            reply["retryAt"] = retry_at
        reply.update(extra)
        return reply

    @contextlib.contextmanager
    def _exclusive(self, provider):
        if not self._busy[provider].acquire(blocking=False):
            raise Busy("working")
        try:
            with self.stores[provider].lock():
                yield self.stores[provider]
        finally:
            self._busy[provider].release()

    def _blocked(self, provider, exc):
        return self._reply(provider, "working" if "working" in exc.args else "busy")

    def _allowed(self, provider):
        return (claude_usage_api.live_usage_allowed() if provider == "claude" else _codex_allowed())

    # --- offer -------------------------------------------------------------

    def offer(self, provider):
        if provider not in PROVIDERS:
            return self._reply(None, "bad_request")
        if self._stopping.is_set() or not self._allowed(provider):
            return self._reply(provider, "off")
        try:
            with self._exclusive(provider) as store:
                return self._offer(provider, store)
        except Busy as exc:
            return self._blocked(provider, exc)
        except OSError:
            return self._reply(provider, "unavailable")

    def _read(self, provider):
        """(account key or None, reading or None, failure status or None, retry time)."""
        now = self.clock()
        if provider == "claude":
            identity = claude_identity.current_identity()
            if not identity:
                return None, None, "sign_in", None
            retry_at = None
            with contextlib.suppress(Exception):
                retry_at = self.refresher.refresh()
            found = self.refresher.read_resets(identity)
            reading = None
            if found:
                rows, count, listed = claude_grants(found[0], self.clock())
                reading = {"rows": rows, "count": count, "listed": listed, "total": None, "at": found[1]}
            failure = ("cooldown" if retry_at else None if reading
                       else "sign_in" if self.refresher.needs_sign_in() else "unavailable")
            return identity.fingerprint, reading, failure, retry_at
        session = None
        try:
            session = _CodexSession(self.codex)
            key = session.account_key()
            limits = session.limits()
            rows, count, listed, total = codex_credits(limits, self.clock())
            return key, {"rows": rows, "count": count, "listed": listed, "total": total, "at": now}, \
                None if key else "codex_sign_in", None
        except Exception:
            return None, None, "unavailable", None
        finally:
            if session:
                session.close()

    def _offer(self, provider, store):
        with self._guard:
            self._tokens = {t: r for t, r in self._tokens.items() if r["provider"] != provider}
        try:
            accounts = store.read()
        except Unreadable:
            return self._reply(provider, "unreadable", resets=[], clearWarning=CLEAR_WARNING)
        account, reading, failure, retry_at = self._read(provider)
        now = self.clock()
        if account is None:
            return self._reply(provider, failure or "unavailable", resets=[],
                               count=reading["count"] if reading else 0)
        entry = accounts.get(account) or {}
        attempt = entry.get("attempt")
        code = settle(provider, attempt, reading, now) if attempt else None
        if code:
            entry = {"attempt": None, "notice": _notice(code)}
            store.write({**accounts, account: entry})
            attempt = None
        rows = []
        if attempt:
            title, text = (attempt.get("title"), attempt.get("text")) if provider == "codex" \
                else KINDS.get(attempt["kind"], ("Limit reset", ""))
            rows = [{"item": attempt["item"], "kind": attempt["kind"], "title": title or "Limit reset",
                     "text": text or "", "left": None, "expires": attempt.get("expires"),
                     "count": attempt["count"]}]
        elif reading:
            rows = reading["rows"]
        notice = entry.get("notice")
        status = "ready" if rows else "none"
        if failure == "cooldown":
            rows, status = [], "cooldown"
        elif failure and not rows:
            status = failure
        public = []
        for row in rows:
            token = secrets.token_urlsafe(24)
            with self._guard:
                self._tokens[token] = {
                    "provider": provider, "account": account, "row": dict(row),
                    "resume": attempt["request_id"] if attempt else None,
                    "notice": notice["id"] if notice else None, "made": self.clock()}
            public.append({"token": token, "kind": row["kind"], "title": row["title"], "text": row["text"],
                           "left": row["left"], "expiresAt": row["expires"], "resume": bool(attempt),
                           **({"resumeText": RESUME_TEXT, "stopWarning": STOP_WARNING} if attempt else {})})
        return self._reply(provider, status, retry_at=retry_at if status == "cooldown" else None,
                           resets=public, count=reading["count"] if reading else None,
                           notice=_public_notice(notice), usage=self.usage(provider),
                           continues=self.continues(provider))

    # --- use ---------------------------------------------------------------

    def use(self, token):
        with self._guard:
            record = self._tokens.pop(token, None) if isinstance(token, str) else None
            if record:
                provider = record["provider"]
                self._spent[token] = provider
                self._tokens = {t: r for t, r in self._tokens.items() if r["provider"] != provider}
                self._flying.add(provider)
                self._last.pop(provider, None)
            else:
                provider = self._spent.get(token) if isinstance(token, str) else None
        if not record:
            if provider:  # A second click reports the first one.
                return self.status(provider)
            return self._reply(None, "expired_offer")
        try:
            reply = self._confirmed(provider, record)
        finally:
            with self._guard:
                self._flying.discard(provider)
        if reply["status"] in ("reset", "went_through"):
            self.follow_up = threading.Thread(target=self._after_use, args=(provider,), daemon=True)
            self.follow_up.start()
        return reply

    def _confirmed(self, provider, record):
        if self.clock() - record["made"] > TOKEN_SECONDS:
            return self._reply(provider, "expired_offer")
        if self._stopping.is_set() or not self._allowed(provider):
            return self._reply(provider, "off")
        try:
            with self._exclusive(provider) as store:
                reply = self._use(provider, store, record)
                if reply["status"] == "stale":
                    reply["offer"] = self._offer(provider, store)
                else:
                    self._last[provider] = (record["account"], reply)
        except Busy as exc:
            return self._blocked(provider, exc)
        except OSError:
            return self._reply(provider, "not_saved")
        return reply

    def _use(self, provider, store, record):
        try:
            accounts = store.read()
        except Unreadable:
            return self._reply(provider, "unreadable", clearWarning=CLEAR_WARNING)
        account, row = record["account"], record["row"]
        if provider == "claude":
            identity = claude_identity.current_identity()
            if not identity or identity.fingerprint != account:
                return self._reply(provider, "account_changed")
        entry = accounts.get(account) or {}
        attempt, notice = entry.get("attempt"), entry.get("notice")
        if ((attempt["request_id"] if attempt else None) != record["resume"]
                or (notice["id"] if notice else None) != record["notice"]):
            return self._reply(provider, "stale")
        first = attempt is None
        if first:
            if row["expires"] is not None and row["expires"] <= self.clock():
                return self._reply(provider, "stale")
            attempt = {"provider": provider, "account": account, "item": row["item"],
                       "request_id": uuid.uuid4().hex if provider == "claude" else str(uuid.uuid4()),
                       "kind": row["kind"], "title": row["title"], "text": row["text"],
                       "expires": row["expires"], "count": row["count"], "created": self.clock(),
                       "maybe_sent": False}
        elif settle(provider, attempt, None, self.clock()):
            return self._reply(provider, "stale")
        saved = {"done": not first}

        def before_send():
            # Nothing leaves until the attempt is on disk, marked as possibly sent.
            attempt["maybe_sent"] = True
            if not saved["done"]:
                try:
                    store.write({**accounts, account: {"attempt": attempt, "notice": notice}})
                except (OSError, ValueError):
                    return False
                saved["done"] = True
            saved["sending"] = True
            return True

        try:
            state, detail = (self._send_claude if provider == "claude" else self._send_codex)(
                identity if provider == "claude" else account, attempt, first, before_send)
        except Exception:
            state, detail = ("unconfirmed" if saved.get("sending") else "not_sent"), None
        outcome, keep = self._judge(provider, state, detail, first)
        still_open = keep and not first and outcome != "unconfirmed"
        retry_at = None
        if outcome == "cooldown":
            retry_at = self.refresher.reset_retry_until() if provider == "claude" else None
        extra = {"retry_at": retry_at} if retry_at else {}
        if not keep and (not first or saved["done"]):
            ended = _notice(outcome)
            try:
                store.write({**accounts, account: {"attempt": None, "notice": ended}})
                extra["notice"] = ended["id"]
            except (OSError, ValueError):
                keep = True  # Still on disk: the next offer can only repeat it.
        with contextlib.suppress(Exception):
            self.log(provider, attempt["kind"], outcome)
        reply = self._reply(provider, outcome, resumable=keep and saved["done"], **extra)
        if first and outcome == "refused":
            reply["message"] += " Nothing was used."
        elif still_open:  # This try did nothing, but the earlier one may have.
            said = "Not sent." if outcome == "not_sent" else reply["message"]
            reply["message"] = said + " Your earlier try still isn't confirmed."
        return reply

    def _judge(self, provider, state, detail, first):
        """(outcome code, whether the saved attempt stays). The design's state table."""
        if state == "result" and detail == "reset":
            return "reset", False
        if state == "result" and detail in ("already_used", "alreadyRedeemed"):
            return ("already_used" if first else "went_through"), False
        if state == "unconfirmed":
            return "unconfirmed", True
        if state == "result" and detail in ("ineligible", "noCredit"):
            if not first:
                return "may_have_used", False
            return ("ineligible" if detail == "ineligible" else "no_credit"), False
        if state == "result":
            outcome = {"not_limited": "nothing_to_reset", "nothingToReset": "nothing_to_reset",
                       "cooldown": "server_cooldown"}.get(detail)
            return (outcome, not first) if outcome else ("unconfirmed", True)
        if state == "refused":
            why = {"method_not_found": "update_codex", 401: "sign_in", 429: "server_cooldown"}
            return why.get(detail, "refused"), not first
        # "blocked", "not_saved", "not_sent": proven to have failed before transmission.
        outcome = state if state != "blocked" else detail
        return (outcome if outcome in MESSAGES else "not_sent"), not first

    def _send_claude(self, identity, attempt, first, before_send):
        return self.refresher.use_reset(identity.account_uuid, identity.org_id, attempt["item"],
                                        attempt["request_id"], before_send)

    def _send_codex(self, account, attempt, first, before_send):
        session = None
        try:
            try:
                session = _CodexSession(self.codex)
                key = session.account_key()
                if key is None:
                    return "blocked", "codex_sign_in"
                if key != account:
                    return "blocked", "account_changed"
                limits = session.limits()
            except Exception:
                return "not_sent", None
            if first:
                rows = codex_credits(limits, self.clock())
                status = (rows[2] or {}).get(attempt["item"])
                if status != "available":
                    return "blocked", "credit_gone"
            if not _codex_allowed() or self._stopping.is_set():
                return "blocked", "off"
            if not before_send():
                return "not_saved", None
            try:
                reply = session.request("account/rateLimitResetCredit/consume", {
                    "idempotencyKey": attempt["request_id"], "creditId": attempt["item"]})
            except Exception:
                return "unconfirmed", None
            if not _codex_allowed() or self._stopping.is_set():
                return "unconfirmed", None
            if "error" in reply:
                return (("refused", "method_not_found") if _method_missing(reply["error"])
                        else ("unconfirmed", None))
            result = reply.get("result")
            outcome = result.get("outcome") if isinstance(result, dict) else None
            if outcome in ("reset", "nothingToReset", "noCredit", "alreadyRedeemed"):
                return "result", outcome
            return "unconfirmed", None
        finally:
            if session:
                session.close()

    # --- after a confirmed use ---------------------------------------------

    def _percentages(self, provider):
        if provider == "claude":
            sample = self.refresher.read(claude_identity.current_identity())
            return {name: window["used_percentage"] for name, window in sample.items()}
        session = _CodexSession(self.codex)
        try:
            rate = session.limits().get("rateLimits") or {}
            return {name: (rate.get(name) or {}).get("usedPercent") for name in ("primary", "secondary")}
        finally:
            session.close()

    def _after_use(self, provider):
        """Up to three forced reads until the drop shows, then a new snapshot."""
        before = None
        with contextlib.suppress(Exception):
            before = self._percentages(provider)
        for turn in range(3):
            if turn:
                self.sleep(1)
            if self._stopping.is_set():
                return
            with contextlib.suppress(Exception):
                if provider == "claude":
                    self.refresher.refresh()
                current = self._percentages(provider)
                if before is not None and current != before:
                    break
        with contextlib.suppress(Exception):
            self.refreshed()

    # --- the rest of the panel ----------------------------------------------

    def status(self, provider):
        """The last outcome this run, for a page that timed out or reloaded."""
        if provider not in PROVIDERS:
            return self._reply(None, "bad_request")
        if provider in self._flying:
            return self._reply(provider, "working")
        last = self._last.get(provider)
        if last and provider == "claude":
            identity = claude_identity.current_identity()
            if not identity or identity.fingerprint != last[0]:
                last = None
        return dict(last[1]) if last else self._reply(provider, "idle")

    def acknowledge(self, provider, notice_id):
        if provider not in PROVIDERS or not isinstance(notice_id, str):
            return self._reply(None, "bad_request")
        try:
            with self._exclusive(provider) as store:
                try:
                    accounts = store.read()
                except Unreadable:
                    return self._reply(provider, "unreadable", clearWarning=CLEAR_WARNING)
                for entry in accounts.values():
                    if entry.get("notice") and entry["notice"]["id"] == notice_id:
                        entry["notice"] = None
                        store.write(accounts)
                        break
        except Busy as exc:
            return self._blocked(provider, exc)
        except OSError:
            return self._reply(provider, "not_saved")
        return self._reply(provider, "acknowledged")

    def stop_retrying(self, token):
        """Forget the unconfirmed attempt a resume token points at."""
        with self._guard:
            record = self._tokens.pop(token, None) if isinstance(token, str) else None
        if not record or not record["resume"] or self.clock() - record["made"] > TOKEN_SECONDS:
            return self._reply(record["provider"] if record else None, "expired_offer")
        provider, account = record["provider"], record["account"]
        if provider == "claude":
            identity = claude_identity.current_identity()
            if not identity or identity.fingerprint != account:
                return self._reply(provider, "account_changed")
        try:
            with self._exclusive(provider) as store:
                try:
                    accounts = store.read()
                except Unreadable:
                    return self._reply(provider, "unreadable", clearWarning=CLEAR_WARNING)
                attempt = (accounts.get(account) or {}).get("attempt")
                if not attempt or attempt["request_id"] != record["resume"]:
                    return self._reply(provider, "stale")
                ended = _notice("stopped")
                store.write({**accounts, account: {"attempt": None, "notice": ended}})
        except Busy as exc:
            return self._blocked(provider, exc)
        except OSError:
            return self._reply(provider, "not_saved")
        with contextlib.suppress(Exception):
            self.log(provider, attempt["kind"], "stopped")
        self._last.pop(provider, None)
        return self._reply(provider, "stopped", notice=ended["id"])

    def clear_unreadable(self, provider):
        if provider not in PROVIDERS:
            return self._reply(None, "bad_request")
        try:
            with self._exclusive(provider) as store:
                try:
                    store.read()
                except Unreadable:
                    store.clear()
                    return self._reply(provider, "cleared")
                return self._reply(provider, "stale")
        except Busy as exc:
            return self._blocked(provider, exc)
        except OSError:
            return self._reply(provider, "not_saved")

    def manage(self, request):
        """The smaller panel actions, behind one bridge operation."""
        request = request if isinstance(request, dict) else {}
        action, provider = request.get("action"), request.get("provider")
        if action == "status":
            return self.status(provider)
        if action == "acknowledge":
            return self.acknowledge(provider, request.get("notice"))
        if action == "stop":
            return self.stop_retrying(request.get("token"))
        if action == "clear":
            return self.clear_unreadable(provider)
        return self._reply(None, "bad_request")


# --- what the snapshot shows ----------------------------------------------

def _pending(root, provider, account):
    """Whether the current account has an attempt or a notice to show (F24)."""
    try:
        accounts = Store(root, provider).read()
    except Unreadable:
        return True
    if not accounts:
        return False
    key = account() if callable(account) else account
    if key is None:
        return True
    entry = accounts.get(key) or {}
    return bool(entry.get("attempt") or entry.get("notice"))


def _shape(available, items, can_use, pending):
    return {"available": available, "items": items[:5],
            "canUse": bool(can_use or pending) and sys.platform != "darwin", "pending": pending}


def claude_public(identity, *, refresher=None, root=None, now=None):
    """Claude's ``bankedResets`` for the snapshot: counts and dates, no ids."""
    if not identity or not claude_usage_api.live_usage_allowed():
        return None
    refresher = refresher or claude_usage_api.REFRESHER
    now = time.time() if now is None else now
    found = refresher.read_resets(identity)
    pending = _pending(root or product.state_root(), "claude", identity.fingerprint)
    if not found and not pending:
        return None
    rows, count, _listed = claude_grants(found[0], now) if found else ([], 0, None)
    # One item per grant, so the page can drop exactly what an expired one held.
    grants = _usable_grants(found[0], now)[0] if found else []
    items = sorted(({"title": KINDS[row["kind"]][0] if row["kind"] else "Limit reset", "expiresAt": row["expires"],
                     "count": row["left"]} for row in grants),
                   key=lambda item: item["expiresAt"] if item["expiresAt"] is not None else float("inf"))
    return _shape(count, items, rows, pending)


def codex_public(banked, rate_limits, account, *, root=None, now=None):
    """Add ``canUse`` and ``pending`` to Codex's counted resets.

    ``account()`` is only asked when there is a saved attempt or notice.
    """
    if not _codex_allowed():
        return banked
    now = time.time() if now is None else now
    rows = codex_credits(rate_limits, now)[0]
    pending = _pending(root or product.state_root(), "codex", account)
    if banked is None and not pending:
        return None
    banked = banked or {"available": 0, "items": []}
    return _shape(banked["available"], banked["items"], rows, pending)
