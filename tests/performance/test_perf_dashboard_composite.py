"""Perf NFR: dashboard payload < 3 s.

Per AGENT_RULES §9.5 / locked NFR set: an Operational dashboard must
fully render inside 3 s. The frontend rendering itself is R3 territory;
the backend half of that budget is the composite of analytics calls a
dashboard issues at page-load. This test serially executes the same
KPI calls a dashboard would request and asserts the wall-clock total
stays under the budget.

The "composite" intentionally runs serially, not in parallel: it is
the ceiling on the *backend's* contribution to the 3 s NFR even on
single-flight client behaviour. If the backend can make this serially,
it can make it concurrently.
"""

from __future__ import annotations

import time

import pytest

from services.analytics_query_service import (
    AnalyticsQueryService,
    KPIFilters,
    MTTRMode,
    Period,
    Scope,
)


_DASHBOARD_BUDGET_SECONDS = 3.0


pytestmark = pytest.mark.performance


def _filters(perf_dataset, period) -> KPIFilters:
    return KPIFilters(
        period=Period(start=period["start"], end=period["end"]),
        scope=Scope(),
        formula_version="formula-v1",
        asset_dataset_version=perf_dataset["asset_dataset_version"],
        mttr_mode=MTTRMode.REPAIR,
    )


def test_perf_dashboard_composite_under_3s(
    perf_dataset, perf_baseline_period, record_property
):
    """Composite of dashboard analytics calls finishes <3 s."""

    svc = AnalyticsQueryService(parquet_root=perf_dataset["parquet_root"])
    filters = _filters(perf_dataset, perf_baseline_period)
    dv = perf_dataset["dataset_version"]

    # Warmup: first call pays the DuckDB-connect + view-register cost.
    # A real dashboard sees this only on cold-cache load, not on
    # subsequent navigation. The 3 s NFR is for steady state.
    svc.get_mtbf(filters, dataset_version=dv)

    timings: dict = {}
    t0 = time.perf_counter()

    t = time.perf_counter()
    svc.get_mtbf(filters, dataset_version=dv)
    timings["mtbf"] = time.perf_counter() - t

    t = time.perf_counter()
    svc.get_mttr(filters, dataset_version=dv)
    timings["mttr"] = time.perf_counter() - t

    t = time.perf_counter()
    svc.get_lambda(filters, dataset_version=dv)
    timings["lambda"] = time.perf_counter() - t

    t = time.perf_counter()
    svc.get_pareto_by_system(filters, dataset_version=dv)
    timings["pareto_by_system"] = time.perf_counter() - t

    t = time.perf_counter()
    svc.get_trend_by_month(filters, dataset_version=dv)
    timings["trend_by_month"] = time.perf_counter() - t

    total = time.perf_counter() - t0

    record_property("perf_dashboard_total_seconds", total)
    record_property("perf_dashboard_per_call_seconds", timings)

    assert total < _DASHBOARD_BUDGET_SECONDS, (
        f"Dashboard composite {total:.2f}s exceeds NFR budget "
        f"{_DASHBOARD_BUDGET_SECONDS:.1f}s. Per-call: {timings}"
    )
