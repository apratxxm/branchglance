"""Saved limit readings: one JSON line when a window's percentage, reset, absence, plan or Claude account changes.

Files: <state root>/limit-readings/<provider>-<YYYY-MM>.jsonl, the month of each line's own `at` in UTC.
Every file operation happens under one module lock. The lock is never held while a provider or account is called.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import math
import os
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

from .insights import _instance_mutex_held, _owner_check
from .product import atomic_write_bytes

PROVIDERS = ("Claude", "Codex")
WINDOW_LENGTH = {"5h": 5 * 3600, "week": 7 * 86400}
SOURCES = frozenset({"codex-app", "claude-code", "claude-api"})
FORMAT_VERSION = 1
MAX_LINE_BYTES = 512
MAX_FILE_BYTES = 8 * 1024 * 1024
TAIL_BYTES = 64 * 1024
KEEP_MONTHS_BEFORE = 12
RETENTION_SECONDS = 86400
FRESH_PAST_SECONDS = 600
FUTURE_SLACK_SECONDS = 60
RESET_SLACK_SECONDS = 300
RESET_MOVE_SECONDS = 120
SAME_VALUE_SECONDS = 1800
QUEUE_LIMIT = 20
ACCOUNT_PAUSE_SECONDS = 600
SECRET_BYTES = 32
ACCOUNT_CODE_CHARS = 12
PLAN_RE = re.compile(r"[A-Za-z0-9_.-]{1,40}")
ACCOUNT_RE = re.compile(r"[0-9a-f]{12}")
FILE_RE = re.compile(r"(Claude|Codex)-(\d{4})-(\d{2})\.jsonl")
SECRET_NAME = "secret"

_LOCK = threading.RLock()
_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Reading:
    window: str
    used: float | None
    reset: float | None
    at: float
    src: str
    plan: str | None = None
    absent: bool = False
    length: float | None = None


def _finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _month_of(at: float) -> str:
    return datetime.fromtimestamp(at, tz=timezone.utc).strftime("%Y-%m")


def _clean(reading: Reading) -> dict[str, Any] | None:
    """Rule set 'What is stored' for one incoming reading; None when refused."""
    if reading.window not in WINDOW_LENGTH or reading.src not in SOURCES or not _finite(reading.at):
        return None
    if reading.absent:
        if reading.used is not None:
            return None
        used = None
    else:
        if not _finite(reading.used) or reading.used < 0:
            return None
        used = round(min(float(reading.used), 100.0), 4)
    if reading.reset is not None and not _finite(reading.reset):
        return None
    length = WINDOW_LENGTH[reading.window] if reading.length is None else reading.length
    if not _finite(length) or length <= 0:
        return None
    reset = None if reading.reset is None or not used else float(reading.reset)  # absent or unstarted: no reset
    plan = reading.plan if isinstance(reading.plan, str) and PLAN_RE.fullmatch(reading.plan) else None
    return {"w": reading.window, "used": used, "reset": reset,
            "at": float(reading.at), "src": reading.src, "plan": plan, "absent": bool(reading.absent),
            "length": float(length)}


def _parse_line(raw: bytes) -> dict[str, Any] | None:
    """The tolerant reader's line check: None for bad, oversized, unknown-v or out-of-range lines."""
    if len(raw) > MAX_LINE_BYTES:
        return None
    try:
        return _checked_line(json.loads(raw))
    except (TypeError, ValueError, OverflowError, RecursionError):  # valid JSON can hold a list or a huge number
        return None


def _checked_line(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    version = item.get("v")
    if type(version) is not int or version != FORMAT_VERSION:
        return None
    window = item.get("w")
    if window not in WINDOW_LENGTH:
        return None
    absent = item.get("absent", False)
    if type(absent) is not bool:
        return None
    used = item.get("used")
    if absent:
        if used is not None:
            return None
    elif not _finite(used) or not 0 <= used <= 100:
        return None
    reset, at, prev = item.get("reset"), item.get("at"), item.get("prev")
    if (reset is not None and not _finite(reset)) or not _finite(at) or (prev is not None and not _finite(prev)):
        return None
    src = item.get("src")
    if src not in SOURCES:
        return None
    acct = item.get("acct")
    if acct is not None and not (isinstance(acct, str) and ACCOUNT_RE.fullmatch(acct)):
        return None
    plan = item.get("plan")
    if plan is not None and not (isinstance(plan, str) and PLAN_RE.fullmatch(plan)):
        return None
    return {"v": FORMAT_VERSION, "w": window, "used": None if used is None else float(used),
            "reset": None if reset is None else float(reset), "at": float(at),
            "prev": None if prev is None else float(prev), "src": src, "acct": acct, "plan": plan,
            "absent": absent}


def _encode(line: dict[str, Any]) -> bytes:
    ordered = {key: line.get(key) for key in ("v", "w", "used", "reset", "at", "prev", "src", "acct", "plan")}
    if line.get("absent"):
        ordered["absent"] = True
    return (json.dumps(ordered, separators=(",", ":")) + "\n").encode()


def _provider_files(base: Path, provider: str) -> list[Path]:
    """This provider's month files, oldest first. Only a missing folder is empty; one that can't be listed raises."""
    try:
        names = sorted(path.name for path in base.iterdir())
    except FileNotFoundError:
        return []
    result = []
    for name in names:
        match = FILE_RE.fullmatch(name)
        if match and match.group(1) == provider and 1 <= int(match.group(3)) <= 12:
            result.append(base / name)
    return result


def _all_files(base: Path) -> list[Path]:
    """Every provider's month files. Raises like `_provider_files`."""
    try:
        return [base / path.name for path in base.iterdir() if FILE_RE.fullmatch(path.name)]
    except FileNotFoundError:
        return []


def _tail_lines(path: Path) -> list[bytes]:
    try:
        with path.open("rb") as handle:
            size = os.fstat(handle.fileno()).st_size
            offset = max(0, size - TAIL_BYTES)
            handle.seek(offset)
            data = handle.read()
    except FileNotFoundError:
        return []
    parts = data.split(b"\n")
    if offset:
        parts = parts[1:]  # the first piece may start mid-line
    return [part for part in parts if part]


def _append_bytes(path: Path, data: bytes) -> None:
    """One write of whole lines; a torn last line is closed off first so it spoils only itself."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        handle.seek(0, os.SEEK_END)
        size = handle.tell()
        if size:
            handle.seek(size - 1)
            if handle.read(1) != b"\n":
                data = b"\n" + data
            handle.seek(0, os.SEEK_END)
        handle.write(data)


def _remove_file(path: Path) -> None:
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


def _link_new(path: Path, payload: bytes) -> bool:
    """Create `path` with `payload` through a temp file; False when something already exists there."""
    temp = path.with_name(f".{path.name}.{os.getpid()}.{os.urandom(4).hex()}.tmp")
    try:
        with temp.open("wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(temp, path)
        except FileExistsError:
            return False
        return True
    finally:
        try:
            os.unlink(temp)
        except OSError:
            pass


def _reset_moved(before: float | None, after: float | None) -> bool:
    if before is None or after is None:
        return (before is None) != (after is None)
    return abs(before - after) > RESET_MOVE_SECONDS


def _default_history_on(provider: str) -> bool:
    try:
        from . import features, ledger_service
        if not features.enabled("ledger"):
            return False
        service = ledger_service.current()
        return service is not None and bool(service.collect.get(provider))
    except Exception:
        return False


def _call_account(account: Callable[[], Any]) -> str | None:
    try:
        value = account()
    except Exception:
        return None
    if isinstance(value, str) and value.strip():
        return value
    return None


class LimitReadings:
    def __init__(self, root: Path | str, *, clock: Callable[[], float] = time.time,
                 may_write: Callable[[], bool] | None = None,
                 history_on: Callable[[str], bool] | None = None) -> None:
        self.root = Path(root)
        self.dir = self.root / "limit-readings"
        self.clock = clock
        self.may_write = may_write if may_write is not None else _instance_mutex_held
        self.history_on = history_on if history_on is not None else _default_history_on
        self._loaded: set[str] = set()
        self._seen: dict[tuple[str, str], dict[str, Any]] = {}
        self._last: dict[tuple[str, str], dict[str, Any]] = {}
        self._recent: dict[tuple[str, str], list[float]] = {}
        self._queue: dict[tuple[str, str], list[dict[str, Any]]] = {}
        self._carry: dict[tuple[str, str], float | None] = {}
        self._known: dict[str, str] = {}
        self._pause_until: dict[str, float] = {}
        self._secret: bytes | None = None
        self._retained_at: float | None = None
        self._warned: set[str] = set()

    # ----- public -----

    def record(self, provider: str, readings: Iterable[Reading], *, account: str | Callable[[], str | None] | None = None
               ) -> None:
        try:
            self._record(provider, readings, account)
        except Exception:
            self._warn_once("record", "limit readings: a save failed and was skipped")

    def delete(self, provider: str) -> None:
        if provider not in PROVIDERS:
            raise ValueError(f"unknown provider: {provider}")
        errors: list[OSError] = []
        with _LOCK:
            self._drop_state_locked(provider)
            try:
                for path in _provider_files(self.dir, provider):
                    self._remove_into(path, errors)
                if not _all_files(self.dir):
                    self._secret = None
                    self._remove_into(self.dir / SECRET_NAME, errors)
                    for path in self.dir.glob(f".{SECRET_NAME}.*.tmp"):  # left by a stop while it was being made
                        self._remove_into(path, errors)
            except OSError as exc:  # the folder can't be listed, so nothing says the files are gone
                errors.append(exc)
        if errors:
            raise OSError(f"could not delete {len(errors)} limit readings file(s) for {provider}") from errors[0]

    @staticmethod
    def _remove_into(path: Path, errors: list[OSError]) -> None:
        try:
            _remove_file(path)
        except OSError as exc:
            errors.append(exc)

    # ----- recording -----

    def _record(self, provider: str, readings: Iterable[Reading], account: Any) -> None:
        if provider not in PROVIDERS:
            return
        cands = [cand for cand in (_clean(reading) for reading in readings) if cand is not None]
        if not cands:
            return
        callable_account = callable(account)
        with _LOCK:
            now = self.clock()
            if not self._writable_locked():
                return
            self._load_locked(provider)
            accepted = self._accepted_locked(provider, cands, now)
            if not accepted:
                return
            if any(cand["reset"] is not None for cand, _ in accepted):
                self._retain_locked(now)
            if not self._history(provider):
                return
            if not callable_account or self._pause_until.get(provider, 0.0) > now:
                self._commit_locked(provider, cands, now, None if callable_account else account, from_call=False)
                return
            if not self._any_due_locked(provider, accepted):
                # Nothing to write, but last seen must move and queued lines get their retry.
                self._commit_locked(provider, cands, now, None, from_call=False)
                return
        key = _call_account(account)  # outside the lock: a provider call may take seconds
        with _LOCK:
            now = self.clock()
            if not self._writable_locked():
                return
            self._load_locked(provider)
            if key is None:
                self._pause_until[provider] = now + ACCOUNT_PAUSE_SECONDS
            if not self._history(provider):
                return
            self._commit_locked(provider, cands, now, key, from_call=True)

    def _writable_locked(self) -> bool:
        return _owner_check(self.may_write)

    def _history(self, provider: str) -> bool:
        try:
            return bool(self.history_on(provider))
        except Exception:
            return False

    def _accepted_locked(self, provider: str, cands: list[dict[str, Any]], now: float
                         ) -> list[tuple[dict[str, Any], float | None]]:
        result = []
        for cand in cands:
            ok, prev_default = self._accept_locked(provider, cand, now)
            if ok:
                result.append((cand, prev_default))
        return result

    def _accept_locked(self, provider: str, cand: dict[str, Any], now: float) -> tuple[bool, float | None]:
        """Rules 2-4 of 'Which readings are accepted'. Forgets a last-seen time that is in the future."""
        at = cand["at"]
        if not now - FRESH_PAST_SECONDS <= at <= now + FUTURE_SLACK_SECONDS:
            return False, None
        if cand["reset"] is not None and not at - RESET_SLACK_SECONDS <= cand["reset"] <= (
                at + cand["length"] + RESET_SLACK_SECONDS):
            return False, None
        key = (provider, cand["w"])
        seen = self._seen.get(key)
        if seen is not None and seen["at"] > now + FUTURE_SLACK_SECONDS:
            del self._seen[key]
            seen = None
            if key in self._last and self._last[key]["at"] > now + FUTURE_SLACK_SECONDS:
                del self._last[key]
        if seen is not None and at <= seen["at"]:
            return False, None
        if seen is not None:
            return True, seen["at"]
        earlier = [t for t in self._recent.get(key, []) if t < at]
        return True, (max(earlier) if earlier else None)

    def _any_due_locked(self, provider: str, accepted: list[tuple[dict[str, Any], float | None]]) -> bool:
        for cand, prev_default in accepted:
            line = self._line(cand, prev_default, None)
            if self._due_locked(provider, (provider, cand["w"]), line, acct_known=False):
                return True
        return False

    def _commit_locked(self, provider: str, cands: list[dict[str, Any]], now: float, account: str | None,
                       *, from_call: bool) -> None:
        changed = False
        if from_call and account is not None:
            known = self._known.get(provider)
            changed = known is not None and account != known
            self._known[provider] = account
        line_key = None if changed else account
        acct = self._account_code(provider, line_key)
        # A callable that wasn't asked says nothing about the account, so it can't count as a change.
        acct_known = account is not None or from_call
        self._flush_locked(provider)
        for cand in cands:
            accepted, prev_default = self._accept_locked(provider, cand, now)
            if not accepted:
                continue
            key = (provider, cand["w"])
            line = self._line(cand, prev_default, acct)
            if self._due_locked(provider, key, line, acct_known=acct_known):
                if key in self._carry:
                    carried = self._carry.pop(key)
                    if carried is None or carried < line["at"]:  # later than the line only after the clock moved back
                        line["prev"] = carried
                self._write_locked(provider, key, line)
            self._seen[key] = dict(line)

    def _line(self, cand: dict[str, Any], prev: float | None, acct: str | None) -> dict[str, Any]:
        line: dict[str, Any] = {"v": FORMAT_VERSION, "w": cand["w"], "used": cand["used"], "reset": cand["reset"],
                                "at": cand["at"], "prev": prev, "src": cand["src"], "acct": acct,
                                "plan": cand["plan"], "absent": cand["absent"]}
        return line

    def _due_locked(self, provider: str, key: tuple[str, str], line: dict[str, Any], *, acct_known: bool) -> bool:
        last = self._last.get(key)
        if last is None:
            return True
        if line["used"] != last["used"]:
            return True
        if line["used"] is not None and line["used"] > 0 and _reset_moved(last["reset"], line["reset"]):
            return True
        if line["absent"] != bool(last.get("absent")):
            return True
        if acct_known and provider == "Claude" and line["acct"] != last.get("acct"):
            return True
        if line["plan"] is not None and line["plan"] != last.get("plan"):
            return True
        return line["at"] - last["at"] >= SAME_VALUE_SECONDS

    def _write_locked(self, provider: str, key: tuple[str, str], line: dict[str, Any]) -> None:
        queue = self._queue.setdefault(key, [])
        self._last[key] = line
        self._note_recent(key, line["at"])
        if queue:
            self._enqueue_locked(key, line)
            return
        result = self._append(provider, line)
        if result == "failed":
            self._enqueue_locked(key, line)
        elif result == "dropped":
            self._carry[key] = line["prev"]  # the next saved line reaches back to the last one that was saved

    def _append(self, provider: str, line: dict[str, Any]) -> str:
        path = self.dir / f"{provider}-{_month_of(line['at'])}.jsonl"
        data = _encode(line)
        try:
            size = path.stat().st_size if path.exists() else 0
            if size + len(data) > MAX_FILE_BYTES:
                self._warn_once("cap", "limit readings: a month file reached its size cap; lines dropped")
                return "dropped"
            _append_bytes(path, data)
            return "ok"
        except OSError:
            self._warn_once("append", "limit readings: a write failed; lines are kept and retried")
            return "failed"

    def _enqueue_locked(self, key: tuple[str, str], line: dict[str, Any]) -> None:
        queue = self._queue.setdefault(key, [])
        if len(queue) >= QUEUE_LIMIT:
            dropped = queue.pop(0)
            if queue:
                queue[0]["prev"] = dropped["prev"]
            else:
                self._carry[key] = dropped["prev"]
            self._warn_once("queue", "limit readings: retry queue full; oldest line dropped")
        queue.append(line)

    def _flush_locked(self, provider: str) -> None:
        for key, queue in self._queue.items():
            if key[0] != provider:
                continue
            while queue:
                result = self._append(provider, queue[0])
                if result == "failed":
                    break
                done = queue.pop(0)
                if result == "dropped" and queue:
                    queue[0]["prev"] = done["prev"]
                elif result == "dropped":
                    self._carry[key] = done["prev"]

    def _note_recent(self, key: tuple[str, str], at: float) -> None:
        times = self._recent.setdefault(key, [])
        times.append(at)
        if len(times) > 512:
            del times[:-512]

    def _load_locked(self, provider: str) -> None:
        if provider in self._loaded:
            return
        # A read error leaves the provider unloaded: its reading is skipped and the next one loads again.
        for path in _provider_files(self.dir, provider)[-2:]:
            for raw in _tail_lines(path):
                line = _parse_line(raw)
                if line is None:
                    continue
                key = (provider, line["w"])
                self._last[key] = line
                self._seen[key] = dict(line)
                self._note_recent(key, line["at"])
        self._loaded.add(provider)

    def _drop_state_locked(self, provider: str) -> None:
        for table in (self._seen, self._last, self._recent, self._queue, self._carry):
            for key in [key for key in table if key[0] == provider]:
                del table[key]
        self._known.pop(provider, None)
        self._pause_until.pop(provider, None)

    def _retain_locked(self, now: float) -> None:
        if self._retained_at is not None and 0 <= now - self._retained_at < RETENTION_SECONDS:
            return
        current = datetime.fromtimestamp(now, tz=timezone.utc)
        oldest_kept = current.year * 12 + (current.month - 1) - KEEP_MONTHS_BEFORE
        try:
            paths = _all_files(self.dir)
        except OSError:
            return  # tried again at the next reading
        clean = True
        for path in paths:
            match = FILE_RE.fullmatch(path.name)
            if match is None or not 1 <= int(match.group(3)) <= 12:
                continue
            if int(match.group(2)) * 12 + int(match.group(3)) - 1 < oldest_kept:
                try:
                    _remove_file(path)
                except OSError:
                    clean = False
                    self._warn_once("retention", "limit readings: an old file could not be removed")
        if clean:
            self._retained_at = now

    def _account_code(self, provider: str, key: str | None) -> str | None:
        if key is None:
            return None
        secret = self._load_secret()
        if secret is None:
            return None
        digest = hmac.new(secret, f"{provider}\n{key}".encode("utf-8"), hashlib.sha256)
        return digest.hexdigest()[:ACCOUNT_CODE_CHARS]

    def _load_secret(self) -> bytes | None:
        if self._secret is not None:
            return self._secret
        path = self.dir / SECRET_NAME
        try:
            data: bytes | None = path.read_bytes()
        except FileNotFoundError:
            data = None
        except OSError:
            return None
        if data is not None and len(data) == SECRET_BYTES:
            self._secret = data
            return data
        fresh = os.urandom(SECRET_BYTES)
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            if data is None:
                if not _link_new(path, fresh):
                    data = path.read_bytes()
                    if len(data) != SECRET_BYTES:
                        return None
                    self._secret = data
                    return data
            else:
                atomic_write_bytes(path, fresh)
        except OSError:
            return None
        self._secret = fresh
        return fresh

    def _warn_once(self, tag: str, message: str) -> None:
        if tag not in self._warned:
            self._warned.add(tag)
            _log.warning(message)


_DEFAULT: LimitReadings | None = None


def default() -> LimitReadings:
    """The one shared instance for the app's state root, created on first use."""
    global _DEFAULT
    with _LOCK:
        if _DEFAULT is None:
            from . import product
            _DEFAULT = LimitReadings(product.state_root())
        return _DEFAULT


def record(provider: str, readings: Iterable[Reading], *, account: str | Callable[[], str | None] | None = None
           ) -> None:
    try:
        default().record(provider, readings, account=account)
    except Exception:
        _log.warning("limit readings: a save failed and was skipped")


def delete(provider: str) -> None:
    default().delete(provider)


def read_lines(root: Path | str, provider: str) -> list[dict[str, Any]]:
    """Tolerant reader. Keeps file order; drops a line if any later line of its window has an earlier `at`."""
    if provider not in PROVIDERS:
        return []
    base = Path(root) / "limit-readings"
    with _LOCK:
        parsed: list[dict[str, Any]] = []
        for path in _provider_files(base, provider):
            try:
                data = path.read_bytes()
            except OSError:
                continue
            for raw in data.split(b"\n"):
                if raw:
                    line = _parse_line(raw)
                    if line is not None:
                        parsed.append(line)
    flags = [False] * len(parsed)
    for window in WINDOW_LENGTH:
        later = math.inf
        for index in reversed([i for i, line in enumerate(parsed) if line["w"] == window]):
            at = parsed[index]["at"]
            flags[index] = at <= later
            later = min(later, at)
    return [line for line, keep in zip(parsed, flags) if keep]
