"""Perf NFR: analytics query response < 500 ms.

Per AGENT_RULES §9.5 / locked NFR set: a single KPI query against a
representative-scale dataset (~50k WO) must return inside 500 ms on
the canonical reference machine.

Methodology:
    - Build the service against the session-scoped synthetic dataset.
    - Warm DuckDB once (first call pays connection + view registration
      cost). The NFR governs subsequent steady-state calls — that is
      what the dashboard actually experiences.
    - Take the median of 5 successive calls. Median is more honest
      than min for steady-state SLO assertions: it reflects the value
      a user typically sees, not the best a CPU has ever felt.
"""

from __future__ import annotations

import statistics
import time

import pytest

from services.analytics_query_service import (
    AnalyticsQueryService,
    KPIFilters,
    Period,
    Scope,
)


_QUERY_BUDGET_SECONDS = 0.500
_WARMUP_RUNS = 1
_MEASURED_RUNS = 5


pytestmark = pytest.mark.performance


def _service(perf_dataset) -> AnalyticsQueryService:
    return AnalyticsQueryService(parquet_root=perf_dataset["parquet_root"])


def _filters(perf_dataset, perf_baseline_period) -> KPIFilters:
    return KPIFilters(
        period=Period(
            start=perf_baseline_period["start"],
            end=perf_baseline_period["end"],
        ),
        scope=Scope(),
        formula_version="formula-v1",
        asset_dataset_version=perf_dataset["asset_dataset_version"],
    )


def test_perf_mtbf_query_under_500ms(perf_dataset, perf_baseline_period, record_property):
    """Steady-state MTBF query on a 50k WO snapshot finishes <500 ms."""

    svc = _service(perf_dataset)
    filters = _filters(perf_dataset, perf_baseline_period)
    dv = perf_dataset["dataset_version"]

    for _ in range(_WARMUP_RUNS):
        svc.get_mtbf(filters, dataset_version=dv)

    samples: list = []
    for _ in range(_MEASURED_RUNS):
        t0 = time.perf_counter()
        svc.get_mtbf(filters, dataset_version=dv)
        samples.append(time.perf_counter() - t0)

    median = statistics.median(samples)
    p_max = max(samples)
    record_property("perf_query_mtbf_median_seconds", median)
    record_property("perf_query_mtbf_max_seconds", p_max)
    record_property("perf_query_mtbf_samples", samples)
    assert median < _QUERY_BUDGET_SECONDS, (
        f"MTBF median {median*1000:.1f} ms exceeds NFR budget "
        f"{_QUERY_BUDGET_SECONDS*1000:.0f} ms (samples: {samples})"
    )
