"""Account-bound Claude usage polling, and the one request that spends a limit reset.

This is the only module that sends the Claude token. Polling only reads; ``use_reset``
posts once, on an explicit confirmation handled by ``reset_use``.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import random
import http.client
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from email.utils import parsedate_to_datetime
from pathlib import Path

from . import claude_identity, claude_statusline, product, features
from .provider_policy import policy_for

_MAX_BODY = 1024 * 1024
_REQUEST_DEADLINE = 10.0  # seconds for the whole request: DNS, connect, TLS, headers and body
_RESET_DEADLINE = 25.0
_RESET_REFRESH = 1800.0
RESET_USAGE_PATH = "/api/oauth/usage?cedar_ember=1&skip_spend=1"
_transport_lock = threading.RLock()
_transport_generation = 0
_active_connections = set()
# Guards only the registry and is never held during I/O, so revocation can reach
# sockets while a sender holds _transport_lock in a blocked write.
_registry_lock = threading.Lock()


def _transport_admit():
    with _transport_lock:
        if not live_usage_allowed():
            raise RuntimeError("Claude live usage disabled")
        return _transport_generation


def _transport_current(generation):
    with _transport_lock:
        return generation == _transport_generation and live_usage_allowed()


def _cancel_registered():
    with _registry_lock:
        connections = tuple(_active_connections)
    for connection in connections:
        try:
            connection.cancel()
        except OSError:
            pass


def _revoke_transports():
    # Senders check and transmit under _transport_lock, so the generation bump is
    # the cut-off: nothing starts transmitting after it. Cancel first without that
    # lock to abort a write that holds it, then bump and cancel anything that
    # registered in between. cancel() only flags and shuts sockets.
    global _transport_generation
    _cancel_registered()
    with _transport_lock:
        _transport_generation += 1
        _cancel_registered()


def live_usage_allowed():
    return policy_for("Claude").allows("collect") and features.enabled("live_usage")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _opener(handler=None):
    handlers = [urllib.request.ProxyHandler({}), _NoRedirect()]
    if handler is not None:
        handlers.append(handler)
    return urllib.request.build_opener(*handlers)


def _credentials():
    # Serialize admission with feature saves, so a completed disable cannot be
    # followed by a credential open that was admitted under the old setting.
    with features._lock:
        if not live_usage_allowed():
            return None
        return _read_credentials()


def _read_credentials():
    # Keychain access is deliberately deferred until a noninteractive read is verified.
    path = product.claude_config_dir() / ".credentials.json"
    doc = claude_identity._read_passive_document(path)
    value = doc.get("claudeAiOauth") if isinstance(doc, dict) else None
    if not isinstance(value, dict):
        return None
    token, expires, scopes = value.get("accessToken"), value.get("expiresAt"), value.get("scopes")
    if (not isinstance(token, str) or not token or type(expires) not in (int, float)
            or not isinstance(scopes, list) or not all(isinstance(s, str) for s in scopes)):
        return None
    try:
        if not math.isfinite(expires):
            return None
        content_hash = hashlib.sha256(json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).digest()
    except (OverflowError, ValueError, TypeError, RecursionError):
        return None
    return token, expires, tuple(scopes), content_hash


def _fingerprint(credentials):
    # Account rejection is reset by any relevant credential content change.
    return credentials[3]


class _DeadlineConnection(http.client.HTTPSConnection):
    """Bound DNS, connection, TLS, headers and body by one deadline."""
    def __init__(self, *args, deadline, generation=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.deadline = deadline
        self.cancelled = threading.Event()
        self._active_socket = None
        self.generation = _transport_admit() if generation is None else generation

    def send(self, data):
        # HTTPConnection.send ordinarily connects lazily, after the caller's
        # admission check. Gate again after DNS/TLS, immediately before sendall.
        if self.sock is None:
            self.connect()
        with _transport_lock:
            # Transmit under the lock revocation bumps under, so a passed check
            # cannot be consumed after revocation. A blocked write is aborted by
            # revocation's lock-free cancel.
            if (self.cancelled.is_set() or self.generation != _transport_generation
                    or not live_usage_allowed()):
                raise OSError("Claude usage request revoked")
            self._before_transmit()
            return super().send(data)

    def _before_transmit(self):
        pass

    def cancel(self):
        self.cancelled.set()
        sock = self._active_socket
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            sock.close()

    def connect(self):
        done = threading.Event()
        addresses = []
        def resolve():
            try:
                addresses.extend(socket.getaddrinfo(self.host, self.port, type=socket.SOCK_STREAM))
            except OSError:
                pass
            finally:
                done.set()
        threading.Thread(target=resolve, daemon=True).start()
        if not done.wait(max(0, self.deadline - time.monotonic())):
            raise TimeoutError()
        for family, kind, proto, _, address in addresses:
            remaining = self.deadline - time.monotonic()
            if remaining <= 0 or self.cancelled.is_set():
                raise TimeoutError()
            sock = socket.socket(family, kind, proto)
            self._active_socket = sock
            try:
                sock.settimeout(remaining)
                sock.connect(address)
                sock.settimeout(max(0.001, self.deadline - time.monotonic()))
                self.sock = self._context.wrap_socket(sock, server_hostname=self.host, do_handshake_on_connect=False)
                self._active_socket = self.sock
                if self.cancelled.is_set():
                    self.cancel()
                    raise TimeoutError()
                self.sock.do_handshake()
                return
            except OSError:
                sock.close()
        raise OSError("connection failed")


def _bound_read(response, connections, remaining):
    """Shrink the socket timeout to the time left on the whole-request deadline.

    The response's raw socket is a private http.client detail. If it is not where
    it was, fall back to the public ``sock`` of the deadline connections; if that
    fails too, the whole-request timer in ``_request`` still cancels the active socket, so
    a read can never outlive the deadline.
    """
    try:
        response.fp.raw._sock.settimeout(remaining)
        return
    except (AttributeError, TypeError):
        pass
    for connection in connections:
        sock = getattr(connection, "sock", None)
        if sock is not None:
            try:
                sock.settimeout(remaining)
            except (AttributeError, OSError):
                pass


def _request(path, token):
    """Return status, headers and bounded body; exceptions never escape with secrets."""
    generation = _transport_admit()
    request = urllib.request.Request("https://api.anthropic.com" + path, headers={
        "Authorization": "Bearer " + token, "anthropic-beta": "oauth-2025-04-20",
        "Content-Type": "application/json", "User-Agent": "Branchglance/" + product.VERSION,
    })
    started = time.monotonic()
    deadline = started + _REQUEST_DEADLINE
    connections = []
    class Handler(urllib.request.HTTPSHandler):
        def https_open(self, req):
            def connection(host, **kwargs):
                obj = _DeadlineConnection(host, deadline=deadline, generation=generation, **kwargs)
                with _transport_lock:
                    connections.append(obj)
                    with _registry_lock:
                        _active_connections.add(obj)
                    if generation != _transport_generation:
                        obj.cancel()
                return obj
            return self.do_open(connection, req, context=self._context)
    opener = _opener(Handler(context=ssl.create_default_context()))
    def cancel():
        for conn in connections:
            conn.cancel()
    timer = threading.Timer(_REQUEST_DEADLINE, cancel)
    timer.daemon = True
    timer.start()
    try:
        try:
            if not _transport_current(generation):
                raise RuntimeError("Claude live usage disabled")
            response = opener.open(request, timeout=_REQUEST_DEADLINE)
        except urllib.error.HTTPError as exc:
            response = exc
        with response:
            if not _transport_current(generation):
                raise RuntimeError("Claude usage request revoked")
            status, headers = response.status, response.headers
            if status != 200:
                if not _transport_current(generation):
                    raise RuntimeError("Claude usage request revoked")
                return status, headers, None
            body = bytearray()
            while len(body) <= _MAX_BODY:
                remaining = _REQUEST_DEADLINE - (time.monotonic() - started)
                if remaining <= 0:
                    raise TimeoutError()
                # urllib's socket timeout otherwise applies separately to each read.
                _bound_read(response, connections, remaining)
                chunk = response.read1(min(65536, _MAX_BODY + 1 - len(body)))
                if not chunk:
                    break
                body.extend(chunk)
            if len(body) > _MAX_BODY:
                raise ValueError()
            result = json.loads(body) if body else None
            if time.monotonic() >= deadline or not _transport_current(generation):
                raise TimeoutError()
            return status, headers, result
    except Exception:
        raise RuntimeError("Claude usage request failed") from None
    finally:
        timer.cancel()
        with _registry_lock:
            _active_connections.difference_update(connections)


class _ResetConnection(_DeadlineConnection):
    """Records that bytes may have left, so a lost reply is never called "not sent"."""
    transmitting = False

    def _before_transmit(self):
        self.transmitting = True


def _post_reset(org_id, token, payload):
    """POST one reset. Returns (transmission_started, status, body); never raises."""
    connection = timer = None
    try:
        generation = _transport_admit()
        deadline = time.monotonic() + _RESET_DEADLINE
        connection = _ResetConnection("api.anthropic.com", deadline=deadline, generation=generation,
                                      context=ssl.create_default_context(), timeout=_RESET_DEADLINE)
        with _registry_lock:
            _active_connections.add(connection)
        if not _transport_current(generation):
            return False, None, None
        timer = threading.Timer(_RESET_DEADLINE, connection.cancel)
        timer.daemon = True
        timer.start()
        # http.client follows no redirects and reads no proxy settings.
        connection.request("POST", "/api/organizations/" + urllib.parse.quote(org_id, safe="")
                           + "/reset_rate_limits", body=json.dumps(payload).encode(), headers={
                               "Authorization": "Bearer " + token, "anthropic-beta": "oauth-2025-04-20",
                               "Content-Type": "application/json",
                               "User-Agent": "Branchglance/" + product.VERSION})
        response = connection.getresponse()
        status, body = response.status, None
        if status == 200:
            data = bytearray()
            while len(data) <= _MAX_BODY:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError()
                _bound_read(response, [connection], remaining)
                chunk = response.read1(min(65536, _MAX_BODY + 1 - len(data)))
                if not chunk:
                    break
                data.extend(chunk)
            if len(data) <= _MAX_BODY:
                body = json.loads(data) if data else None
        if not _transport_current(generation):
            return connection.transmitting, None, None
        return connection.transmitting, status, body
    except Exception:
        return bool(connection and connection.transmitting), None, None
    finally:
        if timer:
            timer.cancel()
        if connection:
            with _registry_lock:
                _active_connections.discard(connection)
            try:
                connection.close()
            except OSError:
                pass


def _retry_after(value, now):
    try:
        delay = float(value)
    except (TypeError, ValueError):
        try:
            delay = parsedate_to_datetime(value).timestamp() - now
        except (TypeError, ValueError, OverflowError):
            delay = 30
    return max(0, min(3600, delay)) if math.isfinite(delay) else 30


class ClaudeUsageRefresher:
    def __init__(self, root=None, *, clock=time.time, request=None, post=None, read_resets=False):
        self.root = Path(root) if root is not None else product.state_root()
        self.clock = clock
        self.request = request or _request
        self.post = post or _post_reset
        self._reads_resets = read_resets
        self._resets = None
        self._resets_next = 0.0
        self._resets_for = None
        self._reset_retry_until = 0.0
        self._lock = threading.RLock()
        self._poll_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._owner = None
        self._owner_context = None
        self._fingerprint = None
        self._rejected = None
        self._binding = None
        self._sample = {}
        self._failures = 0
        self._revocation = 0
        self._next = 0.0
        self._retry_until = self._read_cooldown()

    def _read_cooldown(self):
        doc = claude_identity._read_passive_document(self.root / "claude-usage-cooldown.json")
        value = doc.get("retryAfterUntil") if isinstance(doc, dict) else None
        return float(value) if type(value) in (int, float) and math.isfinite(value) else 0.0

    def _save_cooldown(self):
        import tempfile
        with claude_statusline._guard_directories(self.root, create=True):
            target = self.root / "claude-usage-cooldown.json"
            claude_statusline._check_path(target, allow_missing=True, directory=False)
            name = None
            try:
                with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.root, delete=False) as f:
                    name = f.name
                    json.dump({"retryAfterUntil": self._retry_until}, f)
                os.replace(name, target)
                name = None
            finally:
                if name:
                    os.unlink(name)

    def acquire(self):
        if self._owner is not None:
            return True
        try:
            with claude_statusline._guard_directories(self.root, create=True):
                context = claude_statusline._open_checked(self.root / "claude-usage-poll.lock", write=True, create=True)
                stream = context.__enter__()
                try:
                    if os.name == "nt":
                        import msvcrt
                        stream.seek(0)
                        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BaseException:
                    context.__exit__(None, None, None)
                    raise
                self._owner = stream
                self._owner_context = context
                # A previous owner may have persisted a newer Retry-After after we were built.
                self._retry_until = max(self._retry_until, self._read_cooldown())
                return True
        except OSError:
            return False

    def _observe(self, credentials):
        fingerprint = _fingerprint(credentials) if credentials else None
        if fingerprint != self._fingerprint:
            self._fingerprint, self._binding, self._sample = fingerprint, None, {}
            self._rejected = None
            self._resets, self._resets_next = None, 0.0
        return fingerprint

    def read(self, identity):
        if not live_usage_allowed():
            return {}
        credentials = _credentials()
        with self._lock:
            fingerprint = self._observe(credentials)
            if (not fingerprint or not identity or not credentials or credentials[1] <= (self.clock() + 60) * 1000
                    or "user:profile" not in credentials[2] or self._rejected == fingerprint
                    or self._binding != (fingerprint, identity.generation)
                    or not live_usage_allowed()):
                self._sample = {}
                return {}
            current = claude_identity.current_identity()
            if (not current or current.generation != identity.generation
                    or any(window["receivedAt"] < current.changed_at for window in self._sample.values())):
                self._sample = {}
                self._binding = None
                return {}
            return {key: dict(value) for key, value in self._sample.items()}

    def read_resets(self, identity):
        """(block, read_at) of the last well-bound reset list, ids included, or None.

        For ``reset_use`` only; nothing here may reach a page, log or report.
        """
        if not live_usage_allowed():
            return None
        credentials = _credentials()
        with self._lock:
            fingerprint = self._observe(credentials)
            resets = self._resets
            if (resets is None or not identity or not credentials
                    or credentials[1] <= (self.clock() + 60) * 1000 or self._rejected == fingerprint
                    or self._binding != (fingerprint, identity.generation)):
                return None
            current = claude_identity.current_identity()
            if (not current or current.generation != identity.generation
                    or resets[1] < current.changed_at):
                return None
            return json.loads(resets[0]), resets[1]

    def refresh(self, timeout=25):
        """Read usage and resets now, past the schedule but never past a shared cooldown.

        Returns the time the cooldown ends when it blocks the read, else None.
        """
        if not live_usage_allowed() or self._stop.is_set() or not self.acquire():
            return None
        if not self._poll_lock.acquire(timeout=timeout):
            return None
        try:
            if self.clock() >= self._retry_until:
                self._poll(force=True)
            return self._retry_until if self.clock() < self._retry_until else None
        finally:
            self._poll_lock.release()

    def use_reset(self, account_uuid, org_id, grant_id, request_id, before_send):
        """Spend one reset. ``before_send`` must durably save the attempt and return True.

        Returns (state, detail): "blocked" (nothing was saved or sent), "not_saved",
        "not_sent", "refused" with an HTTP status, "result" with the server's word,
        or "unconfirmed".
        """
        if not live_usage_allowed() or self._stop.is_set():
            return "blocked", "off"
        now = self.clock()
        if now < self._retry_until:
            return "blocked", "cooldown"
        if now < self._reset_retry_until:
            return "blocked", "cooldown"
        credentials = _credentials()
        if (not credentials or credentials[1] <= (now + 60) * 1000
                or "user:profile" not in credentials[2]):
            return "blocked", "sign_in"
        try:
            status, _headers, body = self.request("/api/oauth/profile", credentials[0])
        except Exception:
            return "blocked", "unreachable"
        if status in (401, 403):
            return "blocked", "sign_in"
        account = body.get("account") if status == 200 and isinstance(body, dict) else None
        org = body.get("organization") if status == 200 and isinstance(body, dict) else None
        if not isinstance(account, dict) or not isinstance(org, dict):
            return "blocked", "unreachable"
        if (account.get("uuid"), org.get("uuid")) != (account_uuid, org_id):
            return "blocked", "account_changed"
        latest = _credentials() if live_usage_allowed() else None
        if not latest or _fingerprint(latest) != _fingerprint(credentials) or self._stop.is_set():
            return "blocked", "off" if not live_usage_allowed() else "account_changed"
        if not before_send():
            return "not_saved", None
        started, status, body = self.post(org_id, credentials[0], {
            "program": "cedar_ember", "grant_id": grant_id, "request_id": request_id})
        if not started:
            return "not_sent", None
        if status == 429:
            self._reset_retry_until = self.clock() + 60
        if status in (400, 401, 403, 404, 429):
            return "refused", status
        result = body.get("result") if status == 200 and isinstance(body, dict) else None
        if isinstance(result, str) and result in (
                "reset", "already_used", "not_limited", "cooldown", "ineligible"):
            return "result", result
        return "unconfirmed", None

    def reset_retry_until(self):
        return max(self._retry_until, self._reset_retry_until)

    def poll(self):
        if not live_usage_allowed() or self._owner is None or not self._poll_lock.acquire(blocking=False):
            return
        try:
            self._poll()
        finally:
            self._poll_lock.release()

    def _poll(self, force=False):
        now = self.clock()
        with self._lock:
            revocation = self._revocation
        if not live_usage_allowed():
            with self._lock:
                self._sample, self._binding = {}, None
            return
        identity = claude_identity.current_identity()
        if not identity:
            with self._lock:
                self._sample, self._binding = {}, None
            return
        resets_due = self._reads_resets and (
            force or now >= self._resets_next or self._resets_for != identity.fingerprint)
        code_usage = claude_identity.read_claude_code_usage(identity, now=now)
        if not force and not resets_due and fresh(code_usage, 180, now):
            with self._lock:
                if now >= max(self._next, self._retry_until):
                    self._next = now + random.uniform(165, 195)
            return
        if not live_usage_allowed():
            return
        credentials = _credentials()
        with self._lock:
            fingerprint = self._observe(credentials)
            if (not credentials or credentials[1] <= (now + 60) * 1000 or "user:profile" not in credentials[2]
                    or fingerprint == self._rejected):
                self._sample, self._binding = {}, None
                return
            if now < (self._retry_until if force else max(self._next, self._retry_until)):
                return
        started = self.clock()
        try:
            with self._lock:
                bound = self._binding == (fingerprint, identity.generation)
            if not bound:
                if not live_usage_allowed():
                    return
                status, headers, body = self.request("/api/oauth/profile", credentials[0])
                if not live_usage_allowed() or revocation != self._revocation:
                    return
                if status != 200:
                    self._error(status, headers, fingerprint)
                    return
                account = body.get("account") if isinstance(body, dict) else None
                org = body.get("organization") if isinstance(body, dict) else None
                if (not isinstance(account, dict) or not isinstance(org, dict)
                        or (account.get("uuid"), org.get("uuid")) != (identity.account_uuid, identity.org_id)):
                    with self._lock:
                        self._binding, self._sample = None, {}
                    self._error(0, {}, fingerprint)
                    return
                latest = claude_identity.current_identity()
                latest_credentials = _credentials() if live_usage_allowed() else None
                if (not latest or latest.generation != identity.generation or latest.changed_at > started
                        or not latest_credentials or _fingerprint(latest_credentials) != fingerprint
                        or latest_credentials[1] <= (self.clock() + 60) * 1000):
                    with self._lock:
                        self._binding, self._sample = None, {}
                    return
                with self._lock:
                    self._binding, self._sample = (fingerprint, identity.generation), {}
                if self._stop.is_set():
                    return
            if not live_usage_allowed() or revocation != self._revocation:
                return
            sample, cleared = {}, ()
            if resets_due:
                with self._lock:
                    self._resets, self._resets_for = None, identity.fingerprint
                    self._resets_next = now + _RESET_REFRESH
                try:
                    status, headers, body = self.request(RESET_USAGE_PATH, credentials[0])
                except Exception:
                    status, headers, body = None, {}, None
                if not live_usage_allowed() or revocation != self._revocation:
                    return
                if status == 429:
                    self._error(status, headers, fingerprint)
                    return
                if status == 200 and isinstance(body, dict):
                    received = self.clock()
                    block = body.get("cedar_ember")
                    if isinstance(block, dict):
                        with self._lock:
                            self._resets = (json.dumps(block), received)
                    try:
                        sample, cleared = self._parse(body, received)
                    except Exception:
                        sample, cleared = {}, ()
            if not sample and not cleared:
                status, headers, body = self.request("/api/oauth/usage", credentials[0])
                if not live_usage_allowed() or revocation != self._revocation:
                    return
                if status != 200:
                    self._error(status, headers, fingerprint)
                    return
                received = self.clock()
                sample, cleared = self._parse(body, received)
            if not sample and not cleared:
                self._error(0, {}, fingerprint)
                return
            latest = claude_identity.current_identity()
            latest_credentials = _credentials() if live_usage_allowed() else None
            with self._lock:
                if (not latest or latest.generation != identity.generation or latest.changed_at > started
                        or not latest_credentials or _fingerprint(latest_credentials) != fingerprint
                        or latest_credentials[1] <= (received + 60) * 1000
                        or not live_usage_allowed() or revocation != self._revocation):
                    self._binding, self._sample = None, {}
                    return
                self._binding = (fingerprint, identity.generation)
                self._sample = sample
                for name in cleared:
                    claude_statusline.clear_window(identity.fingerprint, name, received)
                self._failures = 0
                self._next = received + random.uniform(165, 195)
        except Exception:
            self._error(0, {}, fingerprint)

    @staticmethod
    def _parse(body, received):
        parsed = claude_statusline.parse_live_usage(body, observed_at=received)
        sample = {name: {k: window[k] for k in ("used_percentage", "resets_at", "receivedAt")}
                  for name, window in parsed.items() if window.get("crossCheckPassed")}
        limits = body.get("limits") if isinstance(body, dict) else None
        busy = {item.get("kind") for item in limits or () if isinstance(item, dict)
                and (item.get("percent") not in (0, None) or item.get("resets_at") is not None)
                } if isinstance(limits, list) or limits is None else {"session", "weekly_all"}
        cleared = tuple(name for name, kind in (("five_hour", "session"), ("seven_day", "weekly_all"))
                        if name in parsed and parsed[name]["used_percentage"] == 0
                        and parsed[name]["resets_at"] is None and kind not in busy)
        return sample, cleared

    def _error(self, status, headers, fingerprint):
        with self._lock:
            if status in (401, 403):
                self._rejected, self._binding, self._sample = fingerprint, None, {}
            self._failures += 1
            self._next = self.clock() + min(300, 5 * 2 ** min(self._failures - 1, 6))
            if status == 429:
                self._retry_until = self.clock() + _retry_after(headers.get("Retry-After"), self.clock())
                try:
                    self._save_cooldown()
                except (OSError, ValueError):
                    pass

    def start(self):
        if not live_usage_allowed():
            return
        if self._thread and self._thread.is_alive():
            return
        if not self.acquire():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="claude-usage", daemon=True)
        self._thread.start()

    def _run(self):
        if self._stop.wait(random.uniform(0, 5)):
            return
        while not self._stop.is_set():
            self.poll()
            self._stop.wait(1)

    def stop(self):
        self._stop.set()
        _revoke_transports()
        with self._lock:
            self._revocation += 1
            self._binding, self._sample, self._resets = None, {}, None
            self._resets_next = 0.0
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=21)
        # Keep the OS lock until process exit; no second in-process server may poll.


REFRESHER = ClaudeUsageRefresher(read_resets=True)


def fresh(sample, max_age, now=None):
    """True when a bound live sample has a window young enough to count as current evidence."""
    now = time.time() if now is None else now
    return any(isinstance(window, dict) and type(window.get("receivedAt")) in (int, float)
               and 0 <= now - window["receivedAt"] <= max_age for window in (sample or {}).values())


def read(identity):
    return REFRESHER.read(identity)
