"""Perf NFR: cold recompute < 60 s.

Per AGENT_RULES §9.5 / locked NFR set: a full cold recompute on a
representative-scale dataset (~50k WO) must complete inside 60 s on
the canonical reference machine. Cold recompute is the post-ingestion
materialisation step; if it slips, every newly ingested snapshot gets
queryable later than dashboards expect.

This is a single-shot measurement (no warmup): cold recompute itself
is the first thing that runs after a fresh ingest, so "first run"
timing IS the steady-state behaviour from the user's perspective.
"""

from __future__ import annotations

import time

import pytest

from services.recompute import InMemorySnapshotRegistry
from services.recompute.cold_recompute import cold_recompute


_RECOMPUTE_BUDGET_SECONDS = 60.0


pytestmark = pytest.mark.performance


def test_perf_cold_recompute_under_60s(perf_dataset, record_property):
    """Cold recompute over a 50k WO snapshot finishes <60 s."""

    registry = InMemorySnapshotRegistry()

    t0 = time.perf_counter()
    result = cold_recompute(
        parquet_root=perf_dataset["parquet_root"],
        dataset_version=perf_dataset["dataset_version"],
        entity="work_order",
        registry=registry,
    )
    elapsed = time.perf_counter() - t0

    record_property("perf_cold_recompute_seconds", elapsed)
    record_property("perf_cold_recompute_status", result.get("status"))
    record_property("perf_cold_recompute_row_count", result.get("row_count"))
    record_property("perf_dataset_row_count", perf_dataset["row_count"])

    assert result.get("status") == "READY", (
        f"cold_recompute did not reach READY: {result}"
    )
    assert elapsed < _RECOMPUTE_BUDGET_SECONDS, (
        f"cold_recompute {elapsed:.2f}s exceeds NFR budget "
        f"{_RECOMPUTE_BUDGET_SECONDS:.0f}s for {perf_dataset['row_count']} rows"
    )
