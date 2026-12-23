"""Runtime feature switches, stored separately from the strict provider policy."""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

from . import product, claude_statusline

ENV = {"live_usage": "TOKEN_TRACKER_CLAUDE_LIVE_USAGE", "ledger": "TOKEN_TRACKER_LEDGER",
       "claude_send": "TOKEN_TRACKER_CLAUDE_SEND"}
_lock = threading.RLock()
_cache = {}
SETTLED_NS = 2_000_000_000
_send_at_start = None


def mark_send_start(value):
    global _send_at_start
    with _lock:
        if _send_at_start is None:
            _send_at_start = bool(value)


MAX_BYTES = 64 * 1024


def _switches(doc):
    """The saved switches, or None for a document this version does not fully understand."""
    if (not isinstance(doc, dict) or doc.get("schemaVersion") != 1 or
            set(doc) - ({"schemaVersion"} | set(ENV)) or
            any(type(doc[k]) is not bool for k in ENV if k in doc)):
        return None
    return {k: doc[k] for k in ENV if k in doc}


def _read(root):
    path = root / "features.json"
    try:
        # Avoid opening directory handles when the store does not exist yet.
        path.lstat()
        with claude_statusline._guard_directories(root):
            info = claude_statusline._check_path(path, directory=False)
            if info.st_size > MAX_BYTES:
                return {}
            signature = (info.st_mtime_ns, info.st_size)
            cached = _cache.get(str(path))
            if cached and cached[0] == signature:
                return dict(cached[1])
            with claude_statusline._open_checked(path) as stream:
                doc = json.load(stream)
        values = _switches(doc)
        if values is None:
            return {}
        # A second write can share a new file's time and size, so remember it only once it has settled.
        if time.time_ns() - info.st_mtime_ns > SETTLED_NS:
            _cache[str(path)] = (signature, values)
        else:
            _cache.pop(str(path), None)
        return dict(values)
    except (OSError, ValueError, TypeError, RecursionError):
        _cache.pop(str(path), None)
        return {}


def state(name, *, root=None, environ=None):
    if name not in ENV:
        raise ValueError("unknown feature")
    root = Path(root) if root is not None else product.state_root()
    env = os.environ if environ is None else environ
    with _lock:
        persisted = _read(root).get(name)
        raw = env.get(ENV[name])
        locked = raw is not None
        # Invalid explicit values fail closed, just like an explicit denial.
        effective = ((raw == "1" if name == "ledger" else str(raw).strip().lower() in {"1", "true", "on"})
                     if locked else bool(persisted))
        return {"persisted": persisted, "effective": effective, "env_locked": locked,
                "restart_pending": bool(name == "claude_send" and _send_at_start is not None
                                        and effective != _send_at_start)}


def enabled(name, **kwargs):
    return state(name, **kwargs)["effective"]


def _write(path, payload):
    """Replace ``path`` inside the directory guard, checking again that it is not a link just before the replace."""
    def still_safe():
        claude_statusline._check_path(path, allow_missing=True, directory=False)
        return True
    still_safe()
    product.atomic_write_bytes(path, payload, before_replace=still_safe)


def _read_for_save(path):
    """Saved switches to merge into, unlike _read never mistaking a file it cannot use for an empty one.

    Damaged JSON is copied to ``features.json.bad``, which keeps only the newest damaged copy.
    """
    if claude_statusline._check_path(path, allow_missing=True, directory=False) is None:
        return {}
    with claude_statusline._open_checked(path) as stream:
        raw = stream.read(MAX_BYTES + 1)
    values = None
    if len(raw) <= MAX_BYTES:
        try:
            doc = json.loads(raw)
        except (ValueError, RecursionError):
            _write(path.with_name(path.name + ".bad"), raw)
            return {}
        values = _switches(doc)
    if values is None:
        raise ValueError("The settings file is in a format this version doesn't know, so it could not be changed.")
    return values


def save(name, value, *, root=None, environ=None):
    if name not in ENV or type(value) is not bool:
        raise ValueError("invalid feature")
    root = Path(root) if root is not None else product.state_root()
    with _lock:
        if state(name, root=root, environ=environ)["env_locked"]:
            raise ValueError("feature is set by environment")
        with claude_statusline._guard_directories(root, create=True):
            path = root / "features.json"
            values = _read_for_save(path)
            values[name] = value
            _write(path, json.dumps({"schemaVersion": 1, **values}).encode("utf-8"))
            _cache.pop(str(path), None)
        return state(name, root=root, environ=environ)
