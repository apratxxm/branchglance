"""Work ledger facade: exact observed usage per model and kind of work, with explicit coverage.

The caller supplies the data directory and the Claude and Codex roots. Nothing here
reads a default profile path. Ingestion runs only for providers the caller marks as
collected; summaries hide providers the caller does not show.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from . import ledger_classify, ledger_ingest, ledger_model, ledger_store as store

LEDGER_SCHEMA_VERSION_KEY = "schemaVersion"
_COUNT_COLUMNS = ("requests",) + store.VALUE_COLUMNS


def _iso(epoch: float | int | None) -> str | None:
    if epoch is None:
        return None
    return datetime.fromtimestamp(int(epoch), timezone.utc).isoformat()


def _hour(epoch: float) -> int:
    return int(epoch // 3600) * 3600


class LedgerUnavailable(RuntimeError):
    """A read-only view could not be produced: the database is missing, locked, or not yet migrated."""


class Ledger:
    def __init__(self, data_dir: Path | str, *, claude_root: Path | str, codex_root: Path | str,
                 clock: Callable[[], float] = time.time, kind_registry_path: Path | str | None = None) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.kind_registry_path = Path(kind_registry_path) if kind_registry_path is not None else self.data_dir / "ledger-kinds.json"
        try:
            with self.kind_registry_path.open("x", encoding="utf-8") as handle:
                json.dump([{"kind": kind, "meaning": meaning} for kind, meaning in
                           ledger_classify.DEFAULT_KIND_REGISTRY.items()], handle, indent=2)
        except FileExistsError:
            pass
        self.db_path = self.data_dir / store.DB_NAME
        self.recovery_intent_path = self.data_dir / (store.DB_NAME + ".recovery-intent")
        self.clock = clock
        self.recovery: dict[str, Any] | None = None
        self.conn = self._open()
        self._ingestor = ledger_ingest.Ingestor(self.conn, claude_root=Path(claude_root),
                                                codex_root=Path(codex_root), clock=clock,
                                                kind_registry_path=self.kind_registry_path)

    # ------------------------------------------------------------------ lifecycle

    def _open(self) -> sqlite3.Connection:
        if self.recovery_intent_path.exists():
            self.recovery = self._load_recovery_intent()
            self._quarantine(self.recovery["quarantined"])
            return self._open_replacement()
        if self.db_path.exists():
            try:
                conn = store.connect(self.db_path)
            except sqlite3.OperationalError:
                raise  # locked or unavailable: never rebuild a database that might be healthy
            except sqlite3.DatabaseError:
                self.recovery = self._begin_recovery("unreadable")
            else:
                try:
                    store.quick_check(conn)
                except sqlite3.OperationalError:
                    conn.close()
                    raise  # a locked or busy integrity check proves nothing about corruption
                except sqlite3.DatabaseError:
                    conn.close()
                    self.recovery = self._begin_recovery("corrupt")
                else:
                    try:
                        store.migrate(conn)
                    except BaseException:
                        conn.close()
                        raise
                    return conn
        return self._open_replacement()

    def _open_replacement(self) -> sqlite3.Connection:
        conn = store.connect(self.db_path)
        try:
            store.quick_check(conn)
            store.migrate(conn)
            if self.recovery:
                recovery_key = "recovery:" + self.recovery["id"]
                with store.transaction(conn):
                    if store.meta_value(conn, recovery_key) is None:
                        store.add_gap(conn, "*", "corruption-recovery", int(self.clock()), 0)
                        store.meta_set(conn, recovery_key, "recorded")
                self._clear_recovery_intent()
        except BaseException:
            conn.close()
            raise
        return conn

    def _begin_recovery(self, reason: str) -> dict[str, Any]:
        token = uuid.uuid4().hex
        intent = {"status": "rebuilt", "reason": reason, "id": token,
                  "quarantined": f"{self.db_path.name}.corrupt-{token}"}
        temporary = self.recovery_intent_path.with_name(self.recovery_intent_path.name + "." + token + ".tmp")
        with temporary.open("x", encoding="utf-8") as handle:
            json.dump(intent, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, self.recovery_intent_path)
        self._quarantine(intent["quarantined"])
        return intent

    def _load_recovery_intent(self) -> dict[str, Any]:
        intent = json.loads(self.recovery_intent_path.read_text(encoding="utf-8"))
        token = intent.get("id") if isinstance(intent, dict) else None
        if (not isinstance(token, str) or len(token) != 32 or any(c not in "0123456789abcdef" for c in token)
                or intent.get("quarantined") != f"{self.db_path.name}.corrupt-{token}"
                or intent.get("reason") not in {"corrupt", "unreadable"}):
            raise ValueError("invalid ledger recovery intent")
        return intent

    def _clear_recovery_intent(self) -> None:
        self.recovery_intent_path.unlink()

    def _quarantine(self, name: str) -> None:
        """Move a corrupt database aside (kept for inspection) so a clean one can be rebuilt."""
        target = self.db_path.with_name(name)
        if target.exists() and self.db_path.exists():
            return  # Quarantine completed; the current database is the replacement.
        if not target.exists() and self.db_path.exists():
            self.db_path.rename(target)
        for suffix in ("-wal", "-shm"):
            side = self.db_path.with_name(self.db_path.name + suffix)
            if side.exists():
                side.rename(target.with_name(target.name + suffix))

    def close(self) -> None:
        self.conn.close()

    def health(self) -> dict[str, Any]:
        return {"status": "rebuilt" if self.recovery else "ok", "recovery": self.recovery,
                "schemaVersion": int(store.meta_value(self.conn, LEDGER_SCHEMA_VERSION_KEY) or 0)}

    # ------------------------------------------------------------------ writes

    def ingest(self, collect: Mapping[str, bool] | None = None, *, budget_bytes: int | None = None,
               fault: Callable[[str], None] | None = None,
               should_stop: Callable[[], bool] | None = None) -> dict[str, Any]:
        """Read retained sources for collected providers only. Fail closed: no collect, no reads.

        fault is a test seam: it is called inside the transaction at "after_facts" and
        "after_cursor", and raising there must leave nothing counted or advanced.
        should_stop is polled between files and once per hashed verification chunk; a stop
        commits nothing from the interrupted step and returns with "stopped": True.
        """
        return self._ingestor.run(dict(collect or {}), budget_bytes, fault, should_stop)

    def pending_bytes(self, show: Mapping[str, bool] | None = None) -> int:
        """Bytes not yet read from the last pass, counting only providers the show policy allows."""
        allowed = [name for name in ledger_model.PROVIDERS if show is None or show.get(name)]
        return sum(int(store.meta_value(self.conn, f"pendingBytes:{name}") or 0) for name in allowed)

    def set_override(self, provider: str, thread_id: str, kind: str) -> None:
        if kind not in ledger_classify.load_kind_registry(self.kind_registry_path) and kind != "other":
            raise ValueError(f"unknown kind: {kind}")
        with store.transaction(self.conn) as conn:
            conn.execute("INSERT INTO overrides(provider, thread_id, kind) VALUES(?, ?, ?) "
                         "ON CONFLICT(provider, thread_id) DO UPDATE SET kind=excluded.kind",
                         (provider, thread_id, kind))
            self._rebuild(conn)

    def clear_override(self, provider: str, thread_id: str) -> None:
        with store.transaction(self.conn) as conn:
            conn.execute("DELETE FROM overrides WHERE provider=? AND thread_id=?", (provider, thread_id))
            self._rebuild(conn)

    def rebuild_rollups(self) -> None:
        with store.transaction(self.conn) as conn:
            self._rebuild(conn)

    def purge(self, provider: str) -> None:
        """Delete everything stored for one provider, in one transaction.

        Facts, rollups, cursors, gaps, overrides, provider-scoped coverage metadata and the in-memory
        partial verification for that provider go together. Other providers' rows are untouched.
        Quarantined database copies are removed after the commit: they are whole-database snapshots of
        corrupt files, and recovery rebuilds from the retained transcripts.
        """
        if provider not in ledger_model.PROVIDERS:
            raise ValueError(f"unknown provider: {provider}")
        with store.transaction(self.conn) as conn:
            store.purge_provider(conn, provider)
            store.meta_set(conn, "revision", int(store.meta_value(conn, "revision") or 0) + 1)
        self._ingestor.forget_provider(provider)
        self._remove_quarantined_copies()

    def _remove_quarantined_copies(self) -> None:
        for path in self.data_dir.glob(self.db_path.name + ".corrupt-*"):
            path.unlink(missing_ok=True)

    def _rebuild(self, conn: sqlite3.Connection) -> None:
        store.rebuild_rollups(conn, store.load_overrides(conn))
        store.meta_set(conn, "revision", int(store.meta_value(conn, "revision") or 0) + 1)

    # ------------------------------------------------------------------ reads

    def summary(self, start: float, end: float, *, show: Mapping[str, bool] | None = None,
                time_zone: str = "UTC", plan_fee_usd: float | None = None) -> dict[str, Any]:
        """Per provider+model+kind rows and totals for hours in [start, end), from one snapshot."""
        now = self.clock()
        conn = store.connect_readonly(self.db_path)
        try:
            return self._payload(conn, now, start, end, show=show, time_zone=time_zone, plan_fee_usd=plan_fee_usd)
        finally:
            conn.close()

    @staticmethod
    def _payload(conn: sqlite3.Connection, now: float, start: float, end: float, *,
                 show: Mapping[str, bool] | None, time_zone: str, plan_fee_usd: float | None) -> dict[str, Any]:
        with store.snapshot(conn):
            schema = int(store.meta_value(conn, LEDGER_SCHEMA_VERSION_KEY) or 0)
            target = max(store.MIGRATIONS)
            if schema != target:
                raise LedgerUnavailable(f"ledger schema {schema} is incompatible with supported schema {target}")
            raw = store.summary_rows(conn, _hour(start), int(end))
            outcome_raw = store.outcome_groups(conn, _hour(start), int(end), store.load_overrides(conn))
            coverage = Ledger._coverage(conn, now, show)
            revision = int(store.meta_value(conn, "revision") or 0)
        rows = Ledger._rows(raw, show)
        outcome_rows = Ledger._outcome_rows(outcome_raw, show)
        outcome_total = store.empty_outcome_group()
        for row in outcome_rows:
            Ledger._add_outcome(outcome_total, row["outcomes"])
        totals = {"requests": 0, "inputTotal": 0, "outputTotal": 0, "totalTokens": 0, "knownCostUsd": None,
                  "costComplete": True, "unpricedTokens": 0, "outcomes": outcome_total}
        known = 0.0
        for row in rows:
            totals["requests"] += row["requests"]
            totals["inputTotal"] += row["inputTotal"]
            totals["outputTotal"] += row["outputTotal"]
            totals["totalTokens"] += row["totalTokens"]
            totals["unpricedTokens"] += row["unpricedTokens"]
            totals["costComplete"] = totals["costComplete"] and row["costComplete"]
            if row["knownCostUsd"] is not None:
                known += row["knownCostUsd"]
                totals["knownCostUsd"] = round(known, 6)
        ratio_value = None
        if plan_fee_usd and plan_fee_usd > 0 and totals["knownCostUsd"] is not None and totals["costComplete"]:
            ratio_value = round(totals["knownCostUsd"] / plan_fee_usd, 2)
        return {
            "schemaVersion": schema,
            "ledgerRevision": revision,
            "generatedAt": _iso(now),
            "range": {"start": _iso(start), "end": _iso(end), "timeZone": time_zone},
            "coverage": coverage,
            "pricingVersion": ledger_model.pricing_version(),
            "classificationVersion": ledger_classify.CLASSIFICATION_VERSION,
            "rows": rows,
            "outcomeRows": outcome_rows,
            "totals": totals,
            "apiRatio": {
                "value": ratio_value, "basis": "api-equivalent / plan fee", "planFeeUsd": plan_fee_usd,
                "unavailableReason": None if ratio_value is not None else (
                    "plan fee not provided" if not plan_fee_usd else "cost incomplete"),
            },
            "planConsumedPercent": None,
            "planConsumedUnavailableReason": "Local logs carry no allowance data",
        }


    @staticmethod
    def _rows(raw: list[dict[str, Any]], show: Mapping[str, bool] | None) -> list[dict[str, Any]]:
        groups: dict[tuple[str, str, str], dict[str, Any]] = {}
        for record in raw:
            provider, model, tier, kind, rule = (record[name] for name in ("provider", "model", "price_tier", "kind", "rule"))
            if show is not None and not show.get(provider):
                continue
            group = groups.setdefault((provider, model, kind), {
                "sums": {column: 0 for column in _COUNT_COLUMNS}, "rules": set(), "known": 0.0,
                "priced": False, "unpriced": 0,
                "missingCost": ledger_model.providers.base_rate_only(provider, model)})
            sums = {column: int(record[column] or 0) for column in _COUNT_COLUMNS}
            for column in _COUNT_COLUMNS:
                group["sums"][column] += sums[column]
            group["rules"].add(rule)
            cost = ledger_model.price_usd(provider, model, tier, sums)
            if cost is None:
                group["unpriced"] += sums["total"]
            else:
                group["known"] += cost
                group["priced"] = True
            for field in ledger_model.COST_NULLABLE_FIELDS[provider]:
                if sums[store.NULLABLE_COLUMNS[field][1]]:
                    group["missingCost"] = True
            if provider == ledger_model.CLAUDE and sums["cache_write_unknown"] > 0:
                group["missingCost"] = True
        rows = []
        for (provider, model, kind), group in sorted(groups.items()):
            sums = group["sums"]
            requests = sums["requests"]

            def breakdown(field: str) -> int | None:
                value_column, miss_column = store.NULLABLE_COLUMNS[field]
                if requests and sums[miss_column] == requests:
                    return None
                return sums[value_column]

            rules = group["rules"]
            rows.append({
                "provider": provider,
                "modelId": model,
                "displayName": model,
                "kind": kind,
                "requests": requests,
                "inputTotal": sums["input_total"],
                "cachedRead": breakdown("cached_read"),
                "cacheWrite5m": breakdown("cache_write_5m"),
                "cacheWrite1h": breakdown("cache_write_1h"),
                "cacheWriteUnknown": breakdown("cache_write_unknown"),
                "outputTotal": sums["output_total"],
                "reasoningOutput": breakdown("reasoning_output"),
                "totalTokens": sums["total"],
                "knownCostUsd": round(group["known"], 6) if group["priced"] else None,
                "costComplete": group["unpriced"] == 0 and not group["missingCost"],
                "unpricedTokens": group["unpriced"],
                "classification": {
                    "status": "override" if rules == {"override"} else "inferred",
                    "source": next(iter(rules)) if len(rules) == 1 else "mixed",
                },
            })
        return rows

    @staticmethod
    def _outcome_rows(groups: Mapping[tuple[str, str], dict[str, Any]], show: Mapping[str, bool] | None) -> list[dict[str, Any]]:
        """One row per (provider, kind) with segments in range, including segments that have no facts.

        Outcomes are not attributed to a model (segments carry none), so they are not put on the model rows.
        """
        rows = []
        for (provider, kind), group in sorted(groups.items()):
            if show is not None and not show.get(provider):
                continue
            rows.append({"provider": provider, "kind": kind, "outcomes": group})
        return rows

    @staticmethod
    def _add_outcome(total: dict[str, Any], group: Mapping[str, Any]) -> None:
        for name in ("segments", "recorded", "nearMiss"):
            total[name] += group[name]
        for name in ("status", "verdict", "findings"):
            for field, value in group[name].items():
                total[name][field] += value

    def coverage(self) -> dict[str, Any]:
        conn = store.connect_readonly(self.db_path)
        try:
            with store.snapshot(conn):
                return self._coverage(conn, self.clock())
        finally:
            conn.close()

    @staticmethod
    def _coverage(conn: sqlite3.Connection, now: float, show: Mapping[str, bool] | None = None) -> dict[str, Any]:
        allowed = [name for name in ledger_model.PROVIDERS if show is None or show.get(name)]
        observed_values = [store.meta_value(conn, "observedFrom:" + name) for name in allowed]
        last_values = [store.meta_value(conn, "lastIngestedAt:" + name) for name in allowed]
        observed_values = [int(value) for value in observed_values if value is not None]
        last_values = [int(value) for value in last_values if value is not None]
        # Older ledgers only have global metadata; use it only with no filter.
        observed = min(observed_values) if observed_values else (store.meta_value(conn, "observedFrom") if show is None else None)
        last = max(last_values) if last_values else (store.meta_value(conn, "lastIngestedAt") if show is None else None)
        if show is None:
            pending = int(store.meta_value(conn, "pendingBytes") or 0)
            verifying = int(store.meta_value(conn, "verifyingBytes") or 0)
        else:
            pending = sum(int(store.meta_value(conn, "pendingBytes:" + name) or 0) for name in allowed)
            verifying = sum(int(store.meta_value(conn, "verifyingBytes:" + name) or 0) for name in allowed)
        debts = store.open_debts(conn, allowed)
        verifying = max(verifying, store.debt_bytes(debts))
        collected = set(json.loads(store.meta_value(conn, "collected") or "[]"))
        since = store.oldest_debt_epoch(debts, collected)
        failed = [store.meta_value(conn, "lastReadFailureAt:" + name) for name in allowed]
        failed = [int(value) for value in failed if value is not None]
        selected = allowed + ["*"]
        placeholders = ",".join("?" for _ in selected)
        counts = {name: int(value or 0) for name, value in conn.execute(
            f"SELECT name, SUM(value) FROM counters WHERE provider IN ({placeholders}) GROUP BY name", selected)}
        gap_count = conn.execute(f"SELECT COUNT(*) FROM gaps WHERE provider IN ({placeholders})", selected).fetchone()[0]
        gaps = []
        has_details = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ledger_gap_details'").fetchone()
        detail_join = "LEFT JOIN ledger_gap_details d ON d.gap_id=g.id" if has_details else ""
        detail_cols = "d.thread_id, d.interval_start, d.interval_end" if has_details else "NULL, NULL, NULL"
        for provider, kind, at, thread, start, end in conn.execute(
                f"SELECT g.provider, g.kind, g.at_epoch, {detail_cols} FROM gaps g {detail_join} "
                f"WHERE g.provider IN ({placeholders}) "
                # The advisory lowered-usage gap lists after the reset gap it explains.
                "ORDER BY g.kind = 'rewrite-lowered-confirmed', g.id DESC LIMIT 20", selected):
            gap = {"provider": provider, "kind": kind, "at": _iso(at)}
            if thread is not None:
                gap.update(threadId=thread, intervalStart=_iso(start), intervalEnd=_iso(end))
            gaps.append(gap)
        omissions = 0
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ledger_omissions'").fetchone():
            omissions = conn.execute(f"SELECT COUNT(*) FROM ledger_omissions WHERE provider IN ({placeholders})", selected).fetchone()[0]
        unknown_kinds = {}
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ledger_unknown_kinds'").fetchone():
            unknown_kinds = dict(conn.execute(
                f"SELECT kind, COUNT(*) FROM ledger_unknown_kinds WHERE provider IN ({placeholders}) "
                "GROUP BY kind ORDER BY kind", selected))
        if verifying or store.provisional_exists(conn, allowed):
            # Staged usage is unconfirmed even when an interrupted run left the coverage meta behind.
            status = "verifying"
        elif gap_count or counts.get("readFailures") or omissions:
            status = "partial"
        elif observed is None:
            status = "empty"
        elif pending:
            status = "catching-up"
        else:
            status = "complete"
        return {
            "status": status,
            "observedFrom": _iso(int(observed)) if observed is not None else None,
            "lastIngestedAt": _iso(int(last)) if last is not None else None,
            "ingestionLagSeconds": max(0, int(now - int(last))) if last is not None else None,
            "pendingBytes": pending,
            "verifyingBytes": verifying,
            "gaps": gaps,
            "gapCount": gap_count,
            "verifyingSince": _iso(int(since)) if since is not None else None,
            "omissions": omissions,
            "readFailures": counts.get("readFailures", 0),
            "lastReadFailureAt": _iso(max(failed)) if failed else None,
            "truncations": counts.get("truncations", 0),
            "replacements": counts.get("replacements", 0),
            "malformedLines": counts.get("malformedLines", 0),
            "unknownUsageRecords": counts.get("unknownUsageRecords", 0),
            "unknownKinds": unknown_kinds,
            "providersNotCollected": [name for name in allowed if name not in collected],
        }


def read_summary(data_dir: Path | str, start: float, end: float, *, show: Mapping[str, bool] | None,
                 time_zone: str, plan_fee_usd: float | None = None, clock: Callable[[], float] = time.time) -> dict[str, Any]:
    """Same payload as Ledger.summary, read through a reader that never creates, migrates or recovers the file."""
    path = Path(data_dir) / store.DB_NAME
    if not path.is_file():
        raise LedgerUnavailable("ledger database is missing")
    try:
        conn = store.connect_readonly(path)
    except sqlite3.Error as error:
        raise LedgerUnavailable("ledger database could not be opened") from error
    try:
        return Ledger._payload(conn, clock(), start, end, show=show, time_zone=time_zone, plan_fee_usd=plan_fee_usd)
    except sqlite3.Error as error:
        raise LedgerUnavailable("ledger database could not be read") from error
    finally:
        conn.close()


# ---------------------------------------------------------------------- Insights breakdown

BREAKDOWN_SCHEMA_VERSION = 1
BREAKDOWN_COLUMNS = ("h", "model", "kind", "chat", "past", "requests", "tokOut", "tokNew", "tokRead",
                     "costOut", "costNew", "costRead", "flags", "peak", "thinkTok", "thinkOf", "type", "extra")
JOB_COLUMNS = ("h", "provider", "model", "kind", "chat", "result", "high", "medium", "low",
               "cost", "tokens", "flags", "end")
RUN_COLUMNS = ("h", "provider", "model", "kind", "chat", "type", "cost", "tokens", "flags", "result", "end",
               "tagged")
# Use this far before a range is read, so that a run which began earlier is not counted as new.
RUN_LOOKBACK_SECONDS = 7 * 86_400
BREAK_COLUMNS = ("h", "model", "kind", "chat", "past", "tokens", "cost", "count")
CHAT_CAP = 1000
BREAKDOWN_CACHE_PAGES_KB = 32_000
FLAG_UNPRICED, FLAG_BASE_RATE, FLAG_CACHE_MISSING, FLAG_TTL_UNKNOWN, FLAG_SIZE_UNKNOWN = 1, 2, 4, 8, 16
_JOB_RESULTS = {"done": "ok", "no_material_issues": "ok", "partial": "mid", "changes_needed": "mid",
                "blocked": "bad"}
# A review that asks for changes did its work, so it counts as finished.
_FINISHED = frozenset({"done", "no_material_issues", "changes_needed"})


class BreakdownCache:
    """The thread-level aggregation of one build per range. Names, coverage and health are never cached."""

    def __init__(self) -> None:
        self.build_lock = threading.Lock()
        self._entries: dict[str, tuple[tuple[Any, ...], dict[str, Any]]] = {}

    def get(self, range_name: str, key: tuple[Any, ...], build: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        entry = self._entries.get(range_name)
        if entry is not None and entry[0] == key:
            return entry[1]
        with self.build_lock:
            entry = self._entries.get(range_name)
            if entry is None or entry[0] != key:
                entry = self._entries[range_name] = (key, build())
            return entry[1]


BREAKDOWN_CACHE = BreakdownCache()


def read_breakdown(data_dir: Path | str, range_name: str, start: int, local_start: int, end: float, *,
                   show: Mapping[str, bool] | None, agents: frozenset[str] = frozenset(),
                   previous: tuple[int, int] | None = None, clock: Callable[[], float] = time.time,
                   cache: BreakdownCache | None = None) -> tuple[int, dict[str, Any], dict[str, Any]]:
    """(revision, coverage, aggregation) from one read-only snapshot. The aggregation is shared: don't mutate it."""
    cache = BREAKDOWN_CACHE if cache is None else cache
    path = Path(data_dir) / store.DB_NAME
    if not path.is_file():
        raise LedgerUnavailable("ledger database is missing")
    try:
        conn = store.connect_readonly(path)
    except sqlite3.Error as error:
        raise LedgerUnavailable("ledger database could not be opened") from error
    try:
        conn.execute(f"PRAGMA cache_size=-{BREAKDOWN_CACHE_PAGES_KB}")
        with store.snapshot(conn):
            schema = int(store.meta_value(conn, LEDGER_SCHEMA_VERSION_KEY) or 0)
            if schema != max(store.MIGRATIONS):
                raise LedgerUnavailable("ledger schema is incompatible")
            revision = int(store.meta_value(conn, "revision") or 0)
            coverage = Ledger._coverage(conn, clock(), show)
            shown = tuple(name for name in ledger_model.PROVIDERS if show is None or show.get(name))
            # The hours a clock set back leaves out must not come from the cache.
            last_hour = int(end) // 3600
            key = (str(path), path.stat().st_ino, start, local_start, last_hour, revision, shown,
                   ledger_model.pricing_version(), agents, previous and (previous[0], previous[1] // 3600))
            aggregate = cache.get(range_name, key,
                                  lambda: _breakdown_aggregate(conn, start, int(end), shown, agents, previous))
            before = aggregate["previous"]
            if before is not None:
                # Read after the cache: where reading began can change without a new revision.
                since = [store.meta_value(conn, "observedFrom:" + name) for name in before["used"]]
                # The window's exact end moves within the hour the cache holds.
                aggregate = {**aggregate, "previous": {**before, "start": previous[0], "end": previous[1],
                    "observed": all(value is not None and int(value) <= previous[0] for value in since)}}
            # Also outside the cache: a new source can name an agent's type without a new revision.
            aggregate = {**aggregate, "threads": store.thread_evidence(conn)}
        return revision, coverage, aggregate
    except (sqlite3.Error, OSError) as error:
        raise LedgerUnavailable("ledger database could not be read") from error
    finally:
        conn.close()


def _breakdown_aggregate(conn: sqlite3.Connection, start_hour: int, end_hour: int,
                         shown: tuple[str, ...], agents: frozenset[str],
                         previous: tuple[int, int] | None) -> dict[str, Any]:
    """Thread-level rows, jobs and breaks. Rows: (hour, provider, model, kind, thread, past) ->
    [requests, tokOut, tokNew, tokRead, costOut, costNew, costRead, flags, peak, thinkTok, thinkOf],
    costs in USD or None."""
    overrides = store.load_overrides(conn)
    value_columns = store.VALUE_COLUMNS
    width = len(value_columns)
    # (hour, provider, model, kind, thread, past, tier) -> [requests, *VALUE_COLUMNS, thinkOf, tracked]
    sums: dict[tuple[Any, ...], list[int]] = {}
    peaks: dict[tuple[Any, ...], int] = {}
    # (hour, provider, model, kind, thread, past) -> [tokens, cost in USD or None, requests]
    breaks: dict[tuple[Any, ...], list[Any]] = {}
    tagged = False

    def add_peak(key: tuple[Any, ...], peak: int | None) -> None:
        if key[1] == ledger_model.CLAUDE and peak is not None:
            peaks[key] = max(peak, peaks.get(key, peak))

    def evidenced(provider: str, thread: str, kind: str, rule: str) -> tuple[str, str]:
        override = overrides.get((provider, thread))
        return (override, "override") if override else (kind, rule)

    def add_break(sign: int, fact: Mapping[str, Any], kind: tuple[str, str], past: int) -> None:
        """One request that re-sent old text, priced on its own: that share of its new-input cost."""
        record = {name: value or 0 for name, value in fact["fields"].items()}
        fresh = record["input_total"] - record["cached_read"]
        tokens = max(0, min(fact["break_reload"], fresh))
        parts = ledger_model.price_parts(ledger_model.CLAUDE, fact["model"], fact["price_tier"], record)
        key = (fact["hour"], ledger_model.CLAUDE, fact["model"], kind, fact["thread_id"], past)
        target = breaks.setdefault(key, [0, None if parts is None else 0.0, 0])
        target[0] += sign * tokens
        if parts is not None:
            target[1] += sign * (parts[1] * tokens / fresh if fresh else 0.0)
        target[2] += sign

    for row in store.breakdown_groups(conn, start_hour, end_hour):
        hour, provider, model, tier, kind, thread, past, rule, has_tag = row[:9]
        if provider not in shown:
            continue
        tagged = tagged or bool(has_tag)
        key = (hour, provider, model, evidenced(provider, thread, kind, rule), thread, past, tier)
        values = row[9:-1]
        add_peak(key, row[-1])
        target = sums.get(key)
        if target is None:
            sums[key] = list(values)
        else:
            sums[key] = [old + new for old, new in zip(target, values)]

    if ledger_model.CLAUDE in shown:
        for fact in store.break_facts(conn, start_hour, end_hour):
            kind = evidenced(ledger_model.CLAUDE, fact["thread_id"], fact["kind"], fact["rule"])
            add_break(1, fact, kind, store.past_flag(ledger_model.CLAUDE, fact["prompt_peak"]))

    # (provider, thread, segment_turn) -> hour -> (model, tier, kind pair) -> [requests, *VALUE_COLUMNS, no size]
    untagged: dict[tuple[str, str, str | None], dict[int, dict[tuple[Any, ...], list[int]]]] = {}
    lookback = start_hour - RUN_LOOKBACK_SECONDS

    def add_run(provider: str, thread: str, turn: str | None, hour: int, part: tuple[Any, ...],
                values: list[int]) -> None:
        parts_of = untagged.setdefault((provider, thread, turn), {}).setdefault(hour, {})
        total = parts_of.get(part)
        parts_of[part] = values if total is None else [old + new for old, new in zip(total, values)]

    for row in store.run_totals(conn, lookback, end_hour, shown, agents):
        provider, thread, turn, hour, model, tier, kind, rule = row[:8]
        add_run(provider, thread, turn, hour, (model, tier, evidenced(provider, thread, kind, rule)), list(row[8:]))

    segments = store.segment_totals(conn, start_hour)
    tagged_segments = store.segment_ids(conn)
    for sign, fact in store.staged_changes(conn):
        provider = fact["provider"]
        if provider not in shown:
            continue
        values = store.vector(fact["fields"])
        if fact.get("segment_id") is not None:
            parts_of = segments.setdefault((provider, fact["segment_id"]), {})
            total = parts_of.setdefault((fact["model"], fact["price_tier"]), [0] * (width + 2))
            total[0] += sign
            for index, name in enumerate(value_columns, 1):
                total[index] += sign * values[name]
            total[-1] += sign * (fact.get("prompt_peak") is None)
        if lookback <= fact["hour"] < end_hour and (provider, fact.get("segment_id")) not in tagged_segments:
            pair = evidenced(provider, fact["thread_id"], fact["kind"], fact["rule"])
            add_run(provider, fact["thread_id"], fact.get("segment_turn"), fact["hour"],
                    (fact["model"], fact["price_tier"], pair),
                    [sign, *(sign * values[name] for name in value_columns),
                     sign * (fact.get("prompt_peak") is None)])
        if not start_hour <= fact["hour"] < end_hour:
            continue
        tagged = tagged or (sign > 0 and fact["rule"] == "tag")
        kind = evidenced(provider, fact["thread_id"], fact["kind"], fact["rule"])
        past = store.past_flag(provider, fact.get("prompt_peak"))
        key = (fact["hour"], provider, fact["model"], kind, fact["thread_id"], past, fact["price_tier"])
        target = sums.setdefault(key, [0] * (width + 3))
        target[0] += sign
        for index, name in enumerate(value_columns, 1):
            target[index] += sign * values[name]
        target[width + 1] += sign * (values["output_total"] if fact["fields"].get("reasoning_output") is not None else 0)
        target[width + 2] += sign * (fact.get("break_reload") is not None)
        if sign > 0:
            add_peak(key, fact.get("prompt_peak"))
        if provider == ledger_model.CLAUDE and (fact.get("break_reload") or 0) > 0:
            add_break(sign, fact, kind, past)

    # Each (row key, tier) is priced on its own, then the tiers collapse.
    rows: dict[tuple[Any, ...], list[Any]] = {}
    base_rate: dict[tuple[str, str], bool] = {}

    def price(provider: str, model: str, tier: str, record: Mapping[str, int],
              size_unknown: bool) -> tuple[tuple[float, float, float] | None, int]:
        parts = ledger_model.price_parts(provider, model, tier, record)
        flags = 0
        if parts is None and record["total"] > 0:
            flags |= FLAG_UNPRICED
        lower = base_rate.get((provider, model))
        if lower is None:
            lower = base_rate[(provider, model)] = bool(ledger_model.providers.base_rate_only(provider, model))
        if lower:
            flags |= FLAG_BASE_RATE
        if any(record[store.NULLABLE_COLUMNS[name][1]] for name in ledger_model.COST_NULLABLE_FIELDS[provider]):
            flags |= FLAG_CACHE_MISSING
        if provider == ledger_model.CLAUDE:
            if record["cache_write_unknown"] > 0:
                flags |= FLAG_TTL_UNKNOWN
            if size_unknown:
                flags |= FLAG_SIZE_UNKNOWN
        return parts, flags

    def long_extra(provider: str, model: str, tier: str, record: Mapping[str, int],
                   parts: tuple[float, float, float] | None) -> float | None:
        """What the long-prompt price added to these tokens; a lower bound where sizes or rates are missing."""
        if parts is None:
            return None
        if tier != ledger_model.LONG_CONTEXT_TIER:
            return 0.0
        standard = ledger_model.price_parts(provider, model, ledger_model.STANDARD_TIER, record)
        return max(0.0, sum(parts) - sum(standard)) if standard is not None else None

    claude_requests = tracked = 0
    for key, values in sums.items():
        requests = values[0]
        if not requests:
            continue
        _hour_start, provider, model, _kind, _thread, past, tier = key
        record = dict(zip(value_columns, values[1:]))
        parts, flags = price(provider, model, tier, record, past < 0)
        if provider == ledger_model.CLAUDE:
            claude_requests += requests
            tracked += values[width + 2]
        cached = record["cached_read"]
        _add_breakdown_row(rows, key[:6], (requests, record["output_total"], record["input_total"] - cached, cached,
                                           *(parts or (None, None, None)), flags, peaks.get(key),
                                           record["reasoning_output"], values[width + 1],
                                           long_extra(provider, model, tier, record, parts)))

    def price_run(parts_of: Mapping[tuple[str, str], list[int]]) -> tuple[str | None, float | None, int | None, int]:
        """(model with most tokens, cost, tokens, flags) of {(model, tier): [requests, *values, no size]}."""
        cost, tokens, flags, totals = None, 0, 0, {}
        for (model, tier), values in parts_of.items():
            if not values[0]:
                continue
            record = dict(zip(value_columns, values[1:]))
            parts, part_flags = price(provider_of_run, model, tier, record, values[-1] > 0)
            flags |= part_flags
            tokens += record["total"]
            totals[model] = totals.get(model, 0) + record["total"]
            if parts is not None:
                cost = (cost or 0.0) + sum(parts)
        model = min(totals, key=lambda name: (-totals[name], name)) if totals else None
        return model, cost, tokens if totals else None, flags

    jobs = []
    for (provider, segment_id), segment in store.segment_results(conn, start_hour, end_hour, overrides).items():
        if provider not in shown:
            continue
        provider_of_run = provider
        model, cost, tokens, flags = price_run(segments.get((provider, segment_id), {}))
        result = segment["result"]
        outcome, findings, end = None, (None, None, None), None
        if result is not None:
            outcome, findings = _JOB_RESULTS.get(result[1]), tuple(result[2:])
            end = "finished" if result[1] in _FINISHED else "unfinished"
        jobs.append(((segment["tagEpoch"] // 3600) * 3600, provider, model, segment["kind"], segment["threadId"],
                     outcome, *findings, cost, tokens, flags, end))
    jobs.sort(key=lambda job: tuple("" if value is None else str(value) for value in job))
    runs = []
    for (provider, thread, turn), hours in untagged.items():
        live = {hour: parts_of for hour, parts_of in hours.items() if sum(v[0] for v in parts_of.values()) > 0}
        if not live or min(live) < start_hour:
            continue
        by_model: dict[tuple[str, str], list[int]] = {}
        pairs: dict[tuple[str, str], int] = {}
        for parts_of in live.values():
            for (model, tier, pair), values in parts_of.items():
                total = by_model.get((model, tier))
                by_model[(model, tier)] = values if total is None else [a + b for a, b in zip(total, values)]
                pairs[pair] = pairs.get(pair, 0) + values[1 + value_columns.index("total")]
        provider_of_run = provider
        model, cost, tokens, flags = price_run(by_model)
        runs.append((min(live), provider, thread, turn is not None, model, cost, tokens, flags, pairs))
    before = None
    if previous is not None:
        prev_start, prev_end = previous
        # Through the hour the end falls in, even on its first second, so the cache key names these hours.
        after = prev_end + 1
        # (provider, model, tier) -> [requests, *VALUE_COLUMNS]
        window: dict[tuple[str, str, str], list[int]] = {}
        days: dict[int, int] = {}  # hour -> requests
        unsized = 0  # Claude requests with no prompt size, which the hourly rollups don't keep
        if ledger_model.CLAUDE in shown:
            unsized = conn.execute("SELECT COUNT(*) FROM facts WHERE hour >= ? AND hour < ? AND provider = ? "
                                   "AND prompt_peak IS NULL", (prev_start, after, ledger_model.CLAUDE)).fetchone()[0]

        def add_window(hour: int, key: tuple[str, str, str], values: list[int]) -> None:
            if key[0] in shown:
                total = window.get(key)
                window[key] = values if total is None else [a + b for a, b in zip(total, values)]
                days[hour] = days.get(hour, 0) + values[0]

        for row in store.window_totals(conn, prev_start, after):
            add_window(row[0], (row[1], row[2], row[3]), list(row[4:]))
        for sign, fact in store.staged_changes(conn):
            if prev_start <= fact["hour"] < after:
                values = store.vector(fact["fields"])
                add_window(fact["hour"], (fact["provider"], fact["model"], fact["price_tier"]),
                           [sign, *(sign * values[name] for name in value_columns)])
                if fact["provider"] == ledger_model.CLAUDE in shown:
                    unsized += sign * (fact.get("prompt_peak") is None)
        by_provider: dict[str, list[Any]] = {}  # provider -> [tokens, cost or None, flags]
        for (provider, model, tier), values in sorted(window.items()):
            if not values[0]:
                continue
            record = dict(zip(value_columns, values[1:]))
            parts, flags = price(provider, model, tier, record, provider == ledger_model.CLAUDE and unsized > 0)
            total = by_provider.setdefault(provider, [0, None, 0])
            total[0] += record["total"]
            total[2] |= flags
            if parts is not None:
                total[1] = (total[1] or 0.0) + sum(parts)
        used = set(by_provider) | {key[1] for key, values in sums.items() if values[0]}
        before = {"start": prev_start, "end": prev_end, "byProvider": by_provider,
                  "hours": [hour for hour, count in days.items() if count > 0], "used": sorted(used)}
    return {"previous": before, "rows": rows, "jobs": jobs, "runs": runs, "tagged": tagged or bool(jobs),
            "breaks": {key: value for key, value in breaks.items() if value[2]},
            "tracked": tracked, "requests": claude_requests}


def _add_breakdown_row(rows: dict[tuple[Any, ...], list[Any]], key: tuple[Any, ...], values: tuple[Any, ...]) -> None:
    target = rows.get(key)
    if target is None:
        rows[key] = list(values)
        return
    for index in (0, 1, 2, 3, 9, 10):
        target[index] += values[index]
    for index in (4, 5, 6, 11):
        # A row key has one model, so its parts are all priced or all unpriced.
        if target[index] is not None:
            target[index] += values[index]
    target[7] |= values[7]
    if values[8] is not None:
        target[8] = values[8] if target[8] is None else max(target[8], values[8])


def _chat_of(names: Mapping[str, Any], provider: str, thread: str) -> tuple[str, str | None]:
    """(provider, root thread id), or (provider, None) for a subagent whose chat can't be found."""
    maps = names.get(provider) or {}
    root = (maps.get("roots") or {}).get(thread)
    if root is None:
        unresolved = (thread.startswith("agent-") if provider == ledger_model.CLAUDE
                      else thread in (maps.get("agents") or {}))
        root = None if unresolved else thread
    return provider, root


def _agent_table(rows: Mapping[tuple[Any, ...], Any], start: int,
                 chat_key: Callable[[str, str], tuple[str, str | None]],
                 chat_index: Mapping[tuple[str, str | None], int], model_index: Mapping[tuple[str, str], int],
                 kind_index: Mapping[str, int],
                 type_of: Callable[[str, str], int]) -> list[list[Any]]:
    """[agent, chat, model, kind, hours, type] per thread, so a client can count distinct agents in a selection.

    `agent` is a number for this response only. It is assigned by sorting what each thread did, never
    its id, and threads that did the same things are interchangeable.
    """
    threads: dict[tuple[str, str], dict[tuple[int, int, int], set[int]]] = {}
    for hour, provider, model, kind, thread, _past in rows:
        place = (chat_index.get(chat_key(provider, thread), 0), model_index[(provider, model)], kind_index[kind])
        threads.setdefault((provider, thread), {}).setdefault(place, set()).add((hour - start) // 3600)
    agents = sorted((sorted((*place, sorted(hours)) for place, hours in places.items()), type_of(*thread))
                    for thread, places in threads.items())
    return [[ordinal, *entry, kind] for ordinal, (entries, kind) in enumerate(agents) for entry in entries]


# Payload kinds no tag can write (a tag word is [a-z]+): the user's own chats, and agent work nobody labelled.
KIND_OWN, KIND_NONE = "~own", "~none"


_NO_EVIDENCE = (False, False, False, None)


def _is_agent(evidence: Mapping[tuple[str, str], tuple[Any, ...]], names: Mapping[str, Any],
              provider: str, thread: str) -> bool:
    """The one subagent test, for labels, types and runs."""
    if evidence.get((provider, thread), _NO_EVIDENCE)[0]:
        return True
    if provider == ledger_model.CLAUDE:
        return thread.startswith("agent-")
    return thread in ((names.get(provider) or {}).get("agents") or {})


def _label(evidence: Mapping[tuple[str, str], tuple[Any, ...]], names: Mapping[str, Any],
           provider: str, thread: str, pair: tuple[str, str]) -> str:
    """The shown kind, from evidence only: a guessed kind is never shown."""
    kind, rule = pair
    _sub, interactive, review, _type = evidence.get((provider, thread), _NO_EVIDENCE)
    if rule in ("override", "tag"):
        return kind
    if rule == "exec-review" or review:
        return "review"
    if _is_agent(evidence, names, provider, thread):
        return KIND_NONE
    if provider == ledger_model.CLAUDE:
        return KIND_OWN
    return KIND_OWN if interactive or rule == "top-level-interactive" else KIND_NONE


def _labelled(entries: Mapping[tuple[Any, ...], list[Any]], evidence: Mapping[tuple[str, str], Any],
              names: Mapping[str, Any], add: Callable[[dict, tuple[Any, ...], tuple[Any, ...]], None]) -> dict:
    """Entries keyed (hour, provider, model, (kind, rule), thread, past), merged under their shown kinds."""
    result: dict[tuple[Any, ...], list[Any]] = {}
    for (hour, provider, model, pair, thread, past), values in entries.items():
        kind = _label(evidence, names, provider, thread, pair)
        add(result, (hour, provider, model, kind, thread, past), tuple(values))
    return result


def _add_break_row(rows: dict[tuple[Any, ...], list[Any]], key: tuple[Any, ...], values: tuple[Any, ...]) -> None:
    target = rows.get(key)
    if target is None:
        rows[key] = list(values)
        return
    target[0] += values[0]
    if values[1] is not None:
        target[1] += values[1]
    target[2] += values[2]


def assemble_breakdown(aggregate: Mapping[str, Any], names: Mapping[str, Any], start: int) -> dict[str, Any]:
    """The response's tables: threads rolled up to their chats, with titles from the live name maps."""
    chat_of: dict[tuple[str, str], tuple[str, str | None]] = {}
    evidence = aggregate["threads"]
    labelled = _labelled(aggregate["rows"], evidence, names, _add_breakdown_row)
    labelled_breaks = _labelled(aggregate["breaks"], evidence, names, _add_break_row)
    interactive = {(key[1], key[4]) for key in aggregate["rows"] if key[3][1] == "top-level-interactive"}

    def agent_type(provider: str, thread: str) -> tuple[str, str | None, bool]:
        """(provider, type name or None, main). A Codex exec session is neither a chat nor a subagent."""
        _sub, is_interactive, _review, name = evidence.get((provider, thread), _NO_EVIDENCE)
        if _is_agent(evidence, names, provider, thread):
            return provider, name, False
        if provider == ledger_model.CODEX and not (is_interactive or (provider, thread) in interactive):
            return provider, "Codex exec", False
        return provider, None, True

    def kind_of_run(provider: str, thread: str, pairs: Mapping[tuple[str, str], int]) -> str:
        totals: dict[str, int] = {}
        for pair, tokens in pairs.items():
            kind = _label(evidence, names, provider, thread, pair)
            totals[kind] = totals.get(kind, 0) + tokens
        order = ledger_classify.KINDS
        return min(totals, key=lambda kind: (-totals[kind], order.index(kind) if kind in order else len(order), kind))

    # (hour, provider, model, kind, thread, result, cost, tokens, flags, end, tagged)
    runs = [(hour, provider, model, kind, thread, result, cost, tokens, flags, end, True)
            for hour, provider, model, kind, thread, result, _high, _medium, _low, cost, tokens, flags, end
            in aggregate["jobs"] if tokens is not None and _is_agent(evidence, names, provider, thread)]
    runs += [(hour, provider, model, kind_of_run(provider, thread, pairs), thread, None, cost, tokens, flags, None,
              tagged)
             for hour, provider, thread, tagged, model, cost, tokens, flags, pairs in aggregate["runs"]
             if _is_agent(evidence, names, provider, thread)]

    def chat_key(provider: str, thread: str) -> tuple[str, str | None]:
        found = chat_of.get((provider, thread))
        if found is None:
            found = chat_of[(provider, thread)] = _chat_of(names, provider, thread)
        return found

    weight: dict[tuple[str, str | None], list[float]] = {}
    for (_hour_start, provider, _model, _kind, thread, _past), values in labelled.items():
        totals = weight.setdefault(chat_key(provider, thread), [0.0, 0])
        totals[0] += sum(value or 0 for value in values[4:7])
        totals[1] += values[1] + values[2] + values[3]
    for job in (*aggregate["jobs"], *runs):
        weight.setdefault(chat_key(job[1], job[4]), [0.0, 0])

    def rank(index: int) -> list[tuple[str, str | None]]:
        return sorted(weight, key=lambda key: (-weight[key][index], -weight[key][1 - index], key[0], key[1] or ""))

    by_cost = rank(0)
    listed = by_cost
    if len(by_cost) > CHAT_CAP:
        keep = set(by_cost[:CHAT_CAP]) | set(rank(1)[:CHAT_CAP])
        listed = [key for key in by_cost if key in keep]
    chats: list[dict[str, Any]] = [{"id": None, "provider": None, "title": None, "group": "other"}]
    chat_index: dict[tuple[str, str | None], int] = {}
    for provider, root in listed:
        chat_index[(provider, root)] = len(chats)
        title = None if root is None else ((names.get(provider) or {}).get("titles") or {}).get(root)
        chats.append({"id": root, "provider": provider, "title": title,
                      "group": "agents" if root is None else None})

    models = sorted({(key[1], key[2]) for key in labelled}
                    | {(job[1], job[2]) for job in (*aggregate["jobs"], *runs) if job[2] is not None})
    kinds = sorted({key[3] for key in labelled} | {job[3] for job in (*aggregate["jobs"], *runs)})
    model_index = {value: index for index, value in enumerate(models)}
    kind_index = {value: index for index, value in enumerate(kinds)}
    types = sorted({agent_type(key[1], key[4]) for key in labelled} | {agent_type(run[1], run[4]) for run in runs},
                   key=lambda value: (not value[2], value[0], value[1] or ""))
    type_index = {value: index for index, value in enumerate(types)}

    def type_of(provider: str, thread: str) -> int:
        return type_index[agent_type(provider, thread)]

    rows: dict[tuple[Any, ...], list[Any]] = {}
    for (hour, provider, model, kind, thread, past), values in labelled.items():
        key = ((hour - start) // 3600, model_index[(provider, model)], kind_index[kind],
               chat_index.get(chat_key(provider, thread), 0), past, type_of(provider, thread))
        if chat_key(provider, thread)[1] != thread:
            values = [*values[:8], None, *values[9:]]  # a subagent's chat size is not its chat's
        _add_breakdown_row(rows, key, tuple(values))

    breaks: dict[tuple[Any, ...], list[Any]] = {}
    for (hour, provider, model, kind, thread, past), (tokens, cost, count) in labelled_breaks.items():
        key = ((hour - start) // 3600, model_index[(provider, model)], kind_index[kind],
               chat_index.get(chat_key(provider, thread), 0), past)
        target = breaks.setdefault(key, [0, None if cost is None else 0.0, 0])
        target[0] += tokens
        if cost is not None:
            target[1] += cost
        target[2] += count

    def micro(value: float | None) -> int | None:
        return None if value is None else round(value * 1_000_000)

    return {
        "previous": None,
        "agents": _agent_table(labelled, start, chat_key, chat_index, model_index, kind_index, type_of),
        "agentTypes": [list(value) for value in types],
        "runs": {"columns": list(RUN_COLUMNS), "rows": sorted(
            ([(hour - start) // 3600, provider, model_index[(provider, model)], kind_index[kind],
              chat_index.get(chat_key(provider, thread), 0), type_of(provider, thread), micro(cost), tokens, flags,
              result, end, tagged]
             for hour, provider, model, kind, thread, result, cost, tokens, flags, end, tagged in runs),
            # By content, so the order says nothing about thread ids.
            key=lambda row: tuple("" if value is None else str(value) for value in row))},
        "tagged": aggregate["tagged"],
        "models": [list(value) for value in models],
        "kinds": kinds,
        "chats": chats,
        "columns": list(BREAKDOWN_COLUMNS),
        "rows": [[*key[:5], *values[:4], *map(micro, values[4:7]), *values[7:11], key[5],
                  micro(values[11])]
                 for key, values in sorted(rows.items())],
        "jobColumns": list(JOB_COLUMNS),
        "jobs": [[(hour - start) // 3600, provider,
                  None if model is None else model_index[(provider, model)], kind_index[kind],
                  chat_index.get(chat_key(provider, thread), 0), result, high, medium, low,
                  micro(cost), tokens, flags, end]
                 for hour, provider, model, kind, thread, result, high, medium, low, cost, tokens, flags, end
                 in aggregate["jobs"]],
        "breaks": {"columns": list(BREAK_COLUMNS),
                   "rows": [[*key, tokens, micro(cost), count] for key, (tokens, cost, count) in sorted(breaks.items())],
                   "tracked": aggregate["tracked"], "requests": aggregate["requests"]},
    }
