"""SQLite store for the work ledger (stdlib sqlite3, WAL).

One writer (the widget process) runs each ingest pass in BEGIN IMMEDIATE. Facts,
dedup keys, thread counters, gaps and the source cursor commit together, so a crash
applies all of them or none. Readers take WAL snapshots and never block the writer.

Rollups (hourly, UTC epoch hour) are derived from facts and can be rebuilt at any time.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping

from . import ledger_model as model_mod

DB_NAME = "ledger.sqlite3"

# Value columns carried by hourly rollups. Missing-count columns mark nullable breakdowns.
VALUE_COLUMNS = ("input_total", "output_total", "total", "cached_read", "cache_write_5m", "cache_write_1h",
                 "cache_write_unknown", "reasoning_output", "miss_cached", "miss_w5", "miss_w1", "miss_wu",
                 "miss_reasoning")
# nullable field -> (value column, missing-count column)
NULLABLE_COLUMNS = {
    "cached_read": ("cached_read", "miss_cached"),
    "cache_write_5m": ("cache_write_5m", "miss_w5"),
    "cache_write_1h": ("cache_write_1h", "miss_w1"),
    "cache_write_unknown": ("cache_write_unknown", "miss_wu"),
    "reasoning_output": ("reasoning_output", "miss_reasoning"),
}
FACT_COLUMNS = ("input_total", "output_total", "total", "cached_read", "cache_write_5m", "cache_write_1h",
                "cache_write_unknown", "reasoning_output")

MIGRATIONS_META_TABLE = "CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL)"
_SCHEMA_V1 = (
    MIGRATIONS_META_TABLE,
    """CREATE TABLE IF NOT EXISTS sources(
        provider TEXT NOT NULL, path_key TEXT NOT NULL, generation INTEGER NOT NULL,
        byte_offset INTEGER NOT NULL, head_key TEXT, state TEXT NOT NULL,
        PRIMARY KEY(provider, path_key))""",
    """CREATE TABLE IF NOT EXISTS threads(
        provider TEXT NOT NULL, thread_id TEXT NOT NULL, counters TEXT NOT NULL,
        PRIMARY KEY(provider, thread_id))""",
    """CREATE TABLE IF NOT EXISTS facts(
        provider TEXT NOT NULL, fact_key TEXT NOT NULL, thread_id TEXT NOT NULL, model TEXT NOT NULL,
        price_tier TEXT NOT NULL, hour INTEGER NOT NULL, kind TEXT NOT NULL, rule TEXT NOT NULL,
        slug TEXT, classification_version INTEGER NOT NULL, segment_turn TEXT,
        input_total INTEGER NOT NULL, output_total INTEGER NOT NULL, total INTEGER NOT NULL,
        cached_read INTEGER, cache_write_5m INTEGER, cache_write_1h INTEGER, cache_write_unknown INTEGER,
        reasoning_output INTEGER, revisions INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(provider, fact_key))""",
    "CREATE INDEX IF NOT EXISTS facts_hour ON facts(hour)",
    """CREATE TABLE IF NOT EXISTS hourly(
        hour INTEGER NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL, price_tier TEXT NOT NULL,
        kind TEXT NOT NULL, rule TEXT NOT NULL, requests INTEGER NOT NULL DEFAULT 0,
        input_total INTEGER NOT NULL DEFAULT 0, output_total INTEGER NOT NULL DEFAULT 0,
        total INTEGER NOT NULL DEFAULT 0, cached_read INTEGER NOT NULL DEFAULT 0,
        cache_write_5m INTEGER NOT NULL DEFAULT 0, cache_write_1h INTEGER NOT NULL DEFAULT 0,
        cache_write_unknown INTEGER NOT NULL DEFAULT 0, reasoning_output INTEGER NOT NULL DEFAULT 0,
        miss_cached INTEGER NOT NULL DEFAULT 0, miss_w5 INTEGER NOT NULL DEFAULT 0,
        miss_w1 INTEGER NOT NULL DEFAULT 0, miss_wu INTEGER NOT NULL DEFAULT 0,
        miss_reasoning INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(hour, provider, model, price_tier, kind, rule))""",
    "CREATE TABLE IF NOT EXISTS overrides(provider TEXT NOT NULL, thread_id TEXT NOT NULL, kind TEXT NOT NULL, "
    "PRIMARY KEY(provider, thread_id))",
    "CREATE TABLE IF NOT EXISTS gaps(id INTEGER PRIMARY KEY AUTOINCREMENT, provider TEXT NOT NULL, "
    "kind TEXT NOT NULL, at_epoch INTEGER NOT NULL, bytes_before INTEGER NOT NULL)",
    "CREATE TABLE IF NOT EXISTS counters(provider TEXT NOT NULL, name TEXT NOT NULL, value INTEGER NOT NULL, "
    "PRIMARY KEY(provider, name))",
)

# Schema migrations, keyed by the version they produce. Add a new key to migrate forward.
_SCHEMA_V2 = (
    """CREATE TABLE IF NOT EXISTS provisional_facts(
        provider TEXT NOT NULL, source_key TEXT NOT NULL, generation INTEGER NOT NULL,
        epoch INTEGER NOT NULL, fact_key TEXT NOT NULL, observation TEXT NOT NULL,
        PRIMARY KEY(provider, source_key, generation, epoch, fact_key))""",
    "CREATE INDEX IF NOT EXISTS provisional_facts_key ON provisional_facts(provider, fact_key)",
    # Which confirmed facts each source file contributed, with the largest total it reported in its
    # current generation and in the previous one. A rewrite audit reads this to find lowered or removed usage.
    """CREATE TABLE IF NOT EXISTS source_facts(
        provider TEXT NOT NULL, source_key TEXT NOT NULL, fact_key TEXT NOT NULL, generation INTEGER NOT NULL,
        total INTEGER, prev_total INTEGER,
        PRIMARY KEY(provider, source_key, fact_key))""",
)
# Schema 5: job segments (one per kind tag) and their outcome lines. Provisional rows follow the facts lifecycle:
# written with their pass's generation, promoted with it, deleted by a rollback. Confirmed rows are never deleted.
_SCHEMA_V5 = (
    "ALTER TABLE facts ADD COLUMN segment_id TEXT",
    """CREATE TABLE IF NOT EXISTS segments(
        provider TEXT NOT NULL, segment_id TEXT NOT NULL, thread_id TEXT NOT NULL, tag_kind TEXT NOT NULL,
        tag_epoch INTEGER NOT NULL, source_key TEXT NOT NULL, generation INTEGER NOT NULL,
        provisional INTEGER NOT NULL CHECK(provisional IN (0, 1)),
        PRIMARY KEY(provider, segment_id))""",
    "CREATE INDEX IF NOT EXISTS segments_source ON segments(provider, source_key)",
    """CREATE TABLE IF NOT EXISTS outcomes(
        provider TEXT NOT NULL, message_key TEXT NOT NULL, segment_id TEXT NOT NULL,
        type TEXT NOT NULL CHECK(type IN ('status', 'verdict', 'near_miss')),
        value TEXT CHECK(value IS NULL OR value IN ('done', 'partial', 'blocked', 'no_material_issues', 'changes_needed')),
        high INTEGER, medium INTEGER, low INTEGER, at_epoch INTEGER NOT NULL,
        source_key TEXT NOT NULL, generation INTEGER NOT NULL,
        provisional INTEGER NOT NULL CHECK(provisional IN (0, 1)),
        PRIMARY KEY(provider, message_key))""",
    "CREATE INDEX IF NOT EXISTS outcomes_segment ON outcomes(provider, segment_id)",
    "CREATE INDEX IF NOT EXISTS outcomes_source ON outcomes(provider, source_key)",
)


def _clear_codex_ledger(conn: sqlite3.Connection) -> None:
    """Schema 3: Codex copied-history attribution was wrong, so stored Codex data is cleared and re-ingested.

    User kind overrides are decisions, not derived data, so they survive the clear.
    """
    overrides = conn.execute("SELECT provider, thread_id, kind FROM overrides WHERE provider='Codex'").fetchall()
    purge_provider(conn, "Codex")
    conn.execute("DELETE FROM meta WHERE key LIKE '%:Codex'")
    conn.executemany("INSERT INTO overrides(provider, thread_id, kind) VALUES(?, ?, ?)", overrides)
    meta_set(conn, "revision", int(meta_value(conn, "revision") or 0) + 1)


def _migrate_claude_prompt_tiers(conn: sqlite3.Connection) -> None:
    """Schema 4: retain Claude prompt evidence and derive Haiku 5.5 pricing tiers."""
    conn.execute("ALTER TABLE facts ADD COLUMN prompt_peak INTEGER")
    # Legacy facts lost raw-counter provenance; their stored input_total is the documented estimate.
    conn.execute("UPDATE facts SET prompt_peak=input_total WHERE provider=?", (model_mod.CLAUDE,))
    rows = conn.execute("SELECT fact_key, model, prompt_peak FROM facts WHERE provider=?",
                         (model_mod.CLAUDE,)).fetchall()
    for fact_key, model, prompt_peak in rows:
        tier = model_mod.claude_price_tier(model, prompt_peak)
        conn.execute("UPDATE facts SET price_tier=? WHERE provider=? AND fact_key=?",
                     (tier, model_mod.CLAUDE, fact_key))
    # Staged observations written by schema 3 have no prompt_evidence key at all; give them the same
    # stored-input-total estimate. An explicit null (written by this schema) means invalid counters and stays.
    staged = conn.execute("SELECT rowid, observation FROM provisional_facts WHERE provider=?",
                          (model_mod.CLAUDE,)).fetchall()
    for rowid, text in staged:
        observation = json.loads(text)
        if "prompt_evidence" in observation:
            continue
        fields = observation.get("fields") or {}
        observation["prompt_evidence"] = fields.get("input_total")
        observation["price_tier"] = model_mod.claude_price_tier(observation.get("model"), observation["prompt_evidence"])
        conn.execute("UPDATE provisional_facts SET observation=? WHERE rowid=?", (json.dumps(observation), rowid))
    rebuild_rollups(conn, load_overrides(conn))
    meta_set(conn, "revision", int(meta_value(conn, "revision") or 0) + 1)


# Long-context rules that 0.5.0 added. Facts stored before then sit in the standard tier whatever their size.
_LONG_TIERS_0_5 = ("gpt-6.3-astra", "gpt-5.5-pro", "gpt-5.4-pro", "gpt-6.2-cyber", "gpt-6-cyber")
_LONG_TIERS_KEY = "codexLongTiers0.5"


def _retier_codex_long_prompts(conn: sqlite3.Connection) -> None:
    """Once per ledger: move those models' stored long prompts to the long-context tier.

    A meta key guards it instead of a schema version, so 0.4.0 can still open the ledger after a rollback.
    The request's own size wasn't stored; input_total, the counter step it came from, is the estimate.
    """
    if meta_value(conn, _LONG_TIERS_KEY) is not None:
        return
    def tier_for(model: Any, input_total: Any) -> str:
        known = isinstance(model, str) and any(
            model_mod.providers._price_for(model, {name: ()}) is not None for name in _LONG_TIERS_0_5)
        return model_mod.codex_price_tier(model, input_total) if known else model_mod.STANDARD_TIER
    changed = False
    for (model,) in conn.execute("SELECT DISTINCT model FROM facts WHERE provider=?", (model_mod.CODEX,)).fetchall():
        rule = model_mod.codex_long_rule(model)
        if rule and tier_for(model, rule[0] + 1) == model_mod.LONG_CONTEXT_TIER:
            changed |= conn.execute(
                "UPDATE facts SET price_tier=? WHERE provider=? AND model=? AND price_tier=? AND input_total>?",
                (model_mod.LONG_CONTEXT_TIER, model_mod.CODEX, model, model_mod.STANDARD_TIER, rule[0])).rowcount > 0
    for rowid, text in conn.execute("SELECT rowid, observation FROM provisional_facts WHERE provider=?",
                                    (model_mod.CODEX,)).fetchall():
        observation = json.loads(text)
        if (observation.get("price_tier") == model_mod.STANDARD_TIER
                and tier_for(observation.get("model"), (observation.get("fields") or {}).get("input_total"))
                == model_mod.LONG_CONTEXT_TIER):
            observation["price_tier"] = model_mod.LONG_CONTEXT_TIER
            conn.execute("UPDATE provisional_facts SET observation=? WHERE rowid=?", (json.dumps(observation), rowid))
            changed = True
    if changed:
        rebuild_rollups(conn, load_overrides(conn))
        meta_set(conn, "revision", int(meta_value(conn, "revision") or 0) + 1)
    meta_set(conn, _LONG_TIERS_KEY, "done")


def has_break_reload(conn: sqlite3.Connection) -> bool:
    return any(row[1] == "break_reload" for row in conn.execute("PRAGMA table_info(facts)"))


def _add_break_reload(conn: sqlite3.Connection) -> None:
    """Old tokens a request sent again after a break: null = not tracked. No times or gap lengths are stored.

    Added without a schema version, so 0.6.0 can still open the ledger after a rollback.
    """
    if not has_break_reload(conn):
        conn.execute("ALTER TABLE facts ADD COLUMN break_reload INTEGER")


# A migration step is SQL text or a callable taking the connection (for steps that need Python).
MIGRATIONS: dict[int, tuple[Any, ...]] = {
    1: _SCHEMA_V1, 2: _SCHEMA_V2, 3: (_clear_codex_ledger,), 4: (_migrate_claude_prompt_tiers,),
    5: _SCHEMA_V5,
}


class LedgerSchemaError(RuntimeError):
    """The database was written by a newer schema than this build understands."""


def connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=10, isolation_level=None)
    try:
        conn.execute("PRAGMA journal_mode=WAL").fetchone()
    except BaseException:
        conn.close()  # a corrupt file fails here; close so the caller can move it aside
        raise
    return conn


def connect_readonly(path: Path) -> sqlite3.Connection:
    """A reader that never creates, migrates or recovers the database: mode=ro, no journal-mode pragma."""
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=10, isolation_level=None)


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


@contextmanager
def snapshot(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """A read-only WAL snapshot: every query inside sees the same committed state."""
    conn.execute("BEGIN")
    try:
        yield conn
    finally:
        conn.execute("COMMIT")


def quick_check(conn: sqlite3.Connection) -> None:
    row = conn.execute("PRAGMA quick_check").fetchone()
    if not row or row[0] != "ok":
        raise sqlite3.DatabaseError("ledger quick_check failed")


def migrate(conn: sqlite3.Connection) -> int:
    target = max(MIGRATIONS)
    with transaction(conn):
        conn.execute(MIGRATIONS_META_TABLE)
        current = int(meta_value(conn, "schemaVersion") or 0)
        if current > target:
            raise LedgerSchemaError(f"ledger schema {current} is newer than supported {target}")
        for version in sorted(v for v in MIGRATIONS if current < v <= target):
            for statement in MIGRATIONS[version]:
                if callable(statement):
                    statement(conn)
                else:
                    conn.execute(statement)
            meta_set(conn, "schemaVersion", version)
        _retier_codex_long_prompts(conn)
        _add_break_reload(conn)
    return target


def meta_value(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row[0] if row else None


def meta_set(conn: sqlite3.Connection, key: str, value: Any) -> None:
    conn.execute("INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                 (key, str(value)))


def bump_counter(conn: sqlite3.Connection, provider: str, name: str, amount: int = 1) -> None:
    conn.execute("INSERT INTO counters(provider, name, value) VALUES(?, ?, ?) "
                 "ON CONFLICT(provider, name) DO UPDATE SET value = value + excluded.value",
                 (provider, name, amount))


def add_gap(conn: sqlite3.Connection, provider: str, kind: str, at_epoch: int, bytes_before: int) -> None:
    conn.execute("INSERT INTO gaps(provider, kind, at_epoch, bytes_before) VALUES(?, ?, ?, ?)",
                 (provider, kind, int(at_epoch), int(bytes_before)))


def load_source(conn: sqlite3.Connection, provider: str, path_key: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT generation, byte_offset, head_key, state FROM sources WHERE provider=? AND path_key=?",
                       (provider, path_key)).fetchone()
    if row is None:
        return None
    return {"generation": row[0], "byte_offset": row[1], "head_key": row[2], "state": json.loads(row[3])}


_UNVERIFIED_STATE = ("verify", "provisional", "verification_debt", "ordered_tail_pending")


def is_unverified(state: Mapping[str, Any]) -> bool:
    """True while a source holds provisional facts or an open verification."""
    return any(state.get(name) for name in _UNVERIFIED_STATE)


def load_sources(conn: sqlite3.Connection, providers: list[str], identities: set[tuple[str, str]],
                 unverified: set[tuple[str, str]] | None = None) -> dict[tuple[str, str], dict[str, Any] | None]:
    """The wanted sources of these providers. The same scan adds every unverified one, wanted or not, to `unverified`."""
    if not providers:
        return {}
    placeholders = ",".join("?" for _ in providers)
    rows = conn.execute(f"SELECT provider, path_key, generation, byte_offset, head_key, state FROM sources "
                        f"WHERE provider IN ({placeholders})", providers)
    loaded: dict[tuple[str, str], dict[str, Any] | None] = {}
    for provider, path_key, generation, byte_offset, head_key, text in rows:
        identity = (provider, path_key)
        wanted = identity in identities
        if not wanted and (unverified is None or not any(f'"{name}"' in text for name in _UNVERIFIED_STATE)):
            continue
        state = json.loads(text)
        if unverified is not None and is_unverified(state):
            unverified.add(identity)
        if wanted:
            loaded[identity] = {"generation": generation, "byte_offset": byte_offset, "head_key": head_key, "state": state}
    return loaded


def save_source(conn: sqlite3.Connection, provider: str, path_key: str, *, generation: int, byte_offset: int,
                head_key: str | None, state: Mapping[str, Any]) -> None:
    conn.execute("INSERT INTO sources(provider, path_key, generation, byte_offset, head_key, state) "
                 "VALUES(?, ?, ?, ?, ?, ?) ON CONFLICT(provider, path_key) DO UPDATE SET "
                 "generation=excluded.generation, byte_offset=excluded.byte_offset, "
                 "head_key=excluded.head_key, state=excluded.state",
                 (provider, path_key, generation, byte_offset, head_key, json.dumps(dict(state), sort_keys=True)))


def load_thread(conn: sqlite3.Connection, provider: str, thread_id: str) -> dict[str, int] | None:
    row = conn.execute("SELECT counters FROM threads WHERE provider=? AND thread_id=?",
                       (provider, thread_id)).fetchone()
    return json.loads(row[0]) if row else None


def save_thread(conn: sqlite3.Connection, provider: str, thread_id: str, counters: Mapping[str, int]) -> None:
    conn.execute("INSERT INTO threads(provider, thread_id, counters) VALUES(?, ?, ?) "
                 "ON CONFLICT(provider, thread_id) DO UPDATE SET counters=excluded.counters",
                 (provider, thread_id, json.dumps(dict(counters), sort_keys=True)))


def load_overrides(conn: sqlite3.Connection) -> dict[tuple[str, str], str]:
    return {(row[0], row[1]): row[2] for row in conn.execute("SELECT provider, thread_id, kind FROM overrides")}


def effective_class(overrides: Mapping[tuple[str, str], str], provider: str, thread_id: str,
                    kind: str, rule: str) -> tuple[str, str]:
    override = overrides.get((provider, thread_id))
    return (override, "override") if override else (kind, rule)


def vector(fields: Mapping[str, Any]) -> dict[str, int]:
    """Rollup contribution of one normalized record: totals plus value and missing counts."""
    out: dict[str, int] = {"input_total": int(fields["input_total"]), "output_total": int(fields["output_total"]),
                           "total": int(fields["total"])}
    for name, (value_column, miss_column) in NULLABLE_COLUMNS.items():
        value = fields.get(name)
        out[value_column] = int(value or 0)
        out[miss_column] = 1 if value is None else 0
    return out


def _merge_nullable(old: int | None, new: int | None) -> int | None:
    if old is None:
        return new
    if new is None:
        return old
    return max(old, new)


def merge_fields(old: Mapping[str, Any], new: Mapping[str, Any]) -> dict[str, Any]:
    """Revision merge for a copied or re-reported response.

    Claude writes the same response several times while it streams, and copies
    it into resumed transcripts, so the most complete counts win.
    """
    merged: dict[str, Any] = {name: _merge_nullable(old[name], new[name]) for name in NULLABLE_COLUMNS}
    # An unsplit write count overlaps the tiered counts, rather than adding to
    # them. Keep only the amount that remains unaccounted for by known tiers.
    if merged["cache_write_unknown"] is not None:
        tier_names = ("cache_write_5m", "cache_write_1h")
        known = sum(int(merged[name] or 0) for name in tier_names)
        reported = max(sum(int(record[name] or 0) for name in (*tier_names, "cache_write_unknown"))
                       for record in (old, new))
        merged["cache_write_unknown"] = max(0, reported - known)
    subsets = sum(int(merged[name] or 0) for name in ("cached_read", "cache_write_5m", "cache_write_1h",
                                                       "cache_write_unknown"))
    input_total = max(int(old["input_total"]), int(new["input_total"]), subsets)
    output_total = max(int(old["output_total"]), int(new["output_total"]))
    merged.update(input_total=input_total, output_total=output_total, total=input_total + output_total)
    return merged


def _add_rollup(conn: sqlite3.Connection, bucket: tuple[int, str, str, str, str, str],
                contribution: Mapping[str, int], requests: int) -> None:
    hour, provider, model, tier, kind, rule = bucket
    columns = ("requests",) + VALUE_COLUMNS
    values = (hour, provider, model, tier, kind, rule, requests) + tuple(contribution[c] for c in VALUE_COLUMNS)
    assignments = ", ".join(f"{column} = {column} + excluded.{column}" for column in columns)
    conn.execute(
        f"INSERT INTO hourly(hour, provider, model, price_tier, kind, rule, {', '.join(columns)}) "
        f"VALUES ({', '.join('?' * len(values))}) "
        f"ON CONFLICT(hour, provider, model, price_tier, kind, rule) DO UPDATE SET {assignments}",
        values)


def upsert_fact(conn: sqlite3.Connection, fact: Mapping[str, Any], *, merge: bool,
                overrides: Mapping[tuple[str, str], str]) -> bool:
    """Insert one fact, or revision-merge it when merge=True. Returns True when data changed.

    Rollups are adjusted by the difference, so they always equal the sum of facts.
    """
    provider, key = fact["provider"], fact["fact_key"]
    row = conn.execute(
        "SELECT thread_id, model, price_tier, hour, kind, rule, prompt_peak, break_reload, " + ", ".join(FACT_COLUMNS)
        + " FROM facts WHERE provider=? AND fact_key=?", (provider, key)).fetchone()
    if row is None:
        kind, rule = effective_class(overrides, provider, fact["thread_id"], fact["kind"], fact["rule"])
        prompt_peak = fact.get("prompt_evidence") if provider == model_mod.CLAUDE else None
        tier = (model_mod.claude_price_tier(fact["model"], prompt_peak)
                if provider == model_mod.CLAUDE else fact["price_tier"])
        conn.execute(
            "INSERT INTO facts(provider, fact_key, thread_id, model, price_tier, hour, kind, rule, slug, "
            "classification_version, segment_turn, segment_id, prompt_peak, break_reload, "
            + ", ".join(FACT_COLUMNS) + ") VALUES (" + ", ".join("?" * (14 + len(FACT_COLUMNS))) + ")",
            (provider, key, fact["thread_id"], fact["model"], tier, fact["hour"],
             fact["kind"], fact["rule"], fact.get("slug"), fact["classification_version"],
             fact.get("segment_turn"), fact.get("segment_id"), prompt_peak, fact.get("break_reload"),
             *(fact["fields"][name] for name in FACT_COLUMNS)))
        _add_rollup(conn, (fact["hour"], provider, fact["model"], tier, kind, rule),
                    vector(fact["fields"]), 1)
        return True
    if not merge:
        return False
    thread_id, model, old_tier, hour, stored_kind, stored_rule, old_peak, old_reload = row[:8]
    old = dict(zip(FACT_COLUMNS, row[8:]))
    reload = old_reload if old_reload is not None else fact.get("break_reload")
    new = merge_fields(old, fact["fields"])
    prompt_peak = old_peak
    if provider == model_mod.CLAUDE and fact.get("prompt_evidence") is not None:
        prompt_peak = max(old_peak or 0, fact["prompt_evidence"])
    tier = model_mod.claude_price_tier(model, prompt_peak) if provider == model_mod.CLAUDE else old_tier
    tier_changed = tier != old_tier
    if all(new[name] == old[name] for name in FACT_COLUMNS) and prompt_peak == old_peak \
            and reload == old_reload and not tier_changed:
        return False
    conn.execute(
        "UPDATE facts SET " + ", ".join(f"{name}=?" for name in FACT_COLUMNS)
        + ", prompt_peak=?, price_tier=?, break_reload=?, revisions = revisions + 1 WHERE provider=? AND fact_key=?",
        (*(new[name] for name in FACT_COLUMNS), prompt_peak, tier, reload, provider, key))
    kind, rule = effective_class(overrides, provider, thread_id, stored_kind, stored_rule)
    before, after = vector(old), vector(new)
    if tier_changed:
        _add_rollup(conn, (hour, provider, model, old_tier, kind, rule),
                    {column: -before[column] for column in VALUE_COLUMNS}, -1)
        conn.execute("DELETE FROM hourly WHERE hour=? AND provider=? AND model=? AND price_tier=? AND kind=? AND rule=? "
                     "AND requests=0 AND " + " AND ".join(f"{column}=0" for column in VALUE_COLUMNS),
                     (hour, provider, model, old_tier, kind, rule))
        _add_rollup(conn, (hour, provider, model, tier, kind, rule), after, 1)
    else:
        _add_rollup(conn, (hour, provider, model, tier, kind, rule),
                    {column: after[column] - before[column] for column in VALUE_COLUMNS}, 0)
    return True


def rebuild_rollups(conn: sqlite3.Connection, overrides: Mapping[tuple[str, str], str]) -> None:
    """Recompute every hourly rollup from facts, with the current overrides applied."""
    conn.execute("DELETE FROM hourly")
    buckets: dict[tuple[int, str, str, str, str, str], dict[str, int]] = {}
    for row in conn.execute("SELECT provider, thread_id, hour, model, price_tier, kind, rule, "
                            + ", ".join(FACT_COLUMNS) + " FROM facts"):
        provider, thread_id, hour, model, tier, kind, rule = row[:7]
        fields = dict(zip(FACT_COLUMNS, row[7:]))
        kind, rule = effective_class(overrides, provider, thread_id, kind, rule)
        bucket = (hour, provider, model, tier, kind, rule)
        target = buckets.setdefault(bucket, {column: 0 for column in ("requests",) + VALUE_COLUMNS})
        for column, value in vector(fields).items():
            target[column] += value
        target["requests"] += 1
    for bucket, totals in buckets.items():
        requests = totals.pop("requests")
        _add_rollup(conn, bucket, totals, requests)


def purge_provider(conn: sqlite3.Connection, provider: str) -> None:
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ledger_gap_details'").fetchone():
        conn.execute("DELETE FROM ledger_gap_details WHERE gap_id IN (SELECT id FROM gaps WHERE provider=?)", (provider,))
    # Tables added by later schemas may not exist yet when an older migration purges a provider.
    for table in ("ledger_omissions", "ledger_unknown_kinds", "ledger_message_evidence", "segments", "outcomes"):
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
            conn.execute(f"DELETE FROM {table} WHERE provider=?", (provider,))
    for table in ("provisional_facts", "source_facts", "facts", "hourly", "threads", "sources", "gaps", "counters", "overrides"):
        conn.execute(f"DELETE FROM {table} WHERE provider=?", (provider,))
    # Provider-scoped coverage metadata ("observedFrom:<P>", "pendingBytes:<P>", ...) goes with the rows it describes.
    for (key,) in conn.execute("SELECT key FROM meta").fetchall():
        if key.endswith(":" + provider):
            conn.execute("DELETE FROM meta WHERE key=?", (key,))
    recompute_globals(conn)


def recompute_globals(conn: sqlite3.Connection) -> None:
    """Global coverage aggregates from the providers that remain; drop the global clock when no facts remain."""
    for name in ("pendingBytes", "verifyingBytes"):
        total = sum(int(meta_value(conn, f"{name}:{provider}") or 0) for provider in model_mod.PROVIDERS)
        meta_set(conn, name, total)
    has_facts = conn.execute("SELECT 1 FROM facts UNION ALL SELECT 1 FROM provisional_facts LIMIT 1").fetchone()
    if has_facts is None:
        conn.execute("DELETE FROM meta WHERE key IN ('observedFrom', 'lastIngestedAt')")


# Only normalized accounting attributes are stored; arbitrary input records are never serialized.
_OBSERVATION_KEYS = ("provider", "fact_key", "thread_id", "model", "price_tier", "prompt_evidence", "hour",
                     "kind", "rule", "slug", "classification_version", "segment_turn", "segment_id", "merge", "break_reload")


def stage_observation(conn: sqlite3.Connection, source_key: str, generation: int, epoch: int,
                      fact: Mapping[str, Any]) -> None:
    """Stage one normalized fact in the caller's transaction, merging revisions in this epoch."""
    clean = {name: fact.get(name) for name in _OBSERVATION_KEYS}
    clean["fields"] = {name: fact["fields"].get(name) for name in FACT_COLUMNS}
    identity = (clean["provider"], source_key, generation, epoch, clean["fact_key"])
    old = conn.execute("SELECT observation FROM provisional_facts WHERE provider=? AND source_key=? "
                       "AND generation=? AND epoch=? AND fact_key=?", identity).fetchone()
    if old:
        previous = json.loads(old[0])
        if not clean["merge"]:
            return
        previous["fields"] = merge_fields(previous["fields"], clean["fields"])
        evidence = (previous.get("prompt_evidence"), clean.get("prompt_evidence"))
        previous["prompt_evidence"] = max((value for value in evidence if value is not None), default=None)
        if previous.get("break_reload") is None:
            previous["break_reload"] = fact.get("break_reload")
        clean = previous
    conn.execute("INSERT INTO provisional_facts VALUES (?, ?, ?, ?, ?, ?) "
                 "ON CONFLICT(provider, source_key, generation, epoch, fact_key) "
                 "DO UPDATE SET observation=excluded.observation", (*identity, json.dumps(clean, sort_keys=True)))


def discard_provisional(conn: sqlite3.Connection, provider: str, source_key: str) -> None:
    """Roll back every provisional fact and segment/outcome row of a source (a rewrite was detected)."""
    conn.execute("DELETE FROM provisional_facts WHERE provider=? AND source_key=?", (provider, source_key))
    discard_provisional_records(conn, provider, source_key)


def has_provisional(conn: sqlite3.Connection, provider: str, source_key: str) -> bool:
    if conn.execute("SELECT 1 FROM provisional_facts WHERE provider=? AND source_key=? LIMIT 1",
                    (provider, source_key)).fetchone() is not None:
        return True
    return any(conn.execute(f"SELECT 1 FROM {table} WHERE provider=? AND source_key=? AND provisional=1 LIMIT 1",
                            (provider, source_key)).fetchone() is not None
               for table in ("segments", "outcomes"))


def discard_provisional_records(conn: sqlite3.Connection, provider: str, source_key: str) -> bool:
    """Delete the provisional segment and outcome rows of a source. Confirmed rows stay. True when rows went.

    A row another source also saw while provisional is owned by the first source, so it goes with that source's
    rollback until the other source is next replayed (after a rewrite or verification). Rare.
    """
    removed = 0
    for table in ("segments", "outcomes"):
        removed += conn.execute(f"DELETE FROM {table} WHERE provider=? AND source_key=? AND provisional=1",
                                (provider, source_key)).rowcount
    return removed > 0


def promote_records(conn: sqlite3.Connection, provider: str, source_key: str, generation: int) -> bool:
    """Confirm the provisional segment and outcome rows a verified generation wrote. True when rows changed."""
    promoted = 0
    for table in ("segments", "outcomes"):
        promoted += conn.execute(f"UPDATE {table} SET provisional=0 WHERE provider=? AND source_key=? "
                                 "AND generation=? AND provisional=1",
                                 (provider, source_key, generation)).rowcount
    return promoted > 0


def _upsert_record(conn: sqlite3.Connection, table: str, key_column: str, key: str, *, provider: str,
                   source_key: str, generation: int, provisional: bool, values: Mapping[str, Any]) -> bool:
    """Insert a segment or outcome row, or update it in place. Returns True when stored data changed.

    The same record seen again from the same source only moves its generation forward, so a rewrite that
    drops it is detectable. A confirmed observation confirms a provisional row, even from another copy of
    the source. Nothing else overwrites an existing row, so copies collapse onto one row.
    """
    row = conn.execute(f"SELECT source_key, provisional FROM {table} WHERE provider=? AND {key_column}=?",
                       (provider, key)).fetchone()
    flag = 1 if provisional else 0
    if row is None:
        columns = list(values)
        conn.execute(f"INSERT INTO {table}(provider, {key_column}, {', '.join(columns)}, source_key, generation, provisional) "
                     f"VALUES (?, ?, {', '.join('?' * len(columns))}, ?, ?, ?)",
                     (provider, key, *(values[c] for c in columns), source_key, generation, flag))
        return True
    stored_source, stored_flag = row
    changed = False
    if stored_source == source_key:
        conn.execute(f"UPDATE {table} SET generation=? WHERE provider=? AND {key_column}=?",
                     (generation, provider, key))
    if stored_flag == 1 and flag == 0:
        conn.execute(f"UPDATE {table} SET source_key=?, generation=?, provisional=0 WHERE provider=? AND {key_column}=?",
                     (source_key, generation, provider, key))
        changed = True
    return changed


def upsert_segment(conn: sqlite3.Connection, segment: Mapping[str, Any], *, source_key: str, generation: int,
                   provisional: bool) -> bool:
    return _upsert_record(conn, "segments", "segment_id", segment["segment_id"], provider=segment["provider"],
                          source_key=source_key, generation=generation, provisional=provisional,
                          values={"thread_id": segment["thread_id"], "tag_kind": segment["tag_kind"],
                                  "tag_epoch": int(segment["tag_epoch"])})


def upsert_outcome(conn: sqlite3.Connection, outcome: Mapping[str, Any], *, source_key: str, generation: int,
                   provisional: bool) -> bool:
    return _upsert_record(conn, "outcomes", "message_key", outcome["message_key"], provider=outcome["provider"],
                          source_key=source_key, generation=generation, provisional=provisional,
                          values={"segment_id": outcome["segment_id"], "type": outcome["type"],
                                  "value": outcome["value"], "high": outcome["high"],
                                  "medium": outcome["medium"], "low": outcome["low"],
                                  "at_epoch": int(outcome["at_epoch"])})


def audit_records(conn: sqlite3.Connection, provider: str, source_key: str, generation: int) -> bool:
    """After a replay: True when a confirmed segment or outcome of this source was not seen in the new generation.

    Such rows stay (confirmed records are never deleted) and are then carried to the new generation, so one
    rewrite is reported once.
    """
    lowered = False
    for table in ("segments", "outcomes"):
        if conn.execute(f"SELECT 1 FROM {table} WHERE provider=? AND source_key=? AND provisional=0 "
                        "AND generation<? LIMIT 1", (provider, source_key, generation)).fetchone():
            lowered = True
        conn.execute(f"UPDATE {table} SET generation=? WHERE provider=? AND source_key=? AND provisional=0 "
                     "AND generation<?", (generation, provider, source_key, generation))
    return lowered


def provisional_exists(conn: sqlite3.Connection, providers: list[str]) -> bool:
    """True when any provisional fact is staged for one of the providers, within the caller's snapshot."""
    if not providers:
        return False
    placeholders = ",".join("?" for _ in providers)
    return conn.execute(f"SELECT 1 FROM provisional_facts WHERE provider IN ({placeholders}) LIMIT 1",
                        providers).fetchone() is not None


def open_debts(conn: sqlite3.Connection, providers: list[str]) -> list[tuple[str, int, Any]]:
    """(provider, consumed bytes, marker) for each source with an open deferred exact verification."""
    if not providers:
        return []
    placeholders = ",".join("?" for _ in providers)
    found = []
    # The text filter spares parsing the state of every other source.
    for provider, offset, raw in conn.execute(
            f"SELECT provider, byte_offset, state FROM sources WHERE provider IN ({placeholders}) "
            "AND state LIKE '%\"verification_debt\"%'", providers):
        try:
            debt = json.loads(raw).get("verification_debt")
        except (TypeError, ValueError):
            continue
        if debt:
            found.append((provider, int(offset), debt))
    return found


def verification_debt_bytes(conn: sqlite3.Connection, providers: list[str]) -> int:
    """Consumed prefix bytes with open deferred exact-verification markers."""
    return debt_bytes(open_debts(conn, providers))


def debt_bytes(debts: list[tuple[str, int, Any]]) -> int:
    return sum(max(1, offset) for _provider, offset, _debt in debts)


def oldest_debt_epoch(debts: list[tuple[str, int, Any]], providers: Iterable[str]) -> float | None:
    """When the oldest verification still open among these providers was first deferred."""
    oldest = None
    for provider, _offset, debt in debts:
        if provider not in providers:
            continue
        try:
            since = debt["first_deferred_epoch"]
        except (KeyError, TypeError):
            continue
        if oldest is None or since < oldest:
            oldest = since
    return oldest


def unverified_sources(conn: sqlite3.Connection, provider: str) -> list[dict[str, Any]]:
    """Persisted sources of one provider whose state holds provisional facts or an open verification."""
    rows = conn.execute("SELECT path_key, generation, byte_offset, head_key, state FROM sources WHERE provider=? "
                        "AND (state LIKE '%\"verify\"%' OR state LIKE '%\"provisional\"%' "
                        "OR state LIKE '%\"verification_debt\"%' "
                        "OR state LIKE '%\"ordered_tail_pending\"%')", (provider,)).fetchall()
    found = []
    for path_key, generation, byte_offset, head_key, text in rows:
        state = json.loads(text)
        if is_unverified(state):
            found.append({"path_key": path_key, "generation": generation, "byte_offset": byte_offset,
                          "head_key": head_key, "state": state})
    return found


def note_source_fact(conn: sqlite3.Connection, provider: str, source_key: str, fact_key: str,
                     generation: int, total: int | None) -> None:
    """Record that a source reported a fact in this generation (total=None: seen, value unknown)."""
    conn.execute(
        "INSERT INTO source_facts(provider, source_key, fact_key, generation, total, prev_total) "
        "VALUES(?, ?, ?, ?, ?, NULL) ON CONFLICT(provider, source_key, fact_key) DO UPDATE SET "
        "total = CASE WHEN excluded.total IS NULL THEN total WHEN generation < excluded.generation "
        "THEN excluded.total ELSE MAX(COALESCE(total, 0), excluded.total) END, "
        "prev_total = CASE WHEN excluded.total IS NULL THEN prev_total WHEN generation < excluded.generation "
        "THEN total ELSE prev_total END, generation = excluded.generation",
        (provider, source_key, fact_key, generation, total))


def audit_rewrite(conn: sqlite3.Connection, provider: str, source_key: str, generation: int) -> bool:
    """After a replay: True when the rewritten file dropped or lowered usage this source had confirmed."""
    lowered = conn.execute(
        "SELECT 1 FROM source_facts WHERE provider=? AND source_key=? AND (generation < ? OR "
        "(generation = ? AND prev_total IS NOT NULL AND total IS NOT NULL AND prev_total > total)) LIMIT 1",
        (provider, source_key, generation, generation)).fetchone() is not None
    conn.execute("DELETE FROM source_facts WHERE provider=? AND source_key=? AND generation < ?",
                 (provider, source_key, generation))
    conn.execute("UPDATE source_facts SET prev_total=NULL WHERE provider=? AND source_key=?", (provider, source_key))
    return lowered


def discard_epoch(conn: sqlite3.Connection, provider: str, source_key: str, generation: int, epoch: int) -> None:
    conn.execute("DELETE FROM provisional_facts WHERE provider=? AND source_key=? AND generation=? AND epoch=?",
                 (provider, source_key, generation, epoch))


def promote_epoch(conn: sqlite3.Connection, provider: str, source_key: str, generation: int, epoch: int) -> bool:
    """Merge a verified epoch into confirmed facts, then remove its staged support atomically."""
    rows = conn.execute("SELECT observation FROM provisional_facts WHERE provider=? AND source_key=? "
                        "AND generation=? AND epoch=? ORDER BY fact_key",
                        (provider, source_key, generation, epoch)).fetchall()
    overrides = load_overrides(conn)
    changed = False
    for (observation,) in rows:
        fact = json.loads(observation)
        changed = upsert_fact(conn, fact, merge=bool(fact["merge"]), overrides=overrides) or changed
        note_source_fact(conn, provider, source_key, fact["fact_key"], generation, int(fact["fields"]["total"]))
    discard_epoch(conn, provider, source_key, generation, epoch)
    return changed


def staged_changes(conn: sqlite3.Connection,
                   overrides: Mapping[tuple[str, str], str] | None = None) -> Iterator[tuple[int, dict[str, Any]]]:
    """What the staged observations change in the confirmed facts, as (sign, fact) pairs.

    A staged response that is already confirmed yields the confirmed fact with -1 and then the merged
    one with +1; a new one yields +1 only. Each fact has its resolved prompt_peak and price tier and is not
    changed after it is yielded, so a reader can add `sign` times each one to what the facts table holds.
    """
    staged = conn.execute("SELECT provider, fact_key, observation FROM provisional_facts "
                          "ORDER BY provider, fact_key, source_key, generation, epoch").fetchall()
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for provider, key, payload in staged:
        groups.setdefault((provider, key), []).append(json.loads(payload))
    columns = ("thread_id", "model", "price_tier", "hour", "kind", "rule", "prompt_peak", "segment_id", "segment_turn",
               "break_reload")
    selected = columns if has_break_reload(conn) else (*columns[:-1], "NULL")
    query = f"SELECT {', '.join((*selected, *FACT_COLUMNS))} FROM facts WHERE provider=? AND fact_key=?"

    for (provider, key), observations in groups.items():
        row = conn.execute(query, (provider, key)).fetchone()
        effective = None
        if row:
            confirmed = dict(zip(columns, row), provider=provider,
                             fields=dict(zip(FACT_COLUMNS, row[len(columns):])))
            yield -1, confirmed
            effective = dict(confirmed)  # merging rebinds keys, so the yielded fact stays as it was
        for observation in observations:
            if effective is None:
                effective = observation
            elif observation["merge"]:
                effective["fields"] = merge_fields(effective["fields"], observation["fields"])
                evidence = (effective.get("prompt_peak"), effective.get("prompt_evidence"),
                            observation.get("prompt_evidence"))
                effective["prompt_peak"] = max((value for value in evidence if value is not None), default=None)
                if effective.get("break_reload") is None:
                    effective["break_reload"] = observation.get("break_reload")
        if effective is not None:
            if provider == model_mod.CLAUDE:
                effective["prompt_peak"] = effective.get("prompt_peak", effective.get("prompt_evidence"))
                effective["price_tier"] = model_mod.claude_price_tier(effective["model"], effective["prompt_peak"])
            yield 1, effective


def summary_rows(conn: sqlite3.Connection, start_hour: int, end_hour: int) -> list[dict[str, Any]]:
    columns = ("requests",) + VALUE_COLUMNS
    sums = ", ".join(f"SUM({column})" for column in columns)
    rows = conn.execute(
        f"SELECT provider, model, price_tier, kind, rule, {sums} FROM hourly "
        "WHERE hour >= ? AND hour < ? GROUP BY provider, model, price_tier, kind, rule",
        (start_hour, end_hour)).fetchall()
    buckets = {tuple(row[:5]): dict(zip(columns, row[5:])) for row in rows}
    if conn.execute("SELECT 1 FROM provisional_facts LIMIT 1").fetchone() is None:
        return [dict(zip(("provider", "model", "price_tier", "kind", "rule") + columns, row)) for row in rows]
    overrides = load_overrides(conn)
    for sign, fact in staged_changes(conn):
        if not start_hour <= fact["hour"] < end_hour:
            continue
        kind, rule = effective_class(overrides, fact["provider"], fact["thread_id"], fact["kind"], fact["rule"])
        key = (fact["provider"], fact["model"], fact["price_tier"], kind, rule)
        target = buckets.setdefault(key, {name: 0 for name in columns})
        target["requests"] += sign
        for name, value in vector(fact["fields"]).items():
            target[name] += sign * value
    return [dict(zip(("provider", "model", "price_tier", "kind", "rule"), key), **values)
            for key, values in buckets.items() if values["requests"]]


def window_totals(conn: sqlite3.Connection, start_hour: int, end_hour: int) -> sqlite3.Cursor:
    """Confirmed rollups as (hour, provider, model, tier, requests, *VALUE_COLUMNS)."""
    sums = ", ".join(f"SUM({column})" for column in ("requests", *VALUE_COLUMNS))
    return conn.execute(f"SELECT hour, provider, model, price_tier, {sums} FROM hourly WHERE hour >= ? AND hour < ? "
                        "GROUP BY hour, provider, model, price_tier", (start_hour, end_hour))


# A Claude request above this many prompt tokens counts as "past 100K".
PAST_PROMPT_TOKENS = 100_000


def thread_evidence(conn: sqlite3.Connection) -> dict[tuple[str, str], tuple[bool, bool, bool, str | None]]:
    """{(provider, thread): (subagent, interactive, review, agent type)}, from any of its sources."""
    rows = conn.execute(
        "SELECT provider, json_extract(state, '$.thread') AS thread, MAX(json_extract(state, '$.sub')), "
        "MAX(json_extract(state, '$.interactive')), MAX(json_extract(state, '$.exec_review')), "
        "MAX(json_extract(state, '$.agent_type')) FROM sources GROUP BY provider, thread")
    return {(row[0], row[1]): (bool(row[2]), bool(row[3]), bool(row[4]), row[5])
            for row in rows if row[1] is not None}


def segment_ids(conn: sqlite3.Connection) -> set[tuple[str, str]]:
    return {(row[0], row[1]) for row in conn.execute("SELECT provider, segment_id FROM segments")}


def run_totals(conn: sqlite3.Connection, from_hour: int, end_hour: int, shown: Iterable[str],
               named: Iterable[str]) -> sqlite3.Cursor:
    """Confirmed facts outside any segment, for threads that may be subagents.

    A candidate has a source that says subagent or none that says interactive, is a Claude `agent-` id, or
    is a Codex thread `named` as an agent; the caller drops the ones that are not agents. Each row is
    (provider, thread, segment_turn, hour, model, tier, kind, rule, requests, *VALUE_COLUMNS,
    requests without a prompt size).
    """
    aggregates = {name: f"SUM(f.{name})" for name in ("input_total", "output_total", "total")}
    for name, (value_column, miss_column) in NULLABLE_COLUMNS.items():
        aggregates[value_column] = f"SUM(COALESCE(f.{name}, 0))"
        aggregates[miss_column] = f"SUM(f.{name} IS NULL)"
    sums = ", ".join(aggregates[column] for column in VALUE_COLUMNS)
    providers = list(shown)
    placeholders = ",".join("?" for _ in providers)
    # The + keeps SQLite on the hour index.
    return conn.execute(
        "WITH candidates(provider, thread) AS (SELECT provider, json_extract(state, '$.thread') AS thread "
        "FROM sources GROUP BY provider, thread HAVING MAX(COALESCE(json_extract(state, '$.sub'), 0)) "
        "OR NOT MAX(COALESCE(json_extract(state, '$.interactive'), 0))) "
        "SELECT f.provider, f.thread_id, f.segment_turn, f.hour, f.model, f.price_tier, f.kind, f.rule, COUNT(*), "
        f"{sums}, SUM(f.prompt_peak IS NULL) FROM facts f "
        "LEFT JOIN segments s ON s.provider=f.provider AND s.segment_id=f.segment_id "
        f"WHERE f.hour >= ? AND f.hour < ? AND +f.provider IN ({placeholders}) AND s.segment_id IS NULL AND "
        "((+f.provider, f.thread_id) IN (SELECT provider, thread FROM candidates) "
        f"OR (f.provider='{model_mod.CLAUDE}' AND f.thread_id GLOB 'agent-*') "
        f"OR (f.provider='{model_mod.CODEX}' AND f.thread_id IN (SELECT value FROM json_each(?)))) "
        "GROUP BY f.provider, f.thread_id, f.segment_turn, f.hour, f.model, f.price_tier, f.kind, f.rule",
        (from_hour, end_hour, *providers, json.dumps(sorted(named))))


def past_flag(provider: str, prompt_peak: int | None) -> int:
    """1 or 0 for a Claude request with a recorded prompt size, else -1 (unknown, or not recorded for Codex)."""
    if provider != model_mod.CLAUDE or prompt_peak is None:
        return -1
    return 1 if prompt_peak > PAST_PROMPT_TOKENS else 0


def breakdown_groups(conn: sqlite3.Connection, start_hour: int, end_hour: int) -> sqlite3.Cursor:
    """Confirmed facts grouped by (hour, provider, model, tier, kind, thread, past).

    Each row is those seven, then whether any fact was tagged, the request count, VALUE_COLUMNS
    (token sums and, per nullable field, how many facts lack it), the output tokens of the requests
    with a known reasoning count, the requests tracked for breaks and the largest prompt.
    """
    aggregates = {name: f"SUM({name})" for name in ("input_total", "output_total", "total")}
    for name, (value_column, miss_column) in NULLABLE_COLUMNS.items():
        aggregates[value_column] = f"SUM(COALESCE({name}, 0))"
        aggregates[miss_column] = f"SUM({name} IS NULL)"
    sums = [aggregates[column] for column in VALUE_COLUMNS]
    past = (f"CASE WHEN provider='{model_mod.CLAUDE}' AND prompt_peak IS NOT NULL "
            f"THEN prompt_peak > {PAST_PROMPT_TOKENS} ELSE -1 END")
    tracked = "COUNT(break_reload)" if has_break_reload(conn) else "0"
    sums += ["SUM(CASE WHEN reasoning_output IS NOT NULL THEN output_total ELSE 0 END)", tracked, "MAX(prompt_peak)"]
    return conn.execute(
        f"SELECT hour, provider, model, price_tier, kind, thread_id, {past} AS past, rule, MAX(rule='tag'), "
        f"COUNT(*), {', '.join(sums)} FROM facts WHERE hour >= ? AND hour < ? "
        "GROUP BY hour, provider, model, price_tier, kind, thread_id, past, rule", (start_hour, end_hour))


def segment_totals(conn: sqlite3.Connection, start_hour: int) -> dict[tuple[str, str], dict[tuple[str, str], list[int]]]:
    """Confirmed sums for each segment with facts from start_hour on, per (model, tier):
    [requests, *VALUE_COLUMNS, requests without a prompt size]."""
    aggregates = {name: f"SUM({name})" for name in ("input_total", "output_total", "total")}
    for name, (value_column, miss_column) in NULLABLE_COLUMNS.items():
        aggregates[value_column] = f"SUM(COALESCE({name}, 0))"
        aggregates[miss_column] = f"SUM({name} IS NULL)"
    sums = ", ".join(aggregates[column] for column in VALUE_COLUMNS)
    totals: dict[tuple[str, str], dict[tuple[str, str], list[int]]] = {}
    for row in conn.execute(
            f"SELECT provider, segment_id, model, price_tier, COUNT(*), {sums}, SUM(prompt_peak IS NULL) FROM facts "
            "WHERE hour >= ? AND segment_id IS NOT NULL GROUP BY provider, segment_id, model, price_tier",
            (start_hour,)):
        totals.setdefault((row[0], row[1]), {})[(row[2], row[3])] = list(row[4:])
    return totals


def break_facts(conn: sqlite3.Connection, start_hour: int, end_hour: int) -> list[dict[str, Any]]:
    """Confirmed Claude facts that re-sent old text after a break. Empty on a ledger without the column."""
    if not has_break_reload(conn):
        return []
    columns = ("thread_id", "model", "price_tier", "hour", "kind", "rule", "prompt_peak", "break_reload")
    rows = conn.execute(f"SELECT {', '.join((*columns, *FACT_COLUMNS))} FROM facts "
                        # The + keeps SQLite on the hour index. By provider it reads every Claude fact ever stored.
                        "WHERE hour >= ? AND hour < ? AND +provider=? AND break_reload > 0 ORDER BY fact_key",
                        (start_hour, end_hour, model_mod.CLAUDE))
    return [dict(zip(columns, row), fields=dict(zip(FACT_COLUMNS, row[len(columns):]))) for row in rows]


def fact_and_rollup_totals(conn: sqlite3.Connection) -> tuple[int, int]:
    """Sum of fact totals and of rollup totals; equal whenever rollups match facts."""
    facts = conn.execute("SELECT COALESCE(SUM(total), 0) FROM facts").fetchone()[0]
    rollups = conn.execute("SELECT COALESCE(SUM(total), 0) FROM hourly").fetchone()[0]
    return int(facts), int(rollups)


OUTCOME_STATUS_VALUES = ("done", "partial", "blocked")
OUTCOME_VERDICT_VALUES = ("no_material_issues", "changes_needed", "blocked")


def empty_outcome_group() -> dict[str, Any]:
    return {"segments": 0, "recorded": 0, "nearMiss": 0,
            "status": {value: 0 for value in OUTCOME_STATUS_VALUES},
            "verdict": {value: 0 for value in OUTCOME_VERDICT_VALUES},
            "findings": {"high": 0, "medium": 0, "low": 0}}


def _outcome_lines(conn: sqlite3.Connection, start_hour: int, end_hour: int,
                   segments: Mapping[tuple[str, str], Any]) -> tuple[list[tuple[str, str]], dict[tuple[str, str], tuple]]:
    """The outcome lines of `segments`: the segment of each near miss, and each segment's latest result.

    The latest status or verdict line (max at_epoch, ties by message key) is the result, as
    (at_epoch, message_key, type, value, high, medium, low).
    """
    near: list[tuple[str, str]] = []
    latest: dict[tuple[str, str], tuple[int, str, str, str | None, int | None, int | None, int | None]] = {}
    lines = conn.execute(
        "SELECT o.provider, o.segment_id, o.type, o.value, o.high, o.medium, o.low, o.at_epoch, o.message_key "
        "FROM outcomes o JOIN segments s ON s.provider=o.provider AND s.segment_id=o.segment_id "
        "WHERE s.tag_epoch>=? AND s.tag_epoch<?", (start_hour, end_hour)).fetchall()
    for provider, segment_id, kind_name, value, high, medium, low, at_epoch, message_key in lines:
        key = (provider, segment_id)
        if key not in segments:
            continue
        if kind_name == "near_miss":
            near.append(key)
            continue
        candidate = (int(at_epoch), message_key, kind_name, value, high, medium, low)
        if key not in latest or candidate[:2] > latest[key][:2]:
            latest[key] = candidate
    return near, latest


def segment_results(conn: sqlite3.Connection, start_hour: int, end_hour: int,
                    overrides: Mapping[tuple[str, str], str]) -> dict[tuple[str, str], dict[str, Any]]:
    """Segments whose tag epoch is in [start_hour, end_hour), keyed by (provider, segment_id).

    The same selection and result rule as outcome_groups, one entry per segment with its result as
    (type, value, high, medium, low).
    """
    segments: dict[tuple[str, str], dict[str, Any]] = {}
    for provider, segment_id, thread_id, tag_kind, tag_epoch in conn.execute(
            "SELECT provider, segment_id, thread_id, tag_kind, tag_epoch FROM segments "
            "WHERE tag_epoch>=? AND tag_epoch<?", (start_hour, end_hour)):
        kind, _rule = effective_class(overrides, provider, thread_id, tag_kind, "tag")
        segments[(provider, segment_id)] = {"threadId": thread_id, "kind": kind, "tagEpoch": int(tag_epoch),
                                            "result": None}
    for key, line in _outcome_lines(conn, start_hour, end_hour, segments)[1].items():
        segments[key]["result"] = line[2:]
    return segments


def outcome_groups(conn: sqlite3.Connection, start_hour: int, end_hour: int,
                   overrides: Mapping[tuple[str, str], str]) -> dict[tuple[str, str], dict[str, Any]]:
    """Outcome counts per (provider, kind) for segments whose tag epoch is in [start_hour, end_hour).

    Anchored on the segment's tag epoch, so a result written after the range end still counts for a brief
    inside it. Outcome rows join to segments in range only. Provisional rows count, as provisional facts do.
    Kind is the segment's tag kind through the thread override. The latest status or verdict line per segment
    (max at_epoch, ties by message key) is the segment's result; near misses count separately.
    """
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    kind_of: dict[tuple[str, str], str] = {}
    for provider, segment_id, thread_id, tag_kind in conn.execute(
            "SELECT provider, segment_id, thread_id, tag_kind FROM segments WHERE tag_epoch>=? AND tag_epoch<?",
            (start_hour, end_hour)):
        kind, _rule = effective_class(overrides, provider, thread_id, tag_kind, "tag")
        kind_of[(provider, segment_id)] = kind
        groups.setdefault((provider, kind), empty_outcome_group())["segments"] += 1
    near, latest = _outcome_lines(conn, start_hour, end_hour, kind_of)
    for key in near:
        groups[(key[0], kind_of[key])]["nearMiss"] += 1
    for key, (_at, _message, kind_name, value, high, medium, low) in latest.items():
        group = groups[(key[0], kind_of[key])]
        group["recorded"] += 1
        if kind_name == "status":
            group["status"][value] += 1
        else:
            group["verdict"][value] += 1
            group["findings"]["high"] += int(high)
            group["findings"]["medium"] += int(medium)
            group["findings"]["low"] += int(low)
    return groups
