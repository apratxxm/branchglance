"""Claude Code rows in the Codex row contract, sourced from hook events.

Execution (running / waiting / compacting / terminal) comes only from the hook
event stream reduced by ``claude_events``. Transcripts supply identity, usage,
explicit terminal records and AskUserQuestion text, read at render time and
never persisted. A transcript alone can never produce Running.

Row titles (like Codex, whose titles come from the first prompt) are the
transcript's explicit custom title, else Claude's generated ai-title, with
path-like tokens removed and capped. They are read from the transcript at
render time only and never written to the hook event files.

Every row leaves through ``public_row``, an explicit allowlist: no objective,
preview, descriptions, errors, tool payloads or paths are ever exposed.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat as stat_module
import threading
import time
from array import array
from copy import deepcopy
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable

from . import claude_events, claude_hook, claude_hook_install

HOOK_COVERAGE_SECONDS = 150
ROW_WINDOW_SECONDS = 24 * 3600
ENDED_WINDOW_SECONDS = 6 * 3600
CHILD_WINDOW_SECONDS = 30 * 60
FALLBACK_LIMIT = 60
_ROWS_TTL = 1.0

PUBLIC_FIELDS = frozenset({
    "id", "title", "model", "workspace", "status", "statusSource", "statusObservedAt",
    "telemetryUnavailable", "metricsUnavailable", "stateSince", "compactionStartedAt", "stateDetail",
    "executionStatus", "executionSource", "executionObservedAt", "executionSince",
    "executionCompactionStartedAt", "executionTerminalAt", "executionActivity", "activity",
    "activityUnavailable", "pendingQuestion", "pendingOptions", "pendingQuestionAt", "pendingQuestionId",
    "contextTokens", "contextWindow", "contextPercent", "contextObservedAt", "contextModel",
    "lastRequest", "tokens", "turns", "usageUpdatedAt", "parentId", "agentName", "updatedAt",
    "recordSource", "lastValidAt", "resumable", "silentSince", "branch", "cacheTtlSeconds",
})
# A working chat with no events for longer than this has gone quiet for good.
QUIET_MAX_SECONDS = 30 * 60
# How long a tool call with no result yet keeps its row running without further events.
OPEN_CALL_SECONDS = 15 * 60
# A held row's observed time is brought up to now once it is this old.
_OPEN_CALL_REFRESH_SECONDS = 60


def claude_home() -> Path:
    return claude_hook_install.claude_config_dir()


def projects_root() -> Path:
    return claude_home() / "projects"


_PATHLIKE = re.compile(r"""(?:[A-Za-z]:[\\/]|\\\\|~[\\/]|\.{0,2}/)\S*|\S*[\\/]\S*""")


def public_model(value: Any) -> str | None:
    """A model id in Claude's fixed format or from a known table, else nothing (no free text or paths).

    Other than a Claude id, the result is always the table's own id, never the input.
    """
    from . import providers
    if not isinstance(value, str) or not 0 < len(value) <= 100:
        return None
    if claude_hook._MODEL.fullmatch(value):
        return value
    lowered = value.strip().lower()
    if lowered.startswith("anthropic/"):
        claude = lowered[len("anthropic/"):].removesuffix("[1m]")
        return claude if claude_hook._MODEL.fullmatch(claude) else None
    return providers._other_model_id(value) or providers._openai_model_id(value)


def public_agent_name(value: Any) -> str | None:
    return value if isinstance(value, str) and claude_hook._AGENT_TYPE.fullmatch(value) else None


def public_title(value: Any) -> str | None:
    """The explicit custom title with path-like tokens removed (render-time only)."""
    text = claude_hook.clean_text(value, 200)
    if not text:
        return None
    text = re.sub(r"\s+", " ", _PATHLIKE.sub(" ", text)).strip()
    return text[:80] or None


def row_title(transcript: dict[str, Any]) -> str | None:
    """Explicit custom title first, then Claude's generated ai-title."""
    return transcript.get("title") or transcript.get("ai_title")


def public_row(row: dict[str, Any]) -> dict[str, Any]:
    """The only projection of a Claude row that may reach the API."""
    return {key: value for key, value in row.items() if key in PUBLIC_FIELDS}


# --------------------------------------------------------------- transcripts

_PATHS: dict[str, str] = {}
_PATHS_LOCK = threading.Lock()
# Claude rewrites a transcript when it compacts, so for a moment the file has
# no title or model yet. Keep the last ones seen per session/agent.
_IDENTITY: dict[str, tuple[str | None, str | None, str | None]] = {}
_IDENTITY_LOCK = threading.Lock()
_IDENTITY_MAX = 512


def _remembered_identity(key: str, title: str | None, model: str | None,
                         branch: str | None) -> tuple[str | None, str | None, str | None]:
    """``branch`` is None when not recorded (keep the last one) and "" when cleared."""
    with _IDENTITY_LOCK:
        known_title, known_model, known_branch = _IDENTITY.pop(key, (None, None, None))
        title, model = title or known_title, model or known_model
        branch = known_branch if branch is None else branch
        _IDENTITY[key] = (title, model, branch)
        while len(_IDENTITY) > _IDENTITY_MAX:
            _IDENTITY.pop(next(iter(_IDENTITY)))
    return title, model, branch


_AGENT_DESCRIPTION_KIND = "claude-agent-descriptions"
_AGENT_DESCRIPTION_NEEDLES = (b'"Agent"', b'"Task"', b"agentId")
_AGENT_DESCRIPTION_MAX_CALLS = 512
_AGENT_ID_RE = re.compile(r"agentId:\s*([A-Za-z0-9_-]{1,128})")


def _tool_result_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(str(block.get("text", "")) for block in content if isinstance(block, dict))
    return ""


def _new_agent_description_state() -> dict[str, Any]:
    return {"calls": {}, "result": {}}


def _reduce_agent_descriptions(state: dict[str, Any], record: Any) -> None:
    """Keep only Agent/Task tool descriptions and the agent ids their results report."""
    if not isinstance(record, dict):
        return
    message = record.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list):
        return
    calls, result = state["calls"], state["result"]
    tool_result = record.get("toolUseResult")
    for block in content:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "tool_use" and block.get("name") in {"Agent", "Task"}:
            tool_input = block.get("input")
            description = tool_input.get("description") if isinstance(tool_input, dict) else None
            if isinstance(block.get("id"), str) and isinstance(description, str):
                calls[block["id"]] = description
                while len(calls) > _AGENT_DESCRIPTION_MAX_CALLS:
                    calls.pop(next(iter(calls)))
        elif block.get("type") == "tool_result" and block.get("tool_use_id") in calls:
            agent_id = tool_result.get("agentId") if isinstance(tool_result, dict) else None
            if not isinstance(agent_id, str):
                found = _AGENT_ID_RE.search(_tool_result_text(block.get("content")))
                agent_id = found.group(1) if found else None
            if agent_id:
                result[agent_id] = calls[block["tool_use_id"]]
                while len(result) > _AGENT_DESCRIPTION_MAX_CALLS:
                    result.pop(next(iter(result)))


def _agent_descriptions(parent: Path | None) -> dict[str, str]:
    """Subagent id -> the Agent tool's `description`, read from the parent transcript.

    Shares the incremental JSONL reader: only bytes appended since the last stat are
    read, and only matching lines are decoded. Prompts and other text are never kept.
    """
    if parent is None:
        return {}
    from . import providers
    specs = _claude_transcript_reducer_specs()
    providers._incremental_jsonl_reduce_group(parent, specs)
    state = _run_claude_transcript_reducer(_AGENT_DESCRIPTION_KIND, parent)
    result = state.get("result") if isinstance(state, dict) else None
    return dict(result) if isinstance(result, dict) else {}


_AGENT_META_KIND = "claude-agent-meta"
_AGENT_META_MAX_BYTES = 64 * 1024
_AGENT_META_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,128}")


def _read_agent_meta(path: Path) -> tuple[str | None, str | None]:
    """(description, parentAgentId) from a subagent's meta.json; untrusted, so size and format checked."""
    try:
        if path.stat().st_size > _AGENT_META_MAX_BYTES:
            return None, None
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError, RecursionError):
        return None, None
    if not isinstance(data, dict):
        return None, None
    description, parent_id = data.get("description"), data.get("parentAgentId")
    return (description if isinstance(description, str) else None,
            parent_id if isinstance(parent_id, str) and _AGENT_META_ID_RE.fullmatch(parent_id) else None)


def _agent_meta(parent: Path | None, agent_id: str) -> tuple[str | None, str | None]:
    """One subagent's own `agent-<id>.meta.json`, written when it starts.

    Available while the subagent runs, before the parent's tool_result exists. The
    file sits beside the subagent transcripts and is read through the path stat memo.
    """
    if parent is None or not _AGENT_META_ID_RE.fullmatch(agent_id):
        return None, None
    from . import providers
    path = parent.with_suffix("") / "subagents" / f"agent-{agent_id}.meta.json"
    return providers._file_memo(_AGENT_META_KIND, path, lambda: _read_agent_meta(path))


def _parent_agent(aid: str, parents: dict[str, str | None]) -> str | None:
    """The agent that started ``aid``, or None for the chat itself.

    ``parents`` maps every agent known in the chat to its recorded parent. An
    unknown parent, or a chain that loops back to ``aid``, falls back to the chat.
    """
    parent = parents.get(aid)
    if parent is None or parent not in parents:
        return None
    node, seen = parent, set()
    while node in parents and node not in seen:
        if node == aid:
            return None
        seen.add(node)
        node = parents[node]
    return parent


def _agent_tree(children: dict[str, dict[str, Any]], shown: set[str],
                transcript: Path | None) -> tuple[dict[str, str | None], set[str], dict[str, str | None]]:
    """For one chat: parent per agent, ``shown`` widened to every ancestor, and each meta description."""
    meta = {aid: _agent_meta(transcript, aid) for aid in children}
    recorded = {aid: parent_id for aid, (_, parent_id) in meta.items()}
    parents = {aid: _parent_agent(aid, recorded) for aid in children}
    kept = set(shown)
    for aid in shown:
        node = parents[aid]
        while node is not None and node not in kept:
            kept.add(node)
            node = parents[node]
    return parents, kept, {aid: description for aid, (description, _) in meta.items()}


def find_transcript(session_id: str, agent_id: str = "", root: Path | None = None) -> Path | None:
    """Locate a session (or subagent) transcript by id. The location stays internal."""
    base = root or projects_root()
    cache_key = f"{base}|{session_id}|{agent_id}"
    with _PATHS_LOCK:
        cached = _PATHS.get(cache_key)
    if cached and os.path.isfile(cached):
        return Path(cached)
    found: Path | None = None
    try:
        with os.scandir(base) as projects:
            for project in projects:
                if not project.is_dir(follow_symlinks=False):
                    continue
                if agent_id:
                    candidate = Path(project.path) / session_id / "subagents" / f"agent-{agent_id}.jsonl"
                else:
                    candidate = Path(project.path) / f"{session_id}.jsonl"
                if candidate.is_file():
                    found = candidate
                    break
    except OSError:
        return None
    if found is not None:
        with _PATHS_LOCK:
            _PATHS[cache_key] = str(found)
    return found


def _epoch(value: Any) -> float | None:
    from . import providers
    return providers._timestamp_epoch(value)


def _new_transcript_state() -> dict[str, Any]:
    return {"model": None, "usage": None, "usage_ts": None, "cur_id": None, "cur_total": 0, "tokens": 0,
            "turns": 0, "title": None, "ai_title": None, "workspace": None, "last_conv_ts": None, "asks": {}, "open_asks": {},
            "explicit": None, "entrypoint": None, "interrupt_ts": None, "branch": None, "cache_ttl": None}


_INTERRUPT_MARKER_PREFIX = "[Request interrupted by user"


def _usage_numbers(usage: Any) -> dict[str, int] | None:
    if not isinstance(usage, dict):
        return None

    def number(name: str) -> int:
        value = usage.get(name)
        return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0

    creation = number("cache_creation_input_tokens")
    nested = usage.get("cache_creation")
    if isinstance(nested, dict):
        creation = max(creation, sum(v for v in nested.values() if isinstance(v, int) and v >= 0))
    return {"input": number("input_tokens"), "cached": number("cache_read_input_tokens"),
            "creation": creation, "output": number("output_tokens")}


def _cache_write_ttl(usage: Any) -> int | None:
    """Lifetime of the cache this request wrote, in seconds; None when it wrote none."""
    nested = usage.get("cache_creation") if isinstance(usage, dict) else None
    if not isinstance(nested, dict):
        return None
    for name, seconds in (("ephemeral_1h_input_tokens", 3600), ("ephemeral_5m_input_tokens", 300)):
        value = nested.get(name)
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return seconds
    return None


def _placeholder_record(message: dict[str, Any]) -> bool:
    """A "<synthetic>" or zero-usage record: no request was made, so it describes nothing."""
    model = message.get("model")
    if isinstance(model, str) and model.startswith("<"):
        return True
    numbers = _usage_numbers(message.get("usage"))
    return numbers is not None and not sum(numbers.values())


def _reduce_transcript(state: dict[str, Any], item: Any) -> None:
    from . import providers
    if not isinstance(item, dict):
        return
    kind = item.get("type")
    stamp = _epoch(item.get("timestamp"))
    if state["workspace"] is None and isinstance(item.get("cwd"), str):
        state["workspace"] = claude_hook.workspace_label(item["cwd"])
    if state["entrypoint"] is None and isinstance(item.get("entrypoint"), str):
        state["entrypoint"] = item["entrypoint"][:16]
    message = item.get("message") if isinstance(item.get("message"), dict) else {}
    placeholder = _placeholder_record(message)
    if "gitBranch" in item and not placeholder:
        state["branch"] = providers.public_branch(item["gitBranch"]) or ""  # "" clears
    if kind == "custom-title":
        title = public_title(item.get("customTitle"))
        if title:
            state["title"] = title
        return
    if kind == "ai-title":
        title = public_title(item.get("aiTitle"))
        if title:
            state["ai_title"] = title
        return
    if kind == "result":
        if stamp is not None:
            state["explicit"] = ("failed" if item.get("is_error") else "completed", stamp)
        return
    if kind not in {"user", "assistant"}:
        return
    if stamp is not None:
        state["last_conv_ts"] = stamp if state["last_conv_ts"] is None else max(state["last_conv_ts"], stamp)
    content = message.get("content")
    blocks = [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
    if kind == "user":
        state["explicit"] = None
        interrupted = isinstance(content, str) and content.startswith(_INTERRUPT_MARKER_PREFIX)
        if not interrupted:
            interrupted = any(block.get("type") == "text" and isinstance(block.get("text"), str)
                              and block["text"].startswith(_INTERRUPT_MARKER_PREFIX) for block in blocks)
        if interrupted and stamp is not None:
            previous = state.get("interrupt_ts")
            state["interrupt_ts"] = stamp if previous is None else max(previous, stamp)
        for block in blocks:
            if block.get("type") == "tool_result":
                state["open_asks"].pop(block.get("tool_use_id"), None)
        return
    model = message.get("model")
    if isinstance(model, str) and model and not placeholder:
        if model != state["model"]:
            state["cache_ttl"] = None  # each model keeps its own cache
        state["model"] = model
    numbers = _usage_numbers(message.get("usage"))
    if numbers:
        total = sum(numbers.values())
        identity = message.get("id") if isinstance(message.get("id"), str) else None
        if identity is None or identity != state["cur_id"]:
            state["tokens"] += state["cur_total"]
            state["cur_id"], state["cur_total"] = identity, total
            state["turns"] += 1
        else:
            state["cur_total"] = max(state["cur_total"], total)
        if not placeholder:
            state["usage"], state["usage_ts"] = numbers, stamp
            state["cache_ttl"] = _cache_write_ttl(message.get("usage")) or state["cache_ttl"]
    for block in blocks:
        if block.get("type") == "tool_use" and block.get("name") in {"AskUserQuestion", "ask_user_question"}:
            tuid = block.get("id")
            if isinstance(tuid, str):
                entry = {"q": providers._question_text(block.get("input")),
                         "opts": providers._question_options(block.get("input")), "ts": stamp}
                state["asks"][tuid] = entry
                state["open_asks"][tuid] = stamp
                while len(state["asks"]) > 8:
                    state["asks"].pop(next(iter(state["asks"])))
                while len(state["open_asks"]) > 8:
                    state["open_asks"].pop(next(iter(state["open_asks"])))
    if message.get("stop_reason") in {"end_turn", "stop_sequence"} and stamp is not None and not state["open_asks"]:
        state["explicit"] = ("completed", stamp)


# Only records whose message carries usage counts reach _reduce_usage's state.
_USAGE_NEEDLES = (b'"usage"',)


_TITLE_KIND = "claude-code-title"
_TITLE_NEEDLES = (b'"custom-title"', b'"ai-title"')


def _new_title_state() -> dict[str, Any]:
    return {"title": None, "ai_title": None}


def _reduce_title(state: dict[str, Any], item: Any) -> None:
    if not isinstance(item, dict):
        return
    for kind, source, target in (("custom-title", "customTitle", "title"), ("ai-title", "aiTitle", "ai_title")):
        if item.get("type") == kind:
            state[target] = public_title(item.get(source)) or state[target]


_CLAUDE_TRANSCRIPT_REDUCER_SPECS: tuple[dict[str, Any], ...] | None = None


def _claude_transcript_reducer_specs() -> tuple[dict[str, Any], ...]:
    """Reducers that share one Claude Code transcript in a snapshot build."""
    global _CLAUDE_TRANSCRIPT_REDUCER_SPECS
    if _CLAUDE_TRANSCRIPT_REDUCER_SPECS is None:
        _CLAUDE_TRANSCRIPT_REDUCER_SPECS = (
        {"kind": "claude-code-transcript", "initial_state": _new_transcript_state,
         "reduce_record": lambda state, item: _reduce_transcript(state, item),
         "unavailable": _new_transcript_state()},
        {"kind": _AGENT_DESCRIPTION_KIND, "initial_state": _new_agent_description_state,
         "reduce_record": lambda state, item: _reduce_agent_descriptions(state, item),
         "project": lambda state: {"result": dict(state["result"])},
         "unavailable": {"result": {}}, "needles": _AGENT_DESCRIPTION_NEEDLES},
        {"kind": _USAGE_KIND, "initial_state": _new_usage_state,
         "reduce_record": lambda state, item: _reduce_usage(state, item),
         "unavailable": None, "needles": _USAGE_NEEDLES},
        {"kind": _TITLE_KIND, "initial_state": _new_title_state,
         "reduce_record": lambda state, item: _reduce_title(state, item),
         "unavailable": _new_title_state(), "needles": _TITLE_NEEDLES},
        )
    return _CLAUDE_TRANSCRIPT_REDUCER_SPECS


def _claude_totals_reducer_specs() -> tuple[dict[str, Any], ...]:
    """What the 31-day totals need. Every one has needles, so most lines are skipped without parsing."""
    return tuple(spec for spec in _claude_transcript_reducer_specs() if spec["kind"] in {_USAGE_KIND, _TITLE_KIND})


def _run_claude_transcript_reducer(kind: str, path: Path) -> Any:
    from . import providers
    spec = next(spec for spec in _claude_transcript_reducer_specs() if spec["kind"] == kind)
    args = {"kind": kind, **{name: value for name, value in spec.items() if name != "kind"}}
    return providers._incremental_jsonl_reduce(path=path, **args)


def transcript_summary(path: Path | None) -> dict[str, Any]:
    if path is None:
        return _new_transcript_state()
    from . import providers
    providers._incremental_jsonl_reduce_group(path, _claude_transcript_reducer_specs())
    state = _run_claude_transcript_reducer("claude-code-transcript", path)
    return state if isinstance(state, dict) else _new_transcript_state()


# ---------------------------------------------------------------------- rows

_EXPLICIT = {"completed": "idle", "failed": "failed"}
_STATUS = {"waiting": "needs input", "compacting": "compacting", "running": "running",
           "idle": "idle", "failed": "failed"}


def _context_fields(transcript: dict[str, Any], model: str | None, reset_at: float | None) -> dict[str, Any]:
    from . import providers
    usage, observed = transcript.get("usage"), transcript.get("usage_ts")
    empty = {"contextTokens": None, "contextWindow": None, "contextPercent": None,
             "contextObservedAt": None, "contextModel": None, "lastRequest": None}
    if not usage:
        return empty
    if reset_at is not None and (observed is None or observed < reset_at):
        return empty  # context resets after a compaction until the next recorded request
    tokens = usage["input"] + usage["cached"] + usage["creation"]
    model = public_model(transcript.get("model")) or model
    window = providers._claude_chat_window(model, tokens) if model else None
    return {
        "contextTokens": tokens, "contextWindow": window,
        "contextPercent": round(tokens * 100 / window) if window else None,
        "contextObservedAt": claude_events.iso(observed), "contextModel": model,
        "lastRequest": {"input": tokens, "cached": usage["cached"], "output": usage["output"]},
    }


def _hook_row(entry: dict[str, Any], root_entry: dict[str, Any] | None, now: float,
              projects: Path | None, events_path: str, parent_aid: str | None = None,
              meta_description: str | None = None) -> dict[str, Any]:
    state = entry["state"]
    sid, aid = entry["sid"], entry["aid"]
    root_state = root_entry["state"] if root_entry else state
    path = find_transcript(sid, aid, projects)
    transcript = transcript_summary(path)
    execution = {k: entry[k] for k in (
        "executionStatus", "executionSource", "executionObservedAt", "executionSince",
        "executionCompactionStartedAt", "executionTerminalAt", "executionActivity", "stateDetail")}
    status = execution["executionStatus"]
    # Hook coverage: conversation records far newer than the last hook event
    # mean hooks stopped reporting. Fall back without inferring anything.
    last_conv = transcript.get("last_conv_ts")
    last_hook = max(state["last"] or 0, state["sub_activity"] or 0)
    uncovered = (last_conv is not None and last_conv - last_hook > HOOK_COVERAGE_SECONDS
                 and execution["stateDetail"] != "finished")
    asking = [tuid for tuid in transcript.get("open_asks", {}) if tuid in transcript.get("asks", {})]
    if uncovered:
        explicit = transcript.get("explicit")
        execution.update(executionStatus="unavailable", executionSource="unavailable",
                         executionObservedAt=None, executionSince=None, executionCompactionStartedAt=None,
                         executionTerminalAt=None, executionActivity=None, stateDetail=None)
        status = "unavailable"
    # Subagents are named by the Agent tool's description; the type stays as agentName.
    described = None
    if aid:
        parent = find_transcript(sid, "", projects)
        # Parent tool_use/tool_result first; the subagent's own meta.json while the result is pending.
        described = (public_title(_agent_descriptions(parent).get(aid))
                     or public_title(meta_description))
    title, model, branch = _remembered_identity(
        f"{sid}:{aid or ''}", described if aid else row_title(transcript),
        public_model(transcript.get("model")) or public_model(state.get("model")), transcript.get("branch"))
    row: dict[str, Any] = {
        "id": sid if not aid else f"{sid}:{aid}",
        "title": title,
        # Per-agent model facts: a child uses its own transcript or hook model,
        # never the parent's. Process/workspace stay session-wide (root_state).
        "model": model,
        "workspace": root_state.get("workspace") or transcript.get("workspace"),
        "recordSource": "hook",
        "branch": branch or None,
        "cacheTtlSeconds": transcript.get("cache_ttl"),
        "updatedAt": claude_events.iso(max(state["last"] or 0, transcript.get("last_conv_ts") or 0) or None),
        "tokens": (transcript["tokens"] + transcript["cur_total"]) or None,
        "turns": transcript["turns"] or None,
        "usageUpdatedAt": claude_events.iso(transcript.get("usage_ts")),
        **execution,
        "activity": execution["executionActivity"],
        "activityUnavailable": status == "unavailable",
        "pendingQuestion": None, "pendingOptions": None, "pendingQuestionAt": None, "pendingQuestionId": None,
        "compactionStartedAt": execution["executionCompactionStartedAt"],
        "stateSince": execution["executionSince"] or execution["executionTerminalAt"],
        "statusObservedAt": execution["executionObservedAt"],
    }
    # `claude --resume <id>` only makes sense for a CLI-origin root session with a known id.
    row["resumable"] = (not aid) and transcript.get("entrypoint") == "cli"
    if aid:
        row["parentId"] = f"{sid}:{parent_aid}" if parent_aid else sid
        row["agentName"] = public_agent_name(state.get("atype"))
    if uncovered:
        explicit = transcript.get("explicit")
        fallback_waiting = bool(asking)
        row.update(status="needs input" if fallback_waiting else _EXPLICIT.get(explicit[0], "idle") if explicit else "unavailable",
                   statusSource="transcript" if (fallback_waiting or explicit) else "unavailable",
                   telemetryUnavailable=not (fallback_waiting or explicit), metricsUnavailable=False)
    else:
        row.update(status=_STATUS.get(status, "unavailable"),
                   statusSource="hook" if status != "unknown" else "unavailable",
                   telemetryUnavailable=status == "unknown", metricsUnavailable=False)
    if (status == "waiting" and entry.get("waitKind") == "ask") or (uncovered and asking):
        ask_id = asking[-1] if uncovered else entry.get("waitToolUseId")
        ask = transcript["asks"].get(ask_id)
        if ask is None and transcript["asks"] and not entry.get("waitToolUseId"):
            ask = list(transcript["asks"].values())[-1]
        if ask:
            row.update(pendingQuestion=ask["q"], pendingOptions=ask["opts"] or None,
                       pendingQuestionAt=claude_events.iso(ask["ts"]),
                       pendingQuestionId=ask_id)
    interrupt_ts = transcript.get("interrupt_ts")
    execution_since = _epoch(execution.get("executionSince"))
    prompt_ts = state.get("prompt")
    run_start = max((ts for ts in (execution_since, prompt_ts) if ts is not None), default=None)
    if status in {"running", "waiting", "compacting"} and interrupt_ts is not None \
            and run_start is not None and interrupt_ts >= run_start:
        stopped_at = claude_events.iso(interrupt_ts)
        execution.update(executionStatus="idle", executionSince=None, executionCompactionStartedAt=None,
                         executionTerminalAt=stopped_at, executionActivity=None, stateDetail="stopped")
        row.update(status="idle", executionStatus="idle", executionSince=None,
                   executionCompactionStartedAt=None, executionTerminalAt=stopped_at,
                   executionActivity=None, activity=None, stateDetail="stopped",
                   compactionStartedAt=None, stateSince=stopped_at,
                   pendingQuestion=None, pendingOptions=None, pendingQuestionAt=None, pendingQuestionId=None)
    row.update(_context_fields(transcript, row["model"], state.get("post_compact")))
    # Internal only (popped before any response): the transcript, or the hook
    # event file when the transcript cannot be found, so live polling still tracks it.
    row["_path"] = str(path) if path else events_path
    # Set only while the chat's process is proven alive; the widget decides when it counts as quiet.
    observed = _epoch(row.get("executionObservedAt"))
    row["silentSince"] = row["executionObservedAt"] if (
        entry.get("alive") is True and row["executionSource"] == "hook"
        and row["executionStatus"] in {"running", "compacting"} and not row["executionTerminalAt"]
        and not row["telemetryUnavailable"] and observed is not None and 0 <= now - observed <= QUIET_MAX_SECONDS) else None
    return row


def _holds_open(entry: dict[str, Any], root_state: dict[str, Any], now: float,
                interrupted: float | None = None) -> bool:
    """Whether an unfinished tool call still proves this running key is working.

    A long command writes no events. It stops counting when the process is gone,
    the chat was interrupted or ended after it began, or after OPEN_CALL_SECONDS.
    `interrupted` is the chat's own transcript saying so: an interrupt may send no hook.
    """
    if entry["executionStatus"] != "running" or entry["alive"] is False:
        return False
    state = entry["state"]
    tool = claude_events._open_tool(state, state["sub_start"] if entry["aid"] else state["prompt"])
    if tool is None or not 0 <= now - tool[1] <= OPEN_CALL_SECONDS:
        return False
    ended = [interrupted, root_state["interrupt"], root_state["end"],
             *(kinds.get("stopped") for kinds in root_state["turns"].values())]
    return not any(ts is not None and ts >= tool[1] for ts in ended)


def _keep_running(rows: list[dict[str, Any]], held: set[str], now: float) -> None:
    """Mark held rows, and the running chat and agents above them, as observed now."""
    by_id = {row["id"]: row for row in rows}
    working: dict[str, dict[str, Any]] = {}
    for key in held:
        row = by_id[key]
        if row["executionStatus"] != "running":
            continue  # the transcript says it was interrupted or hooks stopped
        while row is not None:
            working[row["id"]] = row
            row = by_id.get(row.get("parentId"))
    at = claude_events.iso(int(now))  # down, so the age is never below zero
    for row in working.values():
        observed = _epoch(row["executionObservedAt"])
        if row["executionStatus"] != "running" or observed is None or now - observed <= _OPEN_CALL_REFRESH_SECONDS:
            continue
        row["executionObservedAt"] = row["statusObservedAt"] = at
        if row["silentSince"]:
            row["silentSince"] = at


def _fallback_row(path: Path, sid: str, mtime: float) -> dict[str, Any] | None:
    transcript = transcript_summary(path)
    if not (transcript["turns"] or row_title(transcript)):
        return None
    explicit = transcript.get("explicit")
    asking = [tuid for tuid in transcript["open_asks"] if tuid in transcript["asks"]]
    row: dict[str, Any] = {
        "id": sid, "title": row_title(transcript), "model": public_model(transcript.get("model")),
        "workspace": transcript.get("workspace"), "recordSource": "transcript",
        "branch": transcript.get("branch") or None, "cacheTtlSeconds": transcript.get("cache_ttl"),
        "updatedAt": claude_events.iso(max(mtime, transcript.get("last_conv_ts") or 0)),
        "tokens": (transcript["tokens"] + transcript["cur_total"]) or None,
        "turns": transcript["turns"] or None,
        "usageUpdatedAt": claude_events.iso(transcript.get("usage_ts")),
        "resumable": transcript.get("entrypoint") == "cli",
        "executionStatus": "unavailable", "executionSource": "unavailable", "executionObservedAt": None,
        "executionSince": None, "executionCompactionStartedAt": None, "executionTerminalAt": None,
        "executionActivity": None, "activity": None, "activityUnavailable": True, "stateDetail": None,
        "compactionStartedAt": None, "stateSince": None, "statusObservedAt": None, "metricsUnavailable": False,
        "pendingQuestion": None, "pendingOptions": None, "pendingQuestionAt": None, "pendingQuestionId": None,
    }
    if asking:
        ask = transcript["asks"][asking[-1]]
        row.update(status="needs input", statusSource="transcript", telemetryUnavailable=False,
                   pendingQuestion=ask["q"], pendingOptions=ask["opts"] or None,
                   pendingQuestionAt=claude_events.iso(ask["ts"]), pendingQuestionId=asking[-1])
    elif explicit:
        row.update(status=_EXPLICIT.get(explicit[0], "idle"), statusSource="transcript", telemetryUnavailable=False,
                   executionTerminalAt=None, stateDetail="completed" if explicit[0] == "completed" else None)
    else:
        row.update(status="unavailable", statusSource="unavailable", telemetryUnavailable=True)
    row.update(_context_fields(transcript, row["model"], None))
    row["_path"] = str(path)
    return row


def build_rows(now: float | None = None,
               alive_fn: Callable[[int | None, int | None], bool | None] | None = None,
               events_directory: str | os.PathLike[str] | None = None,
               projects: Path | None = None) -> list[dict[str, Any]]:
    """All Claude Code rows (roots and subagents), newest first, internal `_path` included."""
    now = time.time() if now is None else now
    states = claude_events.load_states(now, events_directory)
    entries = claude_events.project_all(states, alive_fn or claude_events.default_alive)
    events_path = str(Path(events_directory if events_directory is not None else claude_hook.events_dir())
                      / claude_events.day_names(now)[1])
    roots = {e["sid"]: e for e in entries if not e["aid"]}
    rows: list[dict[str, Any]] = []
    children: dict[str, dict[str, dict[str, Any]]] = {}
    shown: dict[str, set[str]] = {}
    held: set[str] = set()
    for entry in entries:
        sid, aid, state = entry["sid"], entry["aid"], entry["state"]
        age = now - (state["last"] or 0)
        root_entry = roots.get(sid)
        # A chat whose agents are still reporting has not gone quiet.
        chat_state = root_entry["state"] if root_entry else state
        chat_age = now - max(chat_state["last"] or 0, chat_state["sub_activity"] or 0)
        if aid:
            if root_entry is None or chat_age > ROW_WINDOW_SECONDS:
                continue
            if state["sub_start"] is None and state["tools"]:
                # A missed SubagentStart: believe it only if the agent has a transcript in this chat.
                chat_path = find_transcript(sid, "", projects)
                if chat_path is None or not _AGENT_META_ID_RE.fullmatch(aid) \
                        or not (chat_path.with_suffix("") / "subagents" / f"agent-{aid}.jsonl").is_file():
                    continue
                entry = {**entry, **claude_events.project_key({**state, "sub_start": state["first"]},
                                                              alive=entry["alive"])}
                entry["state"] = {**state, "sub_start": state["first"]}
            children.setdefault(sid, {})[aid] = entry
            if entry["executionStatus"] not in {"running", "waiting"} and age > CHILD_WINDOW_SECONDS:
                continue
            shown.setdefault(sid, set()).add(aid)
        else:
            if chat_age > ROW_WINDOW_SECONDS:
                continue
            if entry["stateDetail"] == "finished" and age > ENDED_WINDOW_SECONDS:
                continue
            rows.append(_hook_row(entry, root_entry, now, projects, events_path))
            if _holds_open(entry, state, now):
                held.add(rows[-1]["id"])
    for sid, wanted in shown.items():
        chat = children[sid]
        chat_path = find_transcript(sid, "", projects)
        interrupted = transcript_summary(chat_path).get("interrupt_ts")
        parents, kept, described = _agent_tree(chat, wanted, chat_path)
        # A working agent proves the agents above it are still working, as it does for the chat.
        latest: dict[str, float] = {}
        for aid in kept:
            seen_at, node = chat[aid]["state"]["last"] or 0, parents[aid]
            while node is not None and seen_at > latest.get(node, 0):
                latest[node] = seen_at
                node = parents[node]
        for aid in chat:
            if aid not in kept:
                continue
            entry = chat[aid]
            if entry["executionStatus"] in {"running", "compacting"} \
                    and latest.get(aid, 0) > (entry["state"]["last"] or 0):
                entry = {**entry, "executionObservedAt": claude_events.iso(latest[aid])}
            rows.append(_hook_row(entry, roots[sid], now, projects, events_path, parents[aid], described[aid]))
            if _holds_open(entry, roots[sid]["state"], now, interrupted):
                held.add(rows[-1]["id"])
    _keep_running(rows, held, now)
    covered = set(roots)
    base = projects or projects_root()
    fallback: list[tuple[float, Path, str]] = []
    try:
        with os.scandir(base) as scanned:
            for project in scanned:
                if not project.is_dir(follow_symlinks=False):
                    continue
                with os.scandir(project.path) as files:
                    for item in files:
                        if not item.name.endswith(".jsonl") or not item.is_file(follow_symlinks=False):
                            continue
                        sid = item.name[:-6]
                        if sid in covered:
                            continue
                        mtime = item.stat().st_mtime
                        if now - mtime <= ROW_WINDOW_SECONDS:
                            fallback.append((mtime, Path(item.path), sid))
    except OSError:
        pass
    for mtime, path, sid in sorted(fallback, reverse=True)[:FALLBACK_LIMIT]:
        row = _fallback_row(path, sid, mtime)
        if row:
            rows.append(row)
    rows.sort(key=lambda r: r.get("updatedAt") or "", reverse=True)
    return rows


# ------------------------------------------------------- 31-day aggregates

# Per-file usage, reduced incrementally (append-aware, checkpointed by the
# shared reader) into packed arrays so checkpoints stay small: one entry per
# response id with its local day, model and five token counts. No text kept.
TRACKING_DAYS = 31
# v3 records whether prompt counters were complete; older checkpoints are rebuilt.
_USAGE_KIND = "claude-code-usage-v3"
_RECENT_IDS = 16


def _new_usage_state() -> dict[str, Any]:
    return {"ids": array("Q"), "days": array("I"), "models": array("H"), "values": array("Q"),
            "epochs": array("q"), "sized": array("B"),
            "model_names": [], "recent": {}}


def _usage_values(usage: dict[str, Any]) -> tuple[int, int, int, int, int]:
    def number(source: Any, name: str) -> int:
        value = source.get(name) if isinstance(source, dict) else None
        return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0

    creation = usage.get("cache_creation")
    if isinstance(creation, dict) and creation:
        write_5m, write_1h = number(creation, "ephemeral_5m_input_tokens"), number(creation, "ephemeral_1h_input_tokens")
    else:
        write_5m, write_1h = number(usage, "cache_creation_input_tokens"), 0
    return (number(usage, "input_tokens"), number(usage, "output_tokens"),
            number(usage, "cache_read_input_tokens"), write_5m, write_1h)


def _reduce_usage(state: dict[str, Any], item: Any) -> None:
    from . import providers
    if not isinstance(item, dict):
        return
    message = item.get("message") if isinstance(item.get("message"), dict) else {}
    usage = message.get("usage") if isinstance(message.get("usage"), dict) else None
    if not usage:
        return
    values = _usage_values(usage)
    size_known = providers._claude_request_size_known(usage)
    if not any(values):
        return
    day = providers._local_date_from_timestamp(item.get("timestamp"))
    if not day:
        return
    identity = message.get("id") or item.get("requestId") or f"{item.get('timestamp')}|{values}"
    key = int.from_bytes(hashlib.blake2b(str(identity).encode("utf-8", "replace"), digest_size=8).digest(), "little")
    model = public_model(message.get("model")) or "unknown"
    names = state["model_names"]
    if model not in names:
        names.append(model)
    model_index = names.index(model)
    recent = state["recent"]
    index = recent.get(key)
    if index is not None:
        # One response is written once per content block; keep the most complete counts.
        base = index * 5
        for offset, value in enumerate(values):
            state["values"][base + offset] = max(state["values"][base + offset], value)
        state["sized"][index] |= size_known
        return
    state["ids"].append(key)
    state["days"].append(date.fromisoformat(day).toordinal())
    state["models"].append(model_index)
    stamp = providers._timestamp_epoch(item.get("timestamp")) if item.get("timestamp") else None
    state["epochs"].append(int(stamp) if stamp else 0)
    state["values"].extend(values)
    state["sized"].append(size_known)
    recent[key] = len(state["ids"]) - 1
    while len(recent) > _RECENT_IDS:
        recent.pop(next(iter(recent)))


def _usage_files(base: Path, cutoff: float) -> list[tuple[float, str, Path]]:
    from . import providers
    found: list[tuple[float, str, Path]] = []
    try:
        candidates = list(base.rglob("*.jsonl"))
    except OSError:
        return found
    for path in candidates:
        try:
            info = path.lstat()
        except OSError:
            continue
        if not stat_module.S_ISREG(info.st_mode) or info.st_mtime < cutoff:
            continue  # a file last written before the window holds no in-window usage
        found.append((providers._created_at(info), str(path), path))
    found.sort()
    return found


def _insight_add(bucket: dict[str, dict[str, int]], model: str, record: dict[str, int]) -> None:
    target = bucket.setdefault(model, {})
    for name, value in record.items():
        target[name] = target.get(name, 0) + value


def _local_hour_key(epoch: int, tz: Any, cache: dict[int, str]) -> str:
    """Local clock-hour start as ISO text, the same key shape the Insights reader uses."""
    minute = epoch // 60
    key = cache.get(minute)
    if key is None:
        from .providers import _local_hour_at
        key = _local_hour_at(epoch).replace(minute=0, second=0, microsecond=0).isoformat()
        cache[minute] = key
    return key


def usage_aggregates(now: float | None = None, root: Path | None = None,
                     days: int = TRACKING_DAYS) -> dict[str, Any]:
    """Provider-level 31-day totals, cache-hit rate, activity and model usage.

    Same shapes and window as the Claude Desktop/Codex providers. Responses
    copied into resumed or forked transcripts are credited once, to the
    earliest-created file, as the Desktop scan did.
    """
    from . import providers
    now = time.time() if now is None else now
    base = root or projects_root()
    today = datetime.fromtimestamp(now, providers._local_timezone()).date()
    window = {date.fromisoformat(d).toordinal() for d in providers._last_calendar_dates(days, today)}
    totals = {"input_tokens": 0, "output_tokens": 0, "cached_tokens": 0, "cache_5m_tokens": 0,
              "cache_1h_tokens": 0, "total_tokens": 0}
    models: dict[str, dict[str, int]] = {}
    model_usage: dict[str, dict[str, int]] = {}
    daily: dict[int, int] = {}
    seen: set[int] = set()
    tz = providers._local_timezone()
    hour_keys: dict[int, str] = {}
    insight_daily: dict[str, dict[str, dict[str, int]]] = {}
    insight_hourly: dict[str, dict[str, dict[str, int]]] = {}
    active_hours: set[str] = set()
    session_activity: dict[str, dict[str, Any]] = {}
    chat_roots: dict[str, str] = {}
    chat_titles: dict[str, str] = {}
    for _created, _name, path in _usage_files(base, now - (days + 1) * 86400):
        reduced = providers._incremental_jsonl_reduce_group(path, _claude_totals_reducer_specs())
        # A subagent transcript sits under <session>/subagents/; its chat is that session.
        parts = path.parts
        if "subagents" in parts[1:]:
            chat_roots[path.stem] = parts[parts.index("subagents", 1) - 1]
        elif not path.stem.startswith("agent-"):
            chat_roots[path.stem] = path.stem
            title = row_title(reduced.get(_TITLE_KIND) or {})
            if title:
                chat_titles[path.stem] = title
        state = _run_claude_transcript_reducer(_USAGE_KIND, path)
        if not isinstance(state, dict):
            continue
        subagent = "subagents" in path.parts
        ids, day_list, model_list, values = state["ids"], state["days"], state["models"], state["values"]
        for index, key in enumerate(ids):
            if key in seen:
                continue
            seen.add(key)
            day = day_list[index]
            if day not in window:
                continue
            fields = values[index * 5:index * 5 + 5]
            amount = sum(fields)
            model = state["model_names"][model_list[index]]
            bucket = models.setdefault(model, dict.fromkeys(totals, 0))
            for name, value in zip(("input_tokens", "output_tokens", "cached_tokens", "cache_5m_tokens",
                                    "cache_1h_tokens"), fields):
                totals[name] += value
                bucket[name] += value
            totals["total_tokens"] += amount
            bucket["total_tokens"] += amount
            daily[day] = daily.get(day, 0) + amount
            usage = model_usage.setdefault(model, {"tokens": 0, "observedRequests": 0,
                                                   "subagentTokens": 0, "subagentRequests": 0})
            usage["tokens"] += amount
            usage["observedRequests"] += 1
            if subagent:
                usage["subagentTokens"] += amount
                usage["subagentRequests"] += 1
            record = {"input_tokens": fields[0], "output_tokens": fields[1], "cached_tokens": fields[2],
                      "cache_5m_tokens": fields[3], "cache_1h_tokens": fields[4], "total_tokens": amount}
            sized = state.get("sized")
            pricing_fields = providers._claude_request_pricing_fields(
                model, record, size_known=bool(sized is not None and index < len(sized) and sized[index]))
            for name, value in pricing_fields.items():
                bucket[name] = bucket.get(name, 0) + value
            record.update(pricing_fields)
            _insight_add(insight_daily.setdefault(date.fromordinal(day).isoformat(), {}), model, record)
            epochs = state.get("epochs")
            epoch = epochs[index] if epochs is not None and index < len(epochs) else 0
            if epoch:
                hour = _local_hour_key(epoch, tz, hour_keys)
                _insight_add(insight_hourly.setdefault(hour, {}), model, record)
                active_hours.add(hour)
            session = session_activity.setdefault(
                path.stem, {"id": path.stem, "subagent": subagent, "lastActivityAt": None})
            if epoch and (session["lastActivityAt"] is None or epoch > session["lastActivityAt"]):
                session["lastActivityAt"] = epoch
    denominator = totals["input_tokens"] + totals["cached_tokens"] + totals["cache_5m_tokens"] + totals["cache_1h_tokens"]
    cache = {
        "percent": min(100, round(totals["cached_tokens"] * 100 / denominator)) if denominator else 0,
        "read": totals["cached_tokens"], "uncachedInput": totals["input_tokens"],
        "cacheCreation": totals["cache_5m_tokens"] + totals["cache_1h_tokens"],
        "output": totals["output_tokens"],
        **providers._costs(totals, models, providers.CLAUDE_PRICING, claude=True),
    } if denominator else None
    tracked = totals["total_tokens"]
    return {
        "cache": cache,
        "activity": [{"date": date.fromordinal(day).isoformat(), "value": value} for day, value in sorted(daily.items())],
        "activityNote": "Usage is grouped from recorded Claude Code transcript events in this 31-day window.",
        "modelUsage": [{"model": model, **usage}
                       for model, usage in sorted(model_usage.items(), key=lambda item: -item[1]["tokens"])],
        "modelUsageNote": ("Recorded transcript responses over the last 31 days, each response counted once; "
                           "subagent totals come from subagent transcripts."),
        "_insightsData": {"trackingWindowDays": days, "dailyModels": insight_daily,
                          "hourlyModels": insight_hourly, "activeHours": sorted(active_hours),
                          "sessions": list(session_activity.values())},
        "_chatNames": providers.ChatNames(roots=chat_roots, titles=chat_titles, agents={}),
        "tracked31Days": tracked,
        "tracked31DaysLabel": providers._human_tokens(tracked),
        "trackingWindowDays": days,
        "lifetimeTokens": tracked,
    }


# --------------------------------------------------------------- integration

_MEMO: dict[str, Any] = {"at": 0.0, "rows": None}
_MEMO_LOCK = threading.Lock()


def reset_memo() -> None:
    with _MEMO_LOCK:
        _MEMO.update(at=0.0, rows=None)
    with _IDENTITY_LOCK:
        _IDENTITY.clear()


def _cached_rows() -> list[dict[str, Any]]:
    with _MEMO_LOCK:
        if _MEMO["rows"] is not None and time.monotonic() - _MEMO["at"] <= _ROWS_TTL:
            return _MEMO["rows"]
    rows = build_rows()
    with _MEMO_LOCK:
        _MEMO.update(at=time.monotonic(), rows=rows)
    return rows


def public_rows(rows: list[dict[str, Any]], keep_path: bool = False) -> list[dict[str, Any]]:
    out = []
    for row in rows:
        item = public_row(row)
        if keep_path and row.get("_path"):
            item["path"] = row["_path"]
        out.append(item)
    return out


def live_discovery_rows() -> list[dict[str, Any]]:
    """Reuse the hook-backed roster and its private paths for live discovery."""
    return public_rows(_cached_rows(), keep_path=True)


def live_row(row: dict[str, Any], indexed: dict[str, Any]) -> dict[str, Any]:
    """Replace a live row's inferred fields with the hook-sourced projection.

    Called for Claude rows by ``providers.live_state``. The legacy transcript
    status (which infers running from any trailing record) is discarded.
    """
    identity = indexed.get("id") or row.get("id")
    match = next((r for r in _cached_rows() if r.get("id") == identity), None)
    keep = {"key", "activityAt"}
    base = {k: v for k, v in row.items() if k in keep}
    if match is None:
        base.update(id=identity, status="unavailable", statusSource="unavailable", telemetryUnavailable=True,
                    metricsUnavailable=False, executionStatus="unavailable", executionSource="unavailable",
                    executionObservedAt=None, executionSince=None, executionCompactionStartedAt=None,
                    executionTerminalAt=None, executionActivity=None, activity=None, activityUnavailable=True,
                    silentSince=None, branch=None, cacheTtlSeconds=None)
        return base
    base.update(public_row(match))
    return base


class ClaudeCodeProvider:
    """Full-snapshot provider for Claude: sessions and account-bound quota."""

    def __init__(self, desktop_factory: Callable[[], Any] | None = None,
                 limits_factory: Callable[[], Any] | None = None) -> None:
        self._desktop_factory = desktop_factory
        self._limits_factory = limits_factory

    def _base(self) -> dict[str, Any] | None:
        from . import providers
        # The limits-only path reads the freshest local quota cache without
        # rescanning Desktop transcripts whose chat rows are discarded here.
        # An explicitly injected factory remains useful to isolated tests.
        factory = self._limits_factory or self._desktop_factory or providers.ClaudeLimitsProvider
        try:
            base = factory().snapshot()
        except Exception:
            return None
        return base if isinstance(base, dict) else None

    def snapshot(self) -> dict[str, Any]:
        base = deepcopy(self._base()) or {
            "connected": True, "name": "Claude", "accent": "#e8813f",
            "fiveHour": {"percent": None, "reset": None, "resetAt": None, "lastKnownResetAt": None},
            "weekly": {"percent": None, "reset": None, "resetAt": None, "lastKnownResetAt": None},
            "cache": None, "activity": [], "limitsUpdatedAt": None,
        }
        base["connected"] = True
        base["name"] = "Claude"
        base.pop("limitsOnly", None)
        # Sessions never come from the Desktop scan: its rows carry objectives,
        # previews and infer running from trailing records.
        base["chats"] = public_rows(build_rows(), keep_path=True)
        try:
            # Provider-level parity fields from the incremental transcript reader.
            base.update(usage_aggregates())
        except Exception:
            pass  # aggregates are advisory; quota and sessions still render
        base["source"] = "Claude Code hooks + transcripts and quota sources"
        return base
