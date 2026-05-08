"""Analytics Query Service.

The single DuckDB entry point in the system (ADR-003). All KPIs and
aggregations flow through here so:

    - Formula definitions live in one place. No drift across features.
    - Every result is co-located with a calculation trace conforming to
      EP-05-US-001 / spec §11.2.
    - SQL injection is impossible: every user-supplied value crosses
      the boundary as a Pydantic-validated bind parameter.

ADR-003 contract:
    - Pydantic v2 input + output models. No loose dicts at the boundary.
    - Each public query function returns ``(result, trace)``.
    - Trace emission happens INSIDE the query function — only this layer
      knows what was filtered out by the SQL.

ADR-004 contract:
    - The schema_version of every requested dataset is checked against the
      active canonical schema before any query runs.
    - Cross-schema queries are rejected up front.

Formulas: spec §2.1 (MTBF), §2.2 (MTTR repair/downtime), §2.3 (Availability),
§2.4 (Lambda). Implemented verbatim — no approximations.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import uuid
from datetime import date, datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Optional, Tuple, Union

import duckdb
import pyarrow.parquet as pq
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from schemas.canonical_v1 import SCHEMA_VERSION

logger = logging.getLogger(__name__)


_DATASET_VERSION_RE = re.compile(r"^\d{14}_[0-9a-f]{8}$")
_VIEW_NAME_RE = re.compile(r"^[A-Za-z0-9_]+$")

_TIME_PARTITIONED = frozenset({"work_order", "fracas"})

# OR-009: cancellation set is configurable, NOT hardcoded. Default values
# cover the three spellings observed in Maximo exports. Operators add new
# spellings via AnalyticsQueryService(cancellation_set=...) without
# changing code.
_DEFAULT_CANCELLATION_SET: tuple = ("CAN", "CANCEL", "CANCELLED")

# Statuses that count toward MTTR aggregates (OR-005).
_MTTR_STATUS_SET: tuple = ("COMP", "CLOSE")


def _cancellation_set_version(values: tuple) -> str:
    """Stable, deterministic id for a cancellation set. Changes whenever
    the set changes, so traces tied to formula_version v1 cannot be
    silently re-interpreted under a different cancellation policy.
    """

    import hashlib

    canonical = ",".join(sorted({v.upper() for v in values}))
    return "cs-" + hashlib.sha256(canonical.encode()).hexdigest()[:8]

# Default per-query wall-clock cap (seconds). Aligns conservatively with
# spec §8.7 NFRs: panel drill-down < 2s, dashboard load < 3s, full RAMS
# recompute < 60s. Single-query budget set to 30s; an individual query
# overrunning this is treated as a runaway and aborted via DuckDB's
# connection-level interrupt(). The guard is enforced Python-side because
# DuckDB 1.5.x does not expose a per-statement timeout setting.
_DEFAULT_STATEMENT_TIMEOUT_SECONDS = 30.0


class QueryTimeoutError(RuntimeError):
    """Raised when a DuckDB query exceeds the configured wall-clock cap."""

# Output rounding precision per unit. Spec §2.3 mandates 2dp for the
# availability percentage; the other choices keep numbers stable across
# environments while preserving enough resolution for downstream display.
_DECIMALS = {
    "hours": 2,
    "ratio": 6,
    "failures_per_million_hours": 2,
    "delay_hours_total": 2,
    "coverage_pct": 2,
}


def _round(value: Optional[float], decimals: int) -> Optional[float]:
    """Round a float to a fixed number of decimal places, preserving None.

    Centralised so the same value is rounded identically wherever it
    appears (result + trace + logs), avoiding drift between view and audit.
    """

    if value is None:
        return None
    return round(float(value), decimals)


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class ConfidenceState(str, Enum):
    """spec §9.3 / §2.1 / §2.2."""

    RELIABLE = "reliable"
    PARTIAL = "partial"
    UNAVAILABLE = "unavailable"


class MTTRMode(str, Enum):
    """spec §2.2 user-selectable mode."""

    REPAIR = "repair"
    DOWNTIME = "downtime"


class ScopeLevel(str, Enum):
    FLEET = "fleet"
    SYSTEM = "system"
    SUBSYSTEM = "subsystem"
    ASSET = "asset"


class ExclusionReason(str, Enum):
    """Canonical exclusion reason catalogue per spec §11.3."""

    EXCL_DUPLICATE_WONUM = "EXCL_DUPLICATE_WONUM"
    EXCL_OUTSIDE_PERIOD = "EXCL_OUTSIDE_PERIOD"
    EXCL_WRONG_WORKTYPE = "EXCL_WRONG_WORKTYPE"
    EXCL_INVALID_STATUS = "EXCL_INVALID_STATUS"
    EXCL_MISSING_TIMESTAMPS = "EXCL_MISSING_TIMESTAMPS"
    EXCL_NEGATIVE_DURATION = "EXCL_NEGATIVE_DURATION"
    EXCL_ZERO_DURATION = "EXCL_ZERO_DURATION"
    EXCL_ORPHANED_ASSET = "EXCL_ORPHANED_ASSET"
    EXCL_FUTURE_DATE = "EXCL_FUTURE_DATE"
    EXCL_PRE_INSTALL_DATE = "EXCL_PRE_INSTALL_DATE"
    EXCL_UPLOAD_REJECTED = "EXCL_UPLOAD_REJECTED"
    EXCL_MANUAL = "EXCL_MANUAL"


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class AnalyticsError(RuntimeError):
    """Base class for analytics-layer failures."""


class DatasetNotFoundError(AnalyticsError):
    """The requested (entity, dataset_version) does not exist on disk."""


class SchemaVersionMismatchError(AnalyticsError):
    """The on-disk dataset was written under a different schema_version
    (rejected per ADR-004 cross-version policy)."""


# ---------------------------------------------------------------------------
# Filters (Pydantic v2)
# ---------------------------------------------------------------------------


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Period(_Strict):
    """Half-open window ``[start, end)``. Both bounds are UTC."""

    start: datetime
    end: datetime

    @model_validator(mode="after")
    def _ordered(self) -> "Period":
        if self.start >= self.end:
            raise ValueError(
                f"period start {self.start.isoformat()} must precede end "
                f"{self.end.isoformat()}"
            )
        return self


class Scope(_Strict):
    """Aggregation level + identifiers. Combines asset-hierarchy filters
    with two WO-side filters: ``line`` (OR-006) and ``station_code``
    (OR-003). The latter two are orthogonal to ``level`` and may be
    combined with any aggregation level.
    """

    level: ScopeLevel = ScopeLevel.FLEET
    system: Optional[str] = None
    subsystem: Optional[str] = None
    asset_tag: Optional[str] = None
    # OR-006: line read from WO.cc_line; data-driven, accepts any value
    # without code change.
    line: Optional[str] = None
    # OR-003: station_code = LEFT(LOCATION, 3) derived at query time;
    # raw LOCATION never mutated.
    station_code: Optional[str] = None

    @model_validator(mode="after")
    def _consistent(self) -> "Scope":
        if self.level == ScopeLevel.SYSTEM and not self.system:
            raise ValueError("scope level=system requires `system`")
        if self.level == ScopeLevel.SUBSYSTEM and not (
            self.system and self.subsystem
        ):
            raise ValueError(
                "scope level=subsystem requires `system` and `subsystem`"
            )
        if self.level == ScopeLevel.ASSET and not self.asset_tag:
            raise ValueError("scope level=asset requires `asset_tag`")
        if self.station_code is not None and len(self.station_code) != 3:
            raise ValueError(
                f"station_code must be exactly 3 characters "
                f"(LEFT(LOCATION, 3) per OR-003); got {self.station_code!r}"
            )
        return self


class KPIFilters(_Strict):
    """Common input shape for analytics queries.

    `dataset_version` (the WO dataset) is passed alongside, not in here, to
    match the ADR-003 example signature: ``func(filters, dataset_version)``.
    """

    period: Period
    scope: Scope = Field(default_factory=Scope)
    asset_dataset_version: str
    mttr_mode: MTTRMode = MTTRMode.REPAIR
    formula_version: str = "formula-v1"

    @field_validator("asset_dataset_version")
    @classmethod
    def _check_dv(cls, v: str) -> str:
        if not _DATASET_VERSION_RE.match(v):
            raise ValueError(
                f"asset_dataset_version {v!r} does not match "
                f"YYYYMMDDHHMMSS_<short_hash>"
            )
        return v


# ---------------------------------------------------------------------------
# Outputs
# ---------------------------------------------------------------------------


class ExclusionCount(_Strict):
    reason: ExclusionReason
    count: int


class Trace(_Strict):
    """Calculation trace per spec §11.2 / EP-05-US-001.

    DEF-002 adds ``cancellation_set_version`` so the policy under which a
    metric was computed (OR-009) is captured alongside dataset_version
    and formula_version for audit reconstruction.

    EP-02-FOUND-003 adds ``line_filter`` (ARCH-DEC-002 §3.2) plus the
    partial-period pair ``window_partial`` / ``window_coverage_pct``
    (ARCH-DEC-001 Decision 3 — Hybrid Option C). Defaults are
    network-wide and full-coverage so existing _build_trace call sites
    populate them implicitly until FOUND-004 lands the actual
    partial-period computation.
    """

    trace_id: str
    metric: str
    value: Optional[float]
    unit: Optional[str]
    confidence: ConfidenceState
    period: Period
    scope: Scope
    variables: dict
    included_records: int
    excluded_records: int
    excluded_by_reason: list
    formula_reference: str
    schema_version: str
    formula_version: str
    wo_dataset_version: str
    asset_dataset_version: str
    cancellation_set_version: str
    # EP-02-FOUND-003: Line + partial-period contract.
    # Flat fields per Contract v0.1 (frozen 2026-05-07 with R3); see
    # PM clarification Q-FOUND-003a/b — no nesting, no reason field,
    # no enum, two-field partial-period.
    line_filter: dict = Field(
        default_factory=lambda: {"L1": True, "L2": True}
    )
    window_partial: bool = False
    window_coverage_pct: int = Field(default=100, ge=0, le=100)
    null_reason: Optional[str] = None
    computed_at: datetime


class MTBFResult(_Strict):
    trace_id: str
    value: Optional[float]
    unit: str = "hours"
    confidence: ConfidenceState
    failure_count: int
    operating_hours: Optional[float]
    null_reason: Optional[str] = None


class MTTRResult(_Strict):
    trace_id: str
    value: Optional[float]
    unit: str = "hours"
    confidence: ConfidenceState
    mode: MTTRMode
    valid_records: int
    total_cm_in_period: int
    coverage_pct: float
    null_reason: Optional[str] = None


class AvailabilityResult(_Strict):
    trace_id: str
    value: Optional[float]
    unit: str = "ratio"
    confidence: ConfidenceState
    mtbf_hours: Optional[float]
    mttr_hours: Optional[float]
    mttr_mode: MTTRMode
    null_reason: Optional[str] = None


class LambdaResult(_Strict):
    trace_id: str
    value: Optional[float]
    unit: str = "failures_per_million_hours"
    confidence: ConfidenceState
    mtbf_hours: Optional[float]
    null_reason: Optional[str] = None


class KPISummary(_Strict):
    mtbf: MTBFResult
    mttr: MTTRResult
    availability: AvailabilityResult
    lambda_: LambdaResult = Field(serialization_alias="lambda")


class ParetoEntry(_Strict):
    system: str
    cm_failure_count: int
    delay_hours: float


class ParetoResult(_Strict):
    trace_id: str
    entries: list


class TrendBucket(_Strict):
    year: int
    month: int
    cm_count: int
    pm_count: int


class TrendResult(_Strict):
    trace_id: str
    buckets: list


# ---------------------------------------------------------------------------
# Helpers (module-private)
# ---------------------------------------------------------------------------


def _months_in_period(period: Period) -> list:
    """Yield (year, month) tuples that intersect a period."""

    cur = date(period.start.year, period.start.month, 1)
    end = date(period.end.year, period.end.month, 1)
    months: list = []
    while cur <= end:
        months.append((cur.year, cur.month))
        if cur.month == 12:
            cur = date(cur.year + 1, 1, 1)
        else:
            cur = date(cur.year, cur.month + 1, 1)
    return months


def _month_fingerprints(period: Period) -> list:
    return [y * 100 + m for (y, m) in _months_in_period(period)]


def _scope_filter_params(scope: Scope) -> tuple:
    """Six-tuple matching three (?, ?) pairs for system/subsystem/asset_tag.

    Each pair is (NULL-or-value, NULL-or-value); the SQL pattern used is
    ``(? IS NULL OR col = ?)`` so a NULL caller value disables the predicate.
    """

    return (
        scope.system, scope.system,
        scope.subsystem, scope.subsystem,
        scope.asset_tag, scope.asset_tag,
    )


def _wo_scope_filter_params(scope: Scope) -> tuple:
    """Four-tuple matching two (?, ?) pairs for WO-side filters: line
    (OR-006, ``cc_line``) and station_code (OR-003, ``LEFT(location, 3)``).

    These are applied in the WO CTE rather than the asset CTE because both
    columns live on the WO record per spec §1.3 / OR-002 (WO is master).
    """

    return (
        scope.line, scope.line,
        scope.station_code, scope.station_code,
    )


def _mtbf_confidence(failures: int, oh: Optional[float]) -> ConfidenceState:
    """spec §2.1 confidence rules."""

    if oh is None or failures == 0:
        return ConfidenceState.UNAVAILABLE
    if failures >= 5:
        return ConfidenceState.RELIABLE
    return ConfidenceState.PARTIAL


def _mttr_confidence(coverage_pct: float, valid: int) -> ConfidenceState:
    """spec §2.2 confidence rules."""

    if coverage_pct < 50.0 or valid == 0:
        return ConfidenceState.UNAVAILABLE
    if coverage_pct >= 80.0 and valid >= 5:
        return ConfidenceState.RELIABLE
    return ConfidenceState.PARTIAL


def _min_confidence(*states: ConfidenceState) -> ConfidenceState:
    """spec §2.3 + §9.3: rollup confidence = minimum across components."""

    order = {
        ConfidenceState.UNAVAILABLE: 0,
        ConfidenceState.PARTIAL: 1,
        ConfidenceState.RELIABLE: 2,
    }
    return min(states, key=lambda s: order[s])


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------


class AnalyticsQueryService:
    """The single DuckDB connection holder for the platform.

    Every public method returns ``(result, trace)``. Inputs must be Pydantic
    models. SQL never concatenates user-supplied values.

    Lifecycle: instantiate once per process (or per request, for stateless
    services). ``close()`` releases the underlying DuckDB connection.
    """

    _FORMULA_REFS = {
        "MTBF": (
            "EN 50126-1:2017 §5.4 (mean operating time between failures); "
            "FleetNerve spec §2.1"
        ),
        "MTTR_REPAIR": (
            "EN 50126-1:2017 §5.5 (mean repair time, repair-time formulation); "
            "FleetNerve spec §2.2"
        ),
        "MTTR_DOWNTIME": (
            "EN 50126-1:2017 §5.5 (mean repair time, downtime formulation); "
            "FleetNerve spec §2.2"
        ),
        "AVAILABILITY": (
            "EN 50126-1:2017 §5.6 inherent availability "
            "A_i = MTBF / (MTBF + MTTR); FleetNerve spec §2.3"
        ),
        "LAMBDA": (
            "Failure rate λ = 1 / MTBF (per 10⁶ operating hours); "
            "FleetNerve spec §2.4"
        ),
        "PARETO_BY_SYSTEM": (
            "FleetNerve spec §6.2 (Top 5 failure-driving systems) and "
            "§4.2 (Top Failing Assets ranking pattern)"
        ),
        "TREND_BY_MONTH": (
            "FleetNerve spec §5.1 (12-month trend chart, CM/PM by month)"
        ),
    }

    def __init__(
        self,
        parquet_root: Union[str, Path],
        *,
        duckdb_threads: Optional[int] = None,
        statement_timeout_seconds: Optional[float] = (
            _DEFAULT_STATEMENT_TIMEOUT_SECONDS
        ),
        cancellation_set: Optional[tuple] = None,
    ) -> None:
        """Construct the service.

        Args:
            parquet_root: ADR-002 parquet root.
            duckdb_threads: optional DuckDB thread cap.
            statement_timeout_seconds: per-query wall-clock cap. Default
                30s; aborts any individual query that exceeds it.
            cancellation_set: tuple of WO status values that mean
                "cancelled" (OR-009). Defaults to
                ("CAN", "CANCEL", "CANCELLED"). Operators can pass a
                different tuple — e.g. add American spelling "CANCELED" —
                without code changes; ``cancellation_set_version`` in
                every emitted trace records exactly which set was used.
        """

        self._parquet_root = Path(parquet_root).resolve()
        if not self._parquet_root.exists():
            raise DatasetNotFoundError(
                f"parquet_root {self._parquet_root} does not exist"
            )
        self._conn = duckdb.connect(":memory:")
        if duckdb_threads is not None:
            self._conn.execute(f"SET threads={int(duckdb_threads)}")
        if (
            statement_timeout_seconds is not None
            and statement_timeout_seconds <= 0
        ):
            raise ValueError(
                "statement_timeout_seconds must be positive or None"
            )
        self._timeout_seconds = statement_timeout_seconds
        self._cancellation_set: tuple = tuple(
            v.upper() for v in (cancellation_set or _DEFAULT_CANCELLATION_SET)
        )
        if not self._cancellation_set:
            raise ValueError("cancellation_set cannot be empty")
        self._cancellation_set_version: str = _cancellation_set_version(
            self._cancellation_set
        )
        self._views: dict = {}

    @property
    def cancellation_set(self) -> tuple:
        return self._cancellation_set

    @property
    def cancellation_set_version(self) -> str:
        return self._cancellation_set_version

    def _cancellation_placeholders(self) -> tuple:
        """Return ('?,?,?,...', [val1, val2, ...]) for SQL inlining."""

        placeholders = ",".join(["?"] * len(self._cancellation_set))
        return placeholders, list(self._cancellation_set)

    def _execute(
        self, sql: str, params: Optional[list] = None
    ) -> Any:
        """DuckDB execute with a wall-clock guard.

        On timeout, raises :class:`QueryTimeoutError` after issuing
        ``conn.interrupt()`` to abort the underlying query.
        """

        if self._timeout_seconds is None:
            return self._conn.execute(sql, params or [])

        timed_out = {"flag": False}

        def _trip() -> None:
            timed_out["flag"] = True
            try:
                self._conn.interrupt()
            except Exception:
                pass

        timer = threading.Timer(self._timeout_seconds, _trip)
        timer.daemon = True
        timer.start()
        try:
            return self._conn.execute(sql, params or [])
        except duckdb.InterruptException as exc:
            if timed_out["flag"]:
                raise QueryTimeoutError(
                    f"Query exceeded wall-clock cap "
                    f"({self._timeout_seconds:.1f}s) and was interrupted"
                ) from exc
            raise
        finally:
            timer.cancel()

    def close(self) -> None:
        self._conn.close()

    # -----------------------------------------------------------------
    # Public API
    # -----------------------------------------------------------------

    def get_kpi_summary(
        self,
        filters: KPIFilters,
        dataset_version: str,
    ) -> Tuple[KPISummary, list]:
        """Compute MTBF, MTTR, Availability, Lambda in a single call.

        Returns a (KPISummary, [trace, trace, trace, trace]) pair so the
        caller can emit all four traces alongside the summary.
        """

        mtbf, t_mtbf = self.get_mtbf(filters, dataset_version)
        mttr, t_mttr = self.get_mttr(filters, dataset_version)
        avail, t_avail = self._availability_from(
            filters, dataset_version, mtbf, mttr
        )
        lam, t_lam = self._lambda_from(
            filters, dataset_version, mtbf
        )
        summary = KPISummary(
            mtbf=mtbf, mttr=mttr, availability=avail, lambda_=lam
        )
        return summary, [t_mtbf, t_mttr, t_avail, t_lam]

    def get_mtbf(
        self,
        filters: KPIFilters,
        dataset_version: str,
    ) -> Tuple[MTBFResult, Trace]:
        """spec §2.1: MTBF = Total Operating Hours / Number of Failures.

        Failure = unique CM WO in period with status ∈ {INPRG, COMP, CLOSE}.
        Deduplicated by wonum.
        """

        self._validate_filters(filters, dataset_version)
        wo_view = self._ensure_view("work_order", dataset_version)
        asset_view = self._ensure_view(
            "asset", filters.asset_dataset_version
        )

        month_fps = _month_fingerprints(filters.period)
        fp_placeholders = ",".join(["?"] * len(month_fps))

        cancel_placeholders, cancel_values = self._cancellation_placeholders()

        # OR-009 failure definition: WORKTYPE='CM' AND status NOT IN
        # cancellation_set. Note this is broader than the prior status IN
        # {INPRG,COMP,CLOSE} filter — OPEN CM WOs now count as failures.
        # OR-006: line filter on WO.cc_line.
        # OR-003: station_code = LEFT(LOCATION, 3) at query time only.
        sql = f"""
        WITH
        asset_first_wo AS (
            SELECT asset_tag, MIN(report_date)::DATE AS first_wo_date
            FROM {wo_view}
            GROUP BY asset_tag
        ),
        scoped_assets AS (
            SELECT
                a.asset_tag,
                a.asset_class,
                a.system,
                a.subsystem,
                COALESCE(a.install_date, fw.first_wo_date) AS lifecycle_start,
                COALESCE(a.removal_date, CURRENT_DATE) AS lifecycle_end
            FROM {asset_view} a
            LEFT JOIN asset_first_wo fw ON fw.asset_tag = a.asset_tag
            WHERE (? IS NULL OR a.system = ?)
              AND (? IS NULL OR a.subsystem = ?)
              AND (? IS NULL OR a.asset_tag = ?)
        ),
        asset_oh AS (
            -- spec §1.8: FIELD = 18.5 hr/day, OCC = 24 hr/day; window
            -- is the asset's lifecycle clipped to the requested period.
            SELECT
                asset_tag,
                GREATEST(
                    0,
                    DATE_DIFF(
                        'day',
                        GREATEST(?::DATE, lifecycle_start),
                        LEAST(?::DATE, lifecycle_end)
                    )
                ) * CASE asset_class
                    WHEN 'FIELD' THEN 18.5
                    WHEN 'OCC'   THEN 24.0
                    ELSE 0.0
                END AS oh
            FROM scoped_assets
        ),
        in_period_wo AS (
            SELECT w.*
            FROM {wo_view} w
            WHERE w.report_date >= ? AND w.report_date < ?
              AND CAST(w.year AS BIGINT) * 100 + CAST(w.month AS BIGINT)
                  IN ({fp_placeholders})
              -- OR-006: line filter
              AND (? IS NULL OR w.cc_line = ?)
              -- OR-003: station_code = LEFT(LOCATION, 3); raw LOCATION
              -- preserved verbatim, derivation is query-time only.
              AND (? IS NULL OR LEFT(COALESCE(w.location, ''), 3) = ?)
        ),
        cm_in_period AS (
            SELECT w.*
            FROM in_period_wo w
            JOIN scoped_assets s ON s.asset_tag = w.asset_tag
            WHERE w.worktype = 'CM'
        ),
        failures AS (
            -- OR-009: any CM WO whose status is NOT in the cancellation
            -- set counts as a failure. Cancellation set is configurable
            -- and traced via cancellation_set_version.
            SELECT DISTINCT wonum
            FROM cm_in_period
            WHERE status NOT IN ({cancel_placeholders})
        ),
        excl_dup AS (
            SELECT
                COUNT(*) FILTER (WHERE status NOT IN ({cancel_placeholders}))
                  - COUNT(DISTINCT wonum) FILTER (
                        WHERE status NOT IN ({cancel_placeholders})
                    ) AS c
            FROM cm_in_period
        ),
        excl_wrong_worktype AS (
            SELECT COUNT(DISTINCT w.wonum) AS c
            FROM in_period_wo w
            JOIN scoped_assets s ON s.asset_tag = w.asset_tag
            WHERE w.worktype <> 'CM'
        ),
        excl_cancelled AS (
            -- Renamed from excl_invalid_status (OR-009): the only
            -- "invalid" status now is membership in the cancellation set.
            SELECT COUNT(DISTINCT wonum) AS c
            FROM cm_in_period
            WHERE status IN ({cancel_placeholders})
        ),
        excl_orphan AS (
            SELECT COUNT(DISTINCT w.wonum) AS c
            FROM in_period_wo w
            LEFT JOIN scoped_assets s ON s.asset_tag = w.asset_tag
            WHERE s.asset_tag IS NULL
        ),
        excl_future AS (
            SELECT COUNT(DISTINCT wonum) AS c
            FROM in_period_wo
            WHERE report_date > CURRENT_TIMESTAMP
        )
        SELECT
            (SELECT SUM(oh)        FROM asset_oh)            AS total_oh,
            (SELECT COUNT(*)       FROM failures)            AS failures,
            (SELECT c              FROM excl_dup)            AS excl_dup,
            (SELECT c              FROM excl_wrong_worktype) AS excl_wt,
            (SELECT c              FROM excl_cancelled)      AS excl_st,
            (SELECT c              FROM excl_orphan)         AS excl_orph,
            (SELECT c              FROM excl_future)         AS excl_fut
        """

        params: list = [
            *_scope_filter_params(filters.scope),
            filters.period.start.date(), filters.period.end.date(),
            filters.period.start, filters.period.end,
            *month_fps,
            *_wo_scope_filter_params(filters.scope),
            *cancel_values,        # failures: NOT IN cancellation_set
            *cancel_values,        # excl_dup: total NOT IN cancellation_set
            *cancel_values,        # excl_dup: distinct NOT IN cancellation_set
            *cancel_values,        # excl_cancelled: IN cancellation_set
        ]

        row = self._execute(sql, params).fetchone()
        total_oh = float(row[0]) if row[0] is not None else None
        failures = int(row[1] or 0)
        excl_dup = int(row[2] or 0)
        excl_wt = int(row[3] or 0)
        excl_st = int(row[4] or 0)
        excl_orph = int(row[5] or 0)
        excl_fut = int(row[6] or 0)

        if failures == 0:
            mtbf_value = None
            null_reason = "No failures in period"
        elif total_oh is None or total_oh <= 0.0:
            mtbf_value = None
            null_reason = "Operating hours data missing"
        else:
            mtbf_value = total_oh / failures
            null_reason = None

        confidence = _mtbf_confidence(failures, total_oh)

        excluded_by_reason = [
            ExclusionCount(reason=ExclusionReason.EXCL_DUPLICATE_WONUM, count=excl_dup),
            ExclusionCount(reason=ExclusionReason.EXCL_WRONG_WORKTYPE, count=excl_wt),
            ExclusionCount(reason=ExclusionReason.EXCL_INVALID_STATUS, count=excl_st),
            ExclusionCount(reason=ExclusionReason.EXCL_ORPHANED_ASSET, count=excl_orph),
            ExclusionCount(reason=ExclusionReason.EXCL_FUTURE_DATE, count=excl_fut),
        ]
        excluded_total = sum(e.count for e in excluded_by_reason)

        trace_id = uuid.uuid4().hex
        rounded_value = _round(mtbf_value, _DECIMALS["hours"])
        rounded_oh = _round(total_oh, _DECIMALS["hours"])

        result = MTBFResult(
            trace_id=trace_id,
            value=rounded_value,
            confidence=confidence,
            failure_count=failures,
            operating_hours=rounded_oh,
            null_reason=null_reason,
        )
        trace = self._build_trace(
            trace_id=trace_id,
            metric="MTBF",
            value=rounded_value,
            unit="hours",
            confidence=confidence,
            filters=filters,
            dataset_version=dataset_version,
            variables={
                "total_operating_hours": rounded_oh,
                "failure_count": failures,
                "asset_class_rule": "FIELD=18.5 hr/day, OCC=24 hr/day (spec §1.8)",
                "failure_definition": (
                    "distinct CM wonum in period with status ∈ "
                    "{INPRG, COMP, CLOSE} (spec §2.1)"
                ),
            },
            included=failures,
            excluded_by_reason=excluded_by_reason,
            excluded_total=excluded_total,
            formula_reference=self._FORMULA_REFS["MTBF"],
            null_reason=null_reason,
        )
        self._log_query("get_mtbf", filters, dataset_version, result.value, trace_id)
        return result, trace

    def get_mttr(
        self,
        filters: KPIFilters,
        dataset_version: str,
    ) -> Tuple[MTTRResult, Trace]:
        """spec §2.2 — repair-time and downtime formulations.

        Repair Time:  Σ(act_finish - act_start) / N  with both timestamps.
        Downtime:     Σ(close_ts - report_date) / N  where close_ts is the
                      transition to COMP/CLOSE; falls back to act_finish
                      since the v0 schema does not retain status-transition
                      timestamps.

        Scope: CM only.
        """

        self._validate_filters(filters, dataset_version)
        wo_view = self._ensure_view("work_order", dataset_version)
        asset_view = self._ensure_view(
            "asset", filters.asset_dataset_version
        )

        month_fps = _month_fingerprints(filters.period)
        fp_placeholders = ",".join(["?"] * len(month_fps))

        if filters.mttr_mode == MTTRMode.REPAIR:
            duration_expr = (
                "DATE_DIFF('second', act_start, act_finish) / 3600.0"
            )
            valid_predicate = (
                "act_start IS NOT NULL AND act_finish IS NOT NULL "
                "AND act_finish > act_start"
            )
            missing_predicate = "act_start IS NULL OR act_finish IS NULL"
            negative_predicate = (
                "act_start IS NOT NULL AND act_finish IS NOT NULL "
                "AND act_finish < act_start"
            )
            zero_predicate = (
                "act_start IS NOT NULL AND act_finish IS NOT NULL "
                "AND act_finish = act_start"
            )
            formula_ref = self._FORMULA_REFS["MTTR_REPAIR"]
        else:
            # Downtime: close_ts = act_finish (status-transition fallback,
            # spec §2.2). Requires status transitioned to COMP/CLOSE.
            duration_expr = (
                "DATE_DIFF('second', report_date, act_finish) / 3600.0"
            )
            valid_predicate = (
                "status IN ('COMP','CLOSE') "
                "AND act_finish IS NOT NULL "
                "AND report_date IS NOT NULL "
                "AND act_finish > report_date"
            )
            missing_predicate = (
                "status IN ('COMP','CLOSE') AND act_finish IS NULL"
            )
            negative_predicate = (
                "status IN ('COMP','CLOSE') "
                "AND act_finish IS NOT NULL "
                "AND act_finish < report_date"
            )
            zero_predicate = (
                "status IN ('COMP','CLOSE') "
                "AND act_finish IS NOT NULL "
                "AND act_finish = report_date"
            )
            formula_ref = self._FORMULA_REFS["MTTR_DOWNTIME"]

        # OR-005: MTTR aggregates restricted to status ∈ {COMP, CLOSE}.
        # Previously the CTE included OPEN/INPRG/CAN so coverage % under-
        # represented; now total_cm reflects only completable WOs.
        # OR-006/OR-003: line + station_code applied at WO level.
        sql = f"""
        WITH
        scoped_assets AS (
            SELECT a.asset_tag
            FROM {asset_view} a
            WHERE (? IS NULL OR a.system = ?)
              AND (? IS NULL OR a.subsystem = ?)
              AND (? IS NULL OR a.asset_tag = ?)
        ),
        cm_in_period AS (
            SELECT DISTINCT ON (w.wonum)
                w.wonum, w.act_start, w.act_finish, w.status, w.report_date
            FROM {wo_view} w
            JOIN scoped_assets s ON s.asset_tag = w.asset_tag
            WHERE w.report_date >= ? AND w.report_date < ?
              AND CAST(w.year AS BIGINT) * 100 + CAST(w.month AS BIGINT)
                  IN ({fp_placeholders})
              AND w.worktype = 'CM'
              -- OR-005: only completable WOs feed repair-time aggregates.
              AND w.status IN ('COMP','CLOSE')
              -- OR-006: line filter
              AND (? IS NULL OR w.cc_line = ?)
              -- OR-003: station_code = LEFT(LOCATION, 3) at query time
              AND (? IS NULL OR LEFT(COALESCE(w.location, ''), 3) = ?)
        )
        SELECT
            (SELECT AVG({duration_expr})
                FROM cm_in_period
                WHERE {valid_predicate})           AS mttr,
            (SELECT COUNT(*)
                FROM cm_in_period
                WHERE {valid_predicate})           AS valid_count,
            (SELECT COUNT(*) FROM cm_in_period)    AS total_cm,
            (SELECT COUNT(*)
                FROM cm_in_period
                WHERE {missing_predicate})         AS excl_missing,
            (SELECT COUNT(*)
                FROM cm_in_period
                WHERE {negative_predicate})        AS excl_negative,
            (SELECT COUNT(*)
                FROM cm_in_period
                WHERE {zero_predicate})            AS excl_zero
        """

        params: list = [
            *_scope_filter_params(filters.scope),
            filters.period.start, filters.period.end,
            *month_fps,
            *_wo_scope_filter_params(filters.scope),
        ]
        row = self._execute(sql, params).fetchone()
        mttr = float(row[0]) if row[0] is not None else None
        valid_count = int(row[1] or 0)
        total_cm = int(row[2] or 0)
        excl_missing = int(row[3] or 0)
        excl_negative = int(row[4] or 0)
        excl_zero = int(row[5] or 0)

        coverage_pct = (
            (valid_count / total_cm * 100.0) if total_cm > 0 else 0.0
        )
        confidence = _mttr_confidence(coverage_pct, valid_count)

        if valid_count == 0:
            null_reason = (
                "No CM WOs with valid duration in period"
                if total_cm > 0
                else "No CM WOs in period"
            )
            mttr = None
        elif coverage_pct < 50.0:
            # spec §2.2: <50% coverage → unavailable, value suppressed.
            null_reason = (
                f"Coverage {coverage_pct:.1f}% below 50% threshold"
            )
            mttr = None
        else:
            null_reason = None

        excluded_by_reason = [
            ExclusionCount(
                reason=ExclusionReason.EXCL_MISSING_TIMESTAMPS,
                count=excl_missing,
            ),
            ExclusionCount(
                reason=ExclusionReason.EXCL_NEGATIVE_DURATION,
                count=excl_negative,
            ),
            ExclusionCount(
                reason=ExclusionReason.EXCL_ZERO_DURATION,
                count=excl_zero,
            ),
        ]

        trace_id = uuid.uuid4().hex
        rounded_mttr = _round(mttr, _DECIMALS["hours"])
        rounded_cov = _round(coverage_pct, _DECIMALS["coverage_pct"])

        result = MTTRResult(
            trace_id=trace_id,
            value=rounded_mttr,
            confidence=confidence,
            mode=filters.mttr_mode,
            valid_records=valid_count,
            total_cm_in_period=total_cm,
            coverage_pct=rounded_cov,
            null_reason=null_reason,
        )
        trace = self._build_trace(
            trace_id=trace_id,
            metric=f"MTTR_{filters.mttr_mode.value.upper()}",
            value=rounded_mttr,
            unit="hours",
            confidence=confidence,
            filters=filters,
            dataset_version=dataset_version,
            variables={
                "mode": filters.mttr_mode.value,
                "valid_records": valid_count,
                "total_cm_in_period": total_cm,
                "coverage_pct": rounded_cov,
                "duration_definition": (
                    "act_finish - act_start"
                    if filters.mttr_mode == MTTRMode.REPAIR
                    else "close_timestamp - report_date "
                         "(close_timestamp falls back to act_finish "
                         "per spec §2.2)"
                ),
            },
            included=valid_count,
            excluded_by_reason=excluded_by_reason,
            excluded_total=excl_missing + excl_negative + excl_zero,
            formula_reference=formula_ref,
            null_reason=null_reason,
        )
        self._log_query("get_mttr", filters, dataset_version, result.value, trace_id)
        return result, trace

    def get_availability(
        self,
        filters: KPIFilters,
        dataset_version: str,
    ) -> Tuple[AvailabilityResult, Trace]:
        """spec §2.3: Availability = MTBF / (MTBF + MTTR).

        Trace covers only the availability calculation. Callers who need
        the full audit chain should use ``get_kpi_summary`` which returns
        all four traces together.
        """

        mtbf, _ = self.get_mtbf(filters, dataset_version)
        mttr, _ = self.get_mttr(filters, dataset_version)
        result, trace = self._availability_from(
            filters, dataset_version, mtbf, mttr
        )
        self._log_query(
            "get_availability", filters, dataset_version,
            result.value, result.trace_id,
        )
        return result, trace

    def get_lambda(
        self,
        filters: KPIFilters,
        dataset_version: str,
    ) -> Tuple[LambdaResult, Trace]:
        """spec §2.4: λ = 1 / MTBF (failures per 10⁶ operating hours)."""

        mtbf, _ = self.get_mtbf(filters, dataset_version)
        result, trace = self._lambda_from(filters, dataset_version, mtbf)
        self._log_query(
            "get_lambda", filters, dataset_version,
            result.value, result.trace_id,
        )
        return result, trace

    def get_pareto_by_system(
        self,
        filters: KPIFilters,
        dataset_version: str,
        *,
        limit: int = 5,
    ) -> Tuple[ParetoResult, Trace]:
        """spec §6.2 / §4.2: Top failure-driving systems.

        Ranking: descending CM WO count. Ties broken by total delay_hours,
        then system name (deterministic).
        """

        if not isinstance(limit, int) or limit < 1 or limit > 1000:
            raise ValueError("limit must be an integer in [1, 1000]")

        self._validate_filters(filters, dataset_version)
        wo_view = self._ensure_view("work_order", dataset_version)
        asset_view = self._ensure_view(
            "asset", filters.asset_dataset_version
        )

        month_fps = _month_fingerprints(filters.period)
        fp_placeholders = ",".join(["?"] * len(month_fps))

        cancel_placeholders, cancel_values = self._cancellation_placeholders()
        sql = f"""
        WITH cm AS (
            SELECT DISTINCT ON (w.wonum)
                w.wonum, w.asset_tag, w.delay_hours
            FROM {wo_view} w
            WHERE w.worktype = 'CM'
              AND w.status NOT IN ({cancel_placeholders})  -- OR-009
              AND w.report_date >= ? AND w.report_date < ?
              AND CAST(w.year AS BIGINT) * 100 + CAST(w.month AS BIGINT)
                  IN ({fp_placeholders})
              AND (? IS NULL OR w.cc_line = ?)            -- OR-006
              AND (? IS NULL OR LEFT(COALESCE(w.location, ''), 3) = ?)  -- OR-003
        ),
        joined AS (
            SELECT a.system, c.wonum, COALESCE(c.delay_hours, 0.0) AS dh
            FROM cm c
            JOIN {asset_view} a ON a.asset_tag = c.asset_tag
            WHERE (? IS NULL OR a.system = ?)
              AND (? IS NULL OR a.subsystem = ?)
              AND (? IS NULL OR a.asset_tag = ?)
        )
        SELECT system, COUNT(*) AS cm_count, SUM(dh) AS delay_hours
        FROM joined
        GROUP BY system
        ORDER BY cm_count DESC, delay_hours DESC, system ASC
        LIMIT ?
        """

        params: list = [
            *cancel_values,
            filters.period.start, filters.period.end,
            *month_fps,
            *_wo_scope_filter_params(filters.scope),
            *_scope_filter_params(filters.scope),
            limit,
        ]
        rows = self._execute(sql, params).fetchall()
        entries = [
            ParetoEntry(
                system=r[0],
                cm_failure_count=int(r[1]),
                delay_hours=_round(
                    float(r[2] or 0.0), _DECIMALS["delay_hours_total"]
                ),
            )
            for r in rows
        ]
        total_included = sum(e.cm_failure_count for e in entries)
        trace_id = uuid.uuid4().hex
        result = ParetoResult(trace_id=trace_id, entries=entries)

        confidence = (
            ConfidenceState.RELIABLE
            if total_included > 0
            else ConfidenceState.UNAVAILABLE
        )
        null_reason = (
            None if total_included > 0 else "No CM failures in period"
        )

        trace = self._build_trace(
            trace_id=trace_id,
            metric="PARETO_BY_SYSTEM",
            value=float(len(entries)),
            unit="systems",
            confidence=confidence,
            filters=filters,
            dataset_version=dataset_version,
            variables={
                "limit": limit,
                "ranking": "CM failure count DESC, delay hours DESC, system ASC",
                "systems_returned": len(entries),
            },
            included=total_included,
            excluded_by_reason=[],
            excluded_total=0,
            formula_reference=self._FORMULA_REFS["PARETO_BY_SYSTEM"],
            null_reason=null_reason,
        )
        self._log_query(
            "get_pareto_by_system", filters, dataset_version,
            len(entries), trace_id,
        )
        return result, trace

    def get_trend_by_month(
        self,
        filters: KPIFilters,
        dataset_version: str,
    ) -> Tuple[TrendResult, Trace]:
        """spec §5.1: monthly CM/PM counts within the requested period."""

        self._validate_filters(filters, dataset_version)
        wo_view = self._ensure_view("work_order", dataset_version)
        asset_view = self._ensure_view(
            "asset", filters.asset_dataset_version
        )

        month_fps = _month_fingerprints(filters.period)
        fp_placeholders = ",".join(["?"] * len(month_fps))

        sql = f"""
        WITH scoped AS (
            SELECT a.asset_tag
            FROM {asset_view} a
            WHERE (? IS NULL OR a.system = ?)
              AND (? IS NULL OR a.subsystem = ?)
              AND (? IS NULL OR a.asset_tag = ?)
        ),
        wo_in AS (
            SELECT DISTINCT ON (w.wonum)
                w.wonum, w.worktype, w.report_date
            FROM {wo_view} w
            JOIN scoped s ON s.asset_tag = w.asset_tag
            WHERE w.report_date >= ? AND w.report_date < ?
              AND CAST(w.year AS BIGINT) * 100 + CAST(w.month AS BIGINT)
                  IN ({fp_placeholders})
              AND (? IS NULL OR w.cc_line = ?)            -- OR-006
              AND (? IS NULL OR LEFT(COALESCE(w.location, ''), 3) = ?)  -- OR-003
        )
        SELECT
            CAST(strftime(report_date, '%Y') AS INTEGER) AS y,
            CAST(strftime(report_date, '%m') AS INTEGER) AS m,
            COUNT(*) FILTER (WHERE worktype = 'CM') AS cm_count,
            COUNT(*) FILTER (WHERE worktype = 'PM') AS pm_count
        FROM wo_in
        GROUP BY y, m
        ORDER BY y, m
        """

        params: list = [
            *_scope_filter_params(filters.scope),
            filters.period.start, filters.period.end,
            *month_fps,
            *_wo_scope_filter_params(filters.scope),
        ]
        rows = self._execute(sql, params).fetchall()
        buckets = [
            TrendBucket(
                year=int(y),
                month=int(m),
                cm_count=int(cm or 0),
                pm_count=int(pm or 0),
            )
            for (y, m, cm, pm) in rows
        ]
        trace_id = uuid.uuid4().hex
        result = TrendResult(trace_id=trace_id, buckets=buckets)

        total_in = sum(b.cm_count + b.pm_count for b in buckets)
        confidence = (
            ConfidenceState.RELIABLE
            if total_in > 0
            else ConfidenceState.UNAVAILABLE
        )
        trace = self._build_trace(
            trace_id=trace_id,
            metric="TREND_BY_MONTH",
            value=float(total_in),
            unit="work_orders",
            confidence=confidence,
            filters=filters,
            dataset_version=dataset_version,
            variables={
                "buckets": len(buckets),
                "split": "worktype CM vs PM, deduplicated by wonum",
            },
            included=total_in,
            excluded_by_reason=[],
            excluded_total=0,
            formula_reference=self._FORMULA_REFS["TREND_BY_MONTH"],
            null_reason=None if total_in > 0 else "No WOs in period",
        )
        self._log_query(
            "get_trend_by_month", filters, dataset_version,
            total_in, trace_id,
        )
        return result, trace

    # -----------------------------------------------------------------
    # Internal: derived KPIs (Availability, Lambda)
    # -----------------------------------------------------------------

    def _availability_from(
        self,
        filters: KPIFilters,
        dataset_version: str,
        mtbf: MTBFResult,
        mttr: MTTRResult,
    ) -> Tuple[AvailabilityResult, Trace]:
        if mtbf.value is None or mttr.value is None:
            value = None
            null_reason = (
                "MTBF unavailable" if mtbf.value is None
                else "MTTR unavailable"
            )
        else:
            denom = mtbf.value + mttr.value
            if denom <= 0:
                value = None
                null_reason = "MTBF + MTTR is zero"
            else:
                value = mtbf.value / denom
                null_reason = None

        confidence = _min_confidence(mtbf.confidence, mttr.confidence)
        trace_id = uuid.uuid4().hex
        rounded_value = _round(value, _DECIMALS["ratio"])

        result = AvailabilityResult(
            trace_id=trace_id,
            value=rounded_value,
            confidence=confidence,
            mtbf_hours=mtbf.value,
            mttr_hours=mttr.value,
            mttr_mode=filters.mttr_mode,
            null_reason=null_reason,
        )
        trace = self._build_trace(
            trace_id=trace_id,
            metric="AVAILABILITY",
            value=rounded_value,
            unit="ratio",
            confidence=confidence,
            filters=filters,
            dataset_version=dataset_version,
            variables={
                "mtbf_hours": mtbf.value,
                "mttr_hours": mttr.value,
                "mttr_mode": filters.mttr_mode.value,
            },
            included=mtbf.failure_count,
            excluded_by_reason=[],
            excluded_total=0,
            formula_reference=self._FORMULA_REFS["AVAILABILITY"],
            null_reason=null_reason,
        )
        return result, trace

    def _lambda_from(
        self,
        filters: KPIFilters,
        dataset_version: str,
        mtbf: MTBFResult,
    ) -> Tuple[LambdaResult, Trace]:
        if mtbf.value is None or mtbf.value <= 0:
            value = None
            null_reason = mtbf.null_reason or "MTBF unavailable"
        else:
            # spec §2.4: failures per 10⁶ operating hours.
            value = 1_000_000.0 / mtbf.value
            null_reason = None

        trace_id = uuid.uuid4().hex
        rounded_value = _round(value, _DECIMALS["failures_per_million_hours"])

        result = LambdaResult(
            trace_id=trace_id,
            value=rounded_value,
            confidence=mtbf.confidence,
            mtbf_hours=mtbf.value,
            null_reason=null_reason,
        )
        trace = self._build_trace(
            trace_id=trace_id,
            metric="LAMBDA",
            value=rounded_value,
            unit="failures_per_million_hours",
            confidence=mtbf.confidence,
            filters=filters,
            dataset_version=dataset_version,
            variables={
                "mtbf_hours": mtbf.value,
                "scaling": "1e6 / MTBF (per 10⁶ operating hours)",
            },
            included=mtbf.failure_count,
            excluded_by_reason=[],
            excluded_total=0,
            formula_reference=self._FORMULA_REFS["LAMBDA"],
            null_reason=null_reason,
        )
        return result, trace

    # -----------------------------------------------------------------
    # Internal: trace assembly
    # -----------------------------------------------------------------

    def _build_trace(
        self,
        *,
        trace_id: str,
        metric: str,
        value: Optional[float],
        unit: Optional[str],
        confidence: ConfidenceState,
        filters: KPIFilters,
        dataset_version: str,
        variables: dict,
        included: int,
        excluded_by_reason: list,
        excluded_total: int,
        formula_reference: str,
        null_reason: Optional[str],
        window_partial: bool = False,
        window_coverage_pct: int = 100,
    ) -> Trace:
        # EP-02-FOUND-003 / ARCH-DEC-002 §3.2: line_filter is derived
        # from the scope. Network-wide is {"L1": True, "L2": True};
        # a single-line filter inverts the other line. Anything outside
        # the canonical two-line set is honoured but yields a filter
        # where neither L1 nor L2 is enabled — caller chose it.
        line_filter = self._build_line_filter(filters.scope.line)
        return Trace(
            trace_id=trace_id,
            metric=metric,
            value=value,
            unit=unit,
            confidence=confidence,
            period=filters.period,
            scope=filters.scope,
            variables=variables,
            included_records=included,
            excluded_records=excluded_total,
            excluded_by_reason=excluded_by_reason,
            formula_reference=formula_reference,
            schema_version=SCHEMA_VERSION,
            formula_version=filters.formula_version,
            wo_dataset_version=dataset_version,
            asset_dataset_version=filters.asset_dataset_version,
            cancellation_set_version=self._cancellation_set_version,
            line_filter=line_filter,
            window_partial=window_partial,
            window_coverage_pct=window_coverage_pct,
            null_reason=null_reason,
            computed_at=datetime.now(timezone.utc),
        )

    @staticmethod
    def _build_line_filter(scope_line: Optional[str]) -> dict:
        """Translate ``scope.line`` into the Trace's flat dict form.

        - ``None``   -> network-wide ({"L1": True, "L2": True}).
        - ``"L1"``   -> {"L1": True, "L2": False}.
        - ``"L2"``   -> {"L1": False, "L2": True}.
        - other      -> both False (caller-supplied exotic value;
                        the dict still has both keys so the contract
                        shape is stable for R3's adapter).
        """

        if scope_line is None:
            return {"L1": True, "L2": True}
        return {"L1": scope_line == "L1", "L2": scope_line == "L2"}

    # -----------------------------------------------------------------
    # Internal: validation, view registration, schema verification
    # -----------------------------------------------------------------

    def _validate_filters(
        self, filters: KPIFilters, dataset_version: str
    ) -> None:
        if not _DATASET_VERSION_RE.match(dataset_version):
            raise ValueError(
                f"dataset_version {dataset_version!r} does not match "
                f"YYYYMMDDHHMMSS_<short_hash>"
            )
        # Pydantic has already validated `filters`. Nothing else needed.

    def _ensure_view(self, entity: str, dataset_version: str) -> str:
        """Idempotently register a DuckDB view pinned to one dataset_version.

        The view embeds ``WHERE dataset_version = '<v>'`` so any subsequent
        SELECT against it physically cannot return foreign-version rows
        (ADR-004 cross-version guardrail).
        """

        key = (entity, dataset_version)
        if key in self._views:
            return self._views[key]

        if not _DATASET_VERSION_RE.match(dataset_version):
            raise ValueError(
                f"dataset_version {dataset_version!r} does not match "
                f"YYYYMMDDHHMMSS_<short_hash>"
            )

        base = (
            self._parquet_root
            / entity
            / f"dataset_version={dataset_version}"
        )
        if not any(base.rglob("*.parquet")):
            raise DatasetNotFoundError(
                f"No parquet files for dataset_version={dataset_version} "
                f"entity={entity} under {base}"
            )

        self._verify_schema_version(base, entity, dataset_version)

        view_name = f"v_{entity}_{dataset_version}".replace("-", "_")
        if not _VIEW_NAME_RE.match(view_name):
            raise ValueError(
                f"Derived view name {view_name!r} contains illegal "
                f"characters; refusing to register"
            )

        glob = str(base / "**" / "*.parquet").replace("'", "''")
        dv_lit = dataset_version.replace("'", "''")
        # DuckDB does not bind parameters inside read_parquet. The two
        # inlined values are upstream-validated: dataset_version matches
        # the strict regex and view_name is rebuilt only from regex-safe
        # tokens. Subsequent SELECTs against this view use parameter
        # binding for all user-supplied values.
        self._conn.execute(
            f"CREATE OR REPLACE VIEW {view_name} AS "
            f"SELECT * FROM read_parquet('{glob}', hive_partitioning=1) "
            f"WHERE dataset_version = '{dv_lit}'"
        )
        self._views[key] = view_name
        return view_name

    def _verify_schema_version(
        self, base: Path, entity: str, dataset_version: str
    ) -> None:
        """Reject cross-schema reads (ADR-004).

        Reads schema metadata from one parquet file in the dataset; the
        writer (services.ingestion.parquet_writer) embeds schema_version
        and dataset_version as schema-level KV pairs.
        """

        sample: Optional[Path] = None
        for f in base.rglob("*.parquet"):
            sample = f
            break
        if sample is None:
            raise DatasetNotFoundError(
                f"No parquet files under {base} to verify schema_version"
            )

        try:
            md = pq.read_schema(sample).metadata or {}
        except Exception as exc:
            raise AnalyticsError(
                f"Unable to read parquet metadata from {sample}: {exc}"
            ) from exc

        decoded = {
            (k.decode() if isinstance(k, bytes) else k):
                (v.decode() if isinstance(v, bytes) else v)
            for k, v in md.items()
        }
        on_disk = decoded.get("schema_version")
        if on_disk is None:
            raise AnalyticsError(
                f"Parquet file {sample} has no schema_version metadata"
            )
        if on_disk != SCHEMA_VERSION:
            raise SchemaVersionMismatchError(
                f"Dataset {dataset_version} (entity={entity}) was written "
                f"under schema_version {on_disk!r}; active schema is "
                f"{SCHEMA_VERSION!r} — cross-schema reads are rejected "
                f"(ADR-004)."
            )

        on_disk_dv = decoded.get("dataset_version")
        if on_disk_dv is not None and on_disk_dv != dataset_version:
            raise SchemaVersionMismatchError(
                f"Parquet file {sample} declares dataset_version "
                f"{on_disk_dv!r} but was found under "
                f"dataset_version={dataset_version!r}"
            )

    # -----------------------------------------------------------------
    # Internal: structured query logging (ADR-003)
    # -----------------------------------------------------------------

    def _log_query(
        self,
        name: str,
        filters: KPIFilters,
        dataset_version: str,
        result_summary: Any,
        trace_id: str,
    ) -> None:
        logger.info(
            json.dumps(
                {
                    "event": "analytics_query",
                    "query": name,
                    "trace_id": trace_id,
                    "wo_dataset_version": dataset_version,
                    "asset_dataset_version": filters.asset_dataset_version,
                    "scope_level": filters.scope.level.value,
                    "period_start": filters.period.start.isoformat(),
                    "period_end": filters.period.end.isoformat(),
                    "result": result_summary,
                }
            )
        )


__all__ = [
    "AnalyticsQueryService",
    "KPIFilters",
    "Period",
    "Scope",
    "ScopeLevel",
    "MTTRMode",
    "ConfidenceState",
    "ExclusionReason",
    "ExclusionCount",
    "Trace",
    "MTBFResult",
    "MTTRResult",
    "AvailabilityResult",
    "LambdaResult",
    "KPISummary",
    "ParetoResult",
    "ParetoEntry",
    "TrendResult",
    "TrendBucket",
    "AnalyticsError",
    "DatasetNotFoundError",
    "SchemaVersionMismatchError",
    "QueryTimeoutError",
]
