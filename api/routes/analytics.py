"""FastAPI analytics router.

Thin orchestration layer over :mod:`services.analytics_query_service`.
Validates query inputs, calls the single analytics gateway, and returns
the ``(result, trace)`` pair as a JSON envelope.

Per ADR-003, no SQL, no DuckDB, no business logic lives here. Per spec
§A.9 (cross-cutting API contract), every response carries a uniform
shape: ``{result, trace}`` (or ``{result, traces}`` for kpi-summary).

Endpoints (mounted under ``/api`` by the application):

    GET /api/kpi-summary
    GET /api/mtbf
    GET /api/mttr
    GET /api/availability
    GET /api/lambda
    GET /api/pareto
    GET /api/trend

Wire-up:

    from api.routes.analytics import router, set_analytics_service
    set_analytics_service(AnalyticsQueryService(parquet_root))
    app.include_router(router)
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional, Union

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from services.analytics_query_service import (
    AnalyticsError,
    AnalyticsQueryService,
    AvailabilityResult,
    DatasetNotFoundError,
    KPIFilters,
    KPISummary,
    LambdaResult,
    MTBFResult,
    MTTRMode,
    MTTRResult,
    ParetoResult,
    Period,
    QueryTimeoutError,
    SchemaVersionMismatchError,
    Scope,
    ScopeLevel,
    Trace,
    TrendResult,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["analytics"])


# ---------------------------------------------------------------------------
# Service injection (test-overridable via app.dependency_overrides)
# ---------------------------------------------------------------------------


_service: Optional[AnalyticsQueryService] = None


def set_analytics_service(svc: AnalyticsQueryService) -> None:
    """Bind the singleton AnalyticsQueryService used by every route.

    Call once at application startup. Tests should use FastAPI's
    ``app.dependency_overrides[get_analytics_service]`` instead.
    """

    global _service
    _service = svc


def get_analytics_service() -> AnalyticsQueryService:
    if _service is None:
        raise RuntimeError(
            "AnalyticsQueryService has not been configured. "
            "Call api.routes.analytics.set_analytics_service(...) at startup."
        )
    return _service


# ---------------------------------------------------------------------------
# Filter input model (Pydantic v2)
# ---------------------------------------------------------------------------


class FilterParams(BaseModel):
    """Query-string inputs accepted by every analytics endpoint.

    Notes:
        - ``dataset_version`` is the WO dataset version (ADR-002 / ADR-004).
        - ``asset_dataset_version`` is the asset hierarchy version. Both
          are required because every KPI joins WO to Asset.
        - ``year``/``month`` derive the analytical period; if both are
          omitted the period defaults to the trailing 90 days
          (spec §4.1 default panel period).
        - ``line`` is accepted for forward compatibility with the full-MVP
          Line filter (spec §1.3 cc_line, §4.x panel filters); it is
          carried in the response trace metadata but is **not** applied
          as an analytics predicate in v0.
    """

    model_config = ConfigDict(extra="forbid")

    dataset_version: str
    asset_dataset_version: str
    year: Optional[int] = None
    month: Optional[int] = None
    system: Optional[str] = None
    line: Optional[str] = None


def filter_params(
    dataset_version: str = Query(
        ...,
        pattern=r"^\d{14}_[0-9a-f]{8}$",
        description="WO dataset_version (YYYYMMDDHHMMSS_<short_hash>).",
    ),
    asset_dataset_version: str = Query(
        ...,
        pattern=r"^\d{14}_[0-9a-f]{8}$",
        description="Asset hierarchy dataset_version (same format).",
    ),
    year: Optional[int] = Query(
        None, ge=1970, le=2100,
        description="Optional period anchor — calendar year.",
    ),
    month: Optional[int] = Query(
        None, ge=1, le=12,
        description="Optional period anchor — calendar month (1–12).",
    ),
    system: Optional[str] = Query(
        None, max_length=200,
        description="Optional scope filter — exact system name.",
    ),
    line: Optional[str] = Query(
        None, max_length=200,
        description=(
            "Reserved for full-MVP cc_line filter; not applied as an "
            "analytics predicate in v0."
        ),
    ),
) -> FilterParams:
    """Build a validated FilterParams from query-string inputs."""

    if month is not None and year is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="`month` requires `year`",
        )

    try:
        return FilterParams(
            dataset_version=dataset_version,
            asset_dataset_version=asset_dataset_version,
            year=year,
            month=month,
            system=system,
            line=line,
        )
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=exc.errors(),
        ) from exc


def mttr_mode_param(
    mttr_mode: MTTRMode = Query(
        MTTRMode.REPAIR,
        description="MTTR formulation per spec §2.2 — repair or downtime.",
    ),
) -> MTTRMode:
    return mttr_mode


def pareto_limit_param(
    limit: int = Query(
        5, ge=1, le=100,
        description="Top-N systems to return (default 5 per spec §6.2).",
    ),
) -> int:
    return limit


# ---------------------------------------------------------------------------
# Response models
# ---------------------------------------------------------------------------


class KPIResponse(BaseModel):
    """Envelope for any single-KPI endpoint (MTBF / MTTR / Avail / Lambda)."""

    model_config = ConfigDict(extra="forbid")

    result: Union[MTBFResult, MTTRResult, AvailabilityResult, LambdaResult]
    trace: Trace


class KPISummaryResponse(BaseModel):
    """Envelope for /kpi-summary — one summary, four traces."""

    model_config = ConfigDict(extra="forbid")

    result: KPISummary
    traces: list


class ParetoResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    result: ParetoResult
    trace: Trace


class TrendResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    result: TrendResult
    trace: Trace


# ---------------------------------------------------------------------------
# Filter → service translation (orchestration only, no business logic)
# ---------------------------------------------------------------------------


def _derive_period(year: Optional[int], month: Optional[int]) -> Period:
    """Translate optional year/month into the half-open Period the
    analytics service consumes.

    Rules:
        - year + month → that calendar month
        - year only    → that calendar year
        - neither      → trailing 90 days (spec §4.1 default)
    """

    if year is not None and month is not None:
        start = datetime(year, month, 1, tzinfo=timezone.utc)
        end = (
            datetime(year + 1, 1, 1, tzinfo=timezone.utc)
            if month == 12
            else datetime(year, month + 1, 1, tzinfo=timezone.utc)
        )
        return Period(start=start, end=end)
    if year is not None:
        return Period(
            start=datetime(year, 1, 1, tzinfo=timezone.utc),
            end=datetime(year + 1, 1, 1, tzinfo=timezone.utc),
        )
    now = datetime.now(timezone.utc)
    return Period(start=now - timedelta(days=90), end=now)


def _build_kpi_filters(
    fp: FilterParams,
    *,
    mttr_mode: MTTRMode = MTTRMode.REPAIR,
) -> KPIFilters:
    """Translate API FilterParams → service KPIFilters.

    Pure mapping — no I/O, no SQL. Surfaces Pydantic validation errors
    as 422 to the client.
    """

    period = _derive_period(fp.year, fp.month)
    if fp.system is not None:
        scope = Scope(level=ScopeLevel.SYSTEM, system=fp.system)
    else:
        scope = Scope(level=ScopeLevel.FLEET)

    try:
        return KPIFilters(
            period=period,
            scope=scope,
            asset_dataset_version=fp.asset_dataset_version,
            mttr_mode=mttr_mode,
        )
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=exc.errors(),
        ) from exc


def _safe(call, *args, **kwargs):
    """Call a service method, mapping known errors to HTTP responses.

    Mapping (per task brief):
        DatasetNotFoundError       → 404
        SchemaVersionMismatchError → 400
        ValidationError / ValueError → 422
        QueryTimeoutError          → 504
        Other AnalyticsError       → 500
    """

    try:
        return call(*args, **kwargs)
    except DatasetNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except SchemaVersionMismatchError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    except QueryTimeoutError as exc:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail=str(exc)
        ) from exc
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=exc.errors(),
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    except AnalyticsError as exc:
        logger.exception("analytics error")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.get("/kpi-summary", response_model=KPISummaryResponse)
def kpi_summary(
    fp: FilterParams = Depends(filter_params),
    mttr_mode: MTTRMode = Depends(mttr_mode_param),
    svc: AnalyticsQueryService = Depends(get_analytics_service),
) -> KPISummaryResponse:
    """spec §5.1 / §6.1 — fleet-level KPI tiles in a single call."""

    filters = _build_kpi_filters(fp, mttr_mode=mttr_mode)
    summary, traces = _safe(svc.get_kpi_summary, filters, fp.dataset_version)
    return KPISummaryResponse(result=summary, traces=traces)


@router.get("/mtbf", response_model=KPIResponse)
def mtbf(
    fp: FilterParams = Depends(filter_params),
    svc: AnalyticsQueryService = Depends(get_analytics_service),
) -> KPIResponse:
    """spec §2.1 — MTBF over the requested period and scope."""

    filters = _build_kpi_filters(fp)
    result, trace = _safe(svc.get_mtbf, filters, fp.dataset_version)
    return KPIResponse(result=result, trace=trace)


@router.get("/mttr", response_model=KPIResponse)
def mttr(
    fp: FilterParams = Depends(filter_params),
    mttr_mode: MTTRMode = Depends(mttr_mode_param),
    svc: AnalyticsQueryService = Depends(get_analytics_service),
) -> KPIResponse:
    """spec §2.2 — MTTR (repair-time or downtime mode)."""

    filters = _build_kpi_filters(fp, mttr_mode=mttr_mode)
    result, trace = _safe(svc.get_mttr, filters, fp.dataset_version)
    return KPIResponse(result=result, trace=trace)


@router.get("/availability", response_model=KPIResponse)
def availability(
    fp: FilterParams = Depends(filter_params),
    mttr_mode: MTTRMode = Depends(mttr_mode_param),
    svc: AnalyticsQueryService = Depends(get_analytics_service),
) -> KPIResponse:
    """spec §2.3 — Inherent Availability (uses selected MTTR mode)."""

    filters = _build_kpi_filters(fp, mttr_mode=mttr_mode)
    result, trace = _safe(svc.get_availability, filters, fp.dataset_version)
    return KPIResponse(result=result, trace=trace)


@router.get("/lambda", response_model=KPIResponse)
def lambda_(
    fp: FilterParams = Depends(filter_params),
    svc: AnalyticsQueryService = Depends(get_analytics_service),
) -> KPIResponse:
    """spec §2.4 — Failure rate λ = 1 / MTBF (per 10⁶ operating hours)."""

    filters = _build_kpi_filters(fp)
    result, trace = _safe(svc.get_lambda, filters, fp.dataset_version)
    return KPIResponse(result=result, trace=trace)


@router.get("/pareto", response_model=ParetoResponse)
def pareto(
    fp: FilterParams = Depends(filter_params),
    limit: int = Depends(pareto_limit_param),
    svc: AnalyticsQueryService = Depends(get_analytics_service),
) -> ParetoResponse:
    """spec §6.2 / §4.2 — top failure-driving systems."""

    filters = _build_kpi_filters(fp)
    result, trace = _safe(
        svc.get_pareto_by_system, filters, fp.dataset_version, limit=limit
    )
    return ParetoResponse(result=result, trace=trace)


@router.get("/trend", response_model=TrendResponse)
def trend(
    fp: FilterParams = Depends(filter_params),
    svc: AnalyticsQueryService = Depends(get_analytics_service),
) -> TrendResponse:
    """spec §5.1 — monthly CM/PM trend over the requested period."""

    filters = _build_kpi_filters(fp)
    result, trace = _safe(svc.get_trend_by_month, filters, fp.dataset_version)
    return TrendResponse(result=result, trace=trace)


__all__ = [
    "router",
    "set_analytics_service",
    "get_analytics_service",
    "FilterParams",
    "KPIResponse",
    "KPISummaryResponse",
    "ParetoResponse",
    "TrendResponse",
]
