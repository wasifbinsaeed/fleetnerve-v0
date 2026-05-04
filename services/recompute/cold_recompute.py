"""Cold Recompute Engine (ADR-001).

Runs once per successful ingestion. Loads the freshly-written Parquet
dataset through DuckDB, validates its shape, builds lightweight
pre-aggregations (counts, groupings — no KPIs), and registers a snapshot
row so downstream analytics can reuse the result without recomputing the
base aggregates.

ADR-001 contract:
    - Triggered by cold ingest only. Filter changes are hot-recompute
      (DuckDB query over the existing snapshot), handled elsewhere.
    - No KPI calculations. MTBF / MTTR / Availability / Lambda are
      computed in services.analytics, not here.
    - Snapshot key is `dataset_version` (per ADR-004 versioning).
    - Eviction is the caller's concern (last-5 retention rule, spec
      §1.9.1); this module never deletes datasets or snapshot rows.

Dataset layout consumed: the ADR-002 Hive layout produced by
services.ingestion.parquet_writer:

    <parquet_root>/<entity>/dataset_version=<v>/year=<YYYY>/month=<MM>/*.parquet

Reference entities (asset, failure_code, pm_schedule) are not time-
partitioned, so their layout is:

    <parquet_root>/<entity>/dataset_version=<v>/*.parquet

Both shapes are read via a single recursive glob.
"""

from __future__ import annotations

import json
import logging
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional, Protocol, Union

import duckdb

from schemas.canonical_v1 import (
    Asset,
    FailureCode,
    FracasRecord,
    PMSchedule,
    SCHEMA_VERSION,
    SystemMapping,
    WorkOrder,
)

logger = logging.getLogger(__name__)


_ENTITY_MODELS = {
    "work_order": WorkOrder,
    "fracas": FracasRecord,
    "asset": Asset,
    "failure_code": FailureCode,
    "pm_schedule": PMSchedule,
    "system_mapping": SystemMapping,
}


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class RecomputeError(RuntimeError):
    """Base class for cold-recompute failures."""


class EmptyDatasetError(RecomputeError):
    """Raised when the target dataset has zero rows or no Parquet files."""


class MissingColumnsError(RecomputeError):
    """Raised when one or more canonical required columns are absent."""


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------


@dataclass
class StepTiming:
    name: str
    duration_ms: int


@dataclass
class SnapshotRecord:
    """Metadata row written to PostgreSQL once recompute completes.

    Mirrors the ``analytics_snapshots`` table created by
    :class:`PostgresSnapshotRegistry`.
    """

    dataset_version: str
    entity: str
    schema_version: str
    formula_version: Optional[str]
    ingestion_timestamp: datetime
    started_at: datetime
    row_count: int = 0
    status: str = "FAILED"  # READY | FAILED
    completed_at: Optional[datetime] = None
    duration_ms: Optional[int] = None
    error: Optional[str] = None
    aggregates: dict = field(default_factory=dict)
    step_timings: list = field(default_factory=list)


# ---------------------------------------------------------------------------
# Registries
# ---------------------------------------------------------------------------


class SnapshotRegistry(Protocol):
    """Persistence boundary. Any backing store that can record snapshots."""

    def register(self, record: SnapshotRecord) -> None:
        ...


class InMemorySnapshotRegistry:
    """Process-local registry. Useful for tests and local dry runs."""

    def __init__(self) -> None:
        self.records: list = []

    def register(self, record: SnapshotRecord) -> None:
        self.records.append(record)


class PostgresSnapshotRegistry:
    """Postgres-backed registry. Caller supplies an open psycopg connection.

    The connection is owned by the caller — this class never opens, closes,
    or commits transactional state outside the bounds of the register call.
    """

    DDL = """
    CREATE TABLE IF NOT EXISTS analytics_snapshots (
        dataset_version     TEXT PRIMARY KEY,
        entity              TEXT NOT NULL,
        schema_version      TEXT NOT NULL,
        formula_version     TEXT,
        ingestion_timestamp TIMESTAMPTZ NOT NULL,
        started_at          TIMESTAMPTZ NOT NULL,
        completed_at        TIMESTAMPTZ,
        row_count           BIGINT NOT NULL DEFAULT 0,
        status              TEXT NOT NULL CHECK (status IN ('READY','FAILED')),
        duration_ms         BIGINT,
        error               TEXT,
        aggregates          JSONB,
        step_timings        JSONB
    )
    """

    UPSERT = """
    INSERT INTO analytics_snapshots (
        dataset_version, entity, schema_version, formula_version,
        ingestion_timestamp, started_at, completed_at, row_count, status,
        duration_ms, error, aggregates, step_timings
    ) VALUES (
        %(dataset_version)s, %(entity)s, %(schema_version)s,
        %(formula_version)s, %(ingestion_timestamp)s, %(started_at)s,
        %(completed_at)s, %(row_count)s, %(status)s, %(duration_ms)s,
        %(error)s, %(aggregates)s::jsonb, %(step_timings)s::jsonb
    )
    ON CONFLICT (dataset_version) DO UPDATE SET
        entity              = EXCLUDED.entity,
        schema_version      = EXCLUDED.schema_version,
        formula_version     = EXCLUDED.formula_version,
        ingestion_timestamp = EXCLUDED.ingestion_timestamp,
        started_at          = EXCLUDED.started_at,
        completed_at        = EXCLUDED.completed_at,
        row_count           = EXCLUDED.row_count,
        status              = EXCLUDED.status,
        duration_ms         = EXCLUDED.duration_ms,
        error               = EXCLUDED.error,
        aggregates          = EXCLUDED.aggregates,
        step_timings        = EXCLUDED.step_timings
    """

    def __init__(self, connection: Any, *, ensure_schema: bool = True) -> None:
        self._conn = connection
        if ensure_schema:
            with self._conn.cursor() as cur:
                cur.execute(self.DDL)
            self._conn.commit()

    def register(self, record: SnapshotRecord) -> None:
        params = {
            "dataset_version": record.dataset_version,
            "entity": record.entity,
            "schema_version": record.schema_version,
            "formula_version": record.formula_version,
            "ingestion_timestamp": record.ingestion_timestamp,
            "started_at": record.started_at,
            "completed_at": record.completed_at,
            "row_count": record.row_count,
            "status": record.status,
            "duration_ms": record.duration_ms,
            "error": record.error,
            "aggregates": json.dumps(record.aggregates, default=_json_default),
            "step_timings": json.dumps(
                [asdict(t) for t in record.step_timings], default=_json_default
            ),
        }
        with self._conn.cursor() as cur:
            cur.execute(self.UPSERT, params)
        self._conn.commit()


def _json_default(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Path):
        return str(value)
    raise TypeError(
        f"Object of type {type(value).__name__} is not JSON serializable"
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


@contextmanager
def _step(
    name: str,
    timings: list,
    dataset_version: str,
    entity: str,
) -> Iterator[None]:
    """Time a recompute step and emit a structured JSON log line.

    Log payload shape (one JSON object per step):
        {"event": "cold_recompute_step",
         "dataset_version": "...",
         "entity": "...",
         "step": "...",
         "duration_ms": <int>}
    """

    t0 = time.perf_counter()
    try:
        yield
    finally:
        elapsed = int((time.perf_counter() - t0) * 1000)
        timings.append(StepTiming(name=name, duration_ms=elapsed))
        logger.info(
            json.dumps(
                {
                    "event": "cold_recompute_step",
                    "dataset_version": dataset_version,
                    "entity": entity,
                    "step": name,
                    "duration_ms": elapsed,
                }
            )
        )


def _required_columns(entity: str) -> list:
    model = _ENTITY_MODELS[entity]
    return [
        name
        for name, info in model.model_fields.items()
        if info.is_required()
    ]


def _dataset_dir(parquet_root: Path, entity: str, dataset_version: str) -> Path:
    return parquet_root / entity / f"dataset_version={dataset_version}"


def _has_parquet_files(base: Path) -> bool:
    if not base.exists():
        return False
    for _ in base.rglob("*.parquet"):
        return True
    return False


def _aggregate_work_order(conn, timings: list, dv: str, entity: str) -> dict:
    out: dict = {}
    with _step("agg_by_worktype", timings, dv, entity):
        out["by_worktype"] = {
            row[0]: int(row[1])
            for row in conn.execute(
                "SELECT worktype, COUNT(*) FROM ds "
                "GROUP BY worktype ORDER BY worktype"
            ).fetchall()
        }
    with _step("agg_by_status", timings, dv, entity):
        out["by_status"] = {
            row[0]: int(row[1])
            for row in conn.execute(
                "SELECT status, COUNT(*) FROM ds "
                "GROUP BY status ORDER BY status"
            ).fetchall()
        }
    with _step("agg_by_month", timings, dv, entity):
        out["by_month"] = [
            {"year": int(y), "month": int(m), "count": int(c)}
            for (y, m, c) in conn.execute(
                """
                SELECT
                    CAST(strftime(report_date, '%Y') AS INTEGER) AS y,
                    CAST(strftime(report_date, '%m') AS INTEGER) AS m,
                    COUNT(*) AS c
                FROM ds
                GROUP BY y, m
                ORDER BY y, m
                """
            ).fetchall()
        ]
    with _step("agg_top_assets", timings, dv, entity):
        out["top_assets"] = [
            {"asset_tag": tag, "count": int(c)}
            for (tag, c) in conn.execute(
                """
                SELECT asset_tag, COUNT(*) AS c
                FROM ds
                GROUP BY asset_tag
                ORDER BY c DESC, asset_tag
                LIMIT 50
                """
            ).fetchall()
        ]
    return out


def _aggregate_fracas(conn, timings: list, dv: str, entity: str) -> dict:
    out: dict = {}
    with _step("agg_distinct_wonums", timings, dv, entity):
        out["distinct_wonums"] = int(
            conn.execute("SELECT COUNT(DISTINCT wonum) FROM ds").fetchone()[0]
        )
    with _step("agg_rows_with_item", timings, dv, entity):
        out["rows_with_item"] = int(
            conn.execute(
                "SELECT COUNT(*) FROM ds WHERE item_num IS NOT NULL"
            ).fetchone()[0]
        )
    return out


def _aggregate_asset(conn, timings: list, dv: str, entity: str) -> dict:
    out: dict = {}
    with _step("agg_by_system", timings, dv, entity):
        out["by_system"] = {
            row[0]: int(row[1])
            for row in conn.execute(
                "SELECT system, COUNT(*) FROM ds "
                "GROUP BY system ORDER BY system"
            ).fetchall()
        }
    with _step("agg_by_class", timings, dv, entity):
        out["by_asset_class"] = {
            row[0]: int(row[1])
            for row in conn.execute(
                "SELECT asset_class, COUNT(*) FROM ds "
                "GROUP BY asset_class ORDER BY asset_class"
            ).fetchall()
        }
    with _step("agg_rotatables", timings, dv, entity):
        out["rotatable_count"] = int(
            conn.execute(
                "SELECT COUNT(*) FROM ds WHERE is_rotatable"
            ).fetchone()[0]
        )
    return out


_AGGREGATORS = {
    "work_order": _aggregate_work_order,
    "fracas": _aggregate_fracas,
    "asset": _aggregate_asset,
    # failure_code & pm_schedule have no analytical pre-aggregations of value
    # to v0 dashboards; the row_count is sufficient.
}


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def cold_recompute(
    *,
    parquet_root: Union[str, Path],
    dataset_version: str,
    entity: str = "work_order",
    schema_version: str = SCHEMA_VERSION,
    formula_version: Optional[str] = None,
    ingestion_timestamp: Optional[datetime] = None,
    registry: SnapshotRegistry,
    duckdb_threads: Optional[int] = None,
) -> dict:
    """Run cold recompute for a single dataset_version.

    Args:
        parquet_root: root path produced by ParquetWriter.
        dataset_version: target dataset_version (must already be on disk).
        entity: one of work_order / fracas / asset / failure_code /
            pm_schedule. Defaults to work_order.
        schema_version: must match canonical_v1.SCHEMA_VERSION (ADR-004).
        formula_version: independent of schema_version per ADR-004.
        ingestion_timestamp: when the source data was ingested. Defaults to
            "now" if not supplied.
        registry: snapshot registry that records the result.
        duckdb_threads: optional thread cap for DuckDB. None = library default.

    Returns:
        ``{"dataset_version": str, "status": "READY"|"FAILED",
           "row_count": int, "duration_ms": int}``

    Raises:
        EmptyDatasetError, MissingColumnsError on validation failure.
        Other exceptions propagate; in all failure paths a FAILED snapshot
        row is written before the exception escapes.
    """

    if entity not in _ENTITY_MODELS:
        raise ValueError(
            f"Unknown entity {entity!r}. "
            f"Expected one of: {sorted(_ENTITY_MODELS)}"
        )
    if schema_version != SCHEMA_VERSION:
        raise ValueError(
            f"schema_version {schema_version!r} does not match active "
            f"canonical schema {SCHEMA_VERSION!r}"
        )

    parquet_root = Path(parquet_root).resolve()
    started_at = datetime.now(timezone.utc)
    # t_start anchors the duration window and intentionally precedes every
    # other step (path resolution, DuckDB load, validation, aggregation).
    # duration_ms therefore covers the whole recompute, not just queries.
    t_start = time.perf_counter()
    timings: list = []

    record = SnapshotRecord(
        dataset_version=dataset_version,
        entity=entity,
        schema_version=schema_version,
        formula_version=formula_version,
        ingestion_timestamp=ingestion_timestamp or started_at,
        started_at=started_at,
    )

    try:
        with _step("resolve_path", timings, dataset_version, entity):
            base = _dataset_dir(parquet_root, entity, dataset_version)
            if not _has_parquet_files(base):
                raise EmptyDatasetError(
                    f"No parquet files for dataset_version={dataset_version} "
                    f"entity={entity} under {base}"
                )

        glob_pattern = str(base / "**" / "*.parquet")

        with _step("connect_duckdb", timings, dataset_version, entity):
            conn = duckdb.connect(":memory:")
            if duckdb_threads is not None:
                conn.execute(f"SET threads={int(duckdb_threads)}")
            # DuckDB does not accept prepared parameters inside read_parquet,
            # so the glob has to be inlined. Single-quote-escaping defends
            # against unusual paths; dataset_version itself is regex-
            # validated upstream (writer enforces YYYYMMDDHHMMSS_<hash>).
            escaped_glob = glob_pattern.replace("'", "''")
            escaped_dv = dataset_version.replace("'", "''")
            # hive_partitioning=1 surfaces dataset_version/year/month as
            # columns. Pinning dataset_version in the view definition is an
            # ADR-004 guardrail: even if a caller misconstructs the glob,
            # the view physically cannot return rows from another version.
            conn.execute(
                "CREATE VIEW ds AS SELECT * FROM "
                f"read_parquet('{escaped_glob}', hive_partitioning=1) "
                f"WHERE dataset_version = '{escaped_dv}'"
            )

        try:
            with _step("row_count", timings, dataset_version, entity):
                row_count = int(
                    conn.execute("SELECT COUNT(*) FROM ds").fetchone()[0]
                )
                record.row_count = row_count
                if row_count == 0:
                    raise EmptyDatasetError(
                        f"Dataset {dataset_version} (entity={entity}) "
                        f"contains zero rows"
                    )

            with _step("validate_columns", timings, dataset_version, entity):
                described = conn.execute("DESCRIBE ds").fetchall()
                present = {row[0] for row in described}
                missing = [
                    c for c in _required_columns(entity) if c not in present
                ]
                if missing:
                    raise MissingColumnsError(
                        f"Required columns missing from dataset "
                        f"{dataset_version}: {missing}"
                    )

            aggregates: dict = {"row_count": row_count}
            aggregator = _AGGREGATORS.get(entity)
            if aggregator is not None:
                aggregates.update(
                    aggregator(conn, timings, dataset_version, entity)
                )
            record.aggregates = aggregates
            record.status = "READY"

        finally:
            conn.close()

    except Exception as exc:
        record.status = "FAILED"
        record.error = f"{type(exc).__name__}: {exc}"
        record.completed_at = datetime.now(timezone.utc)
        record.duration_ms = int((time.perf_counter() - t_start) * 1000)
        record.step_timings = list(timings)
        logger.error(
            json.dumps(
                {
                    "event": "cold_recompute_failed",
                    "dataset_version": dataset_version,
                    "entity": entity,
                    "duration_ms": record.duration_ms,
                    "error": record.error,
                }
            )
        )
        registry.register(record)
        raise

    record.completed_at = datetime.now(timezone.utc)
    record.duration_ms = int((time.perf_counter() - t_start) * 1000)
    record.step_timings = list(timings)
    registry.register(record)

    logger.info(
        json.dumps(
            {
                "event": "cold_recompute_complete",
                "dataset_version": dataset_version,
                "entity": entity,
                "row_count": record.row_count,
                "duration_ms": record.duration_ms,
                "status": record.status,
            }
        )
    )

    return {
        "dataset_version": dataset_version,
        "status": record.status,
        "row_count": record.row_count,
        "duration_ms": record.duration_ms,
    }
