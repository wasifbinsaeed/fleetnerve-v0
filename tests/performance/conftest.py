"""Performance-test fixtures.

Session-scoped: the synthetic 50k WO Parquet dataset is built once per
``pytest -m performance`` invocation and reused across every perf test.
Generation alone runs in the low single-digit seconds; we don't pay it
per-test.

All fixtures persist beneath ``tmp_path_factory`` and are cleaned up by
pytest's normal session teardown — perf runs leave no debris.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

import pytest

from services.ingestion.parquet_writer import (
    DatasetMetadata,
    ParquetWriter,
    generate_dataset_version,
)
from schemas.canonical_v1 import SCHEMA_VERSION

from tests.performance._synth import (
    chunked,
    generate_assets,
    generate_work_orders,
)


# Default scale: 50k WO. Configurable via PERF_WO_COUNT env so a CI tier
# can dial up to 360k for a release-gate run without code changes.
_DEFAULT_WO_COUNT = 50_000
_WRITE_BATCH_SIZE = 5_000


def _wo_count() -> int:
    raw = os.environ.get("PERF_WO_COUNT")
    if raw is None:
        return _DEFAULT_WO_COUNT
    try:
        n = int(raw)
    except ValueError as exc:
        raise pytest.UsageError(
            f"PERF_WO_COUNT={raw!r} is not an integer"
        ) from exc
    if n < 1_000:
        raise pytest.UsageError(
            f"PERF_WO_COUNT={n} is below the harness floor (1000) — "
            f"results would not be representative."
        )
    return n


@pytest.fixture(scope="session")
def perf_wo_count() -> int:
    return _wo_count()


@pytest.fixture(scope="session")
def perf_dataset(
    tmp_path_factory: pytest.TempPathFactory, perf_wo_count: int
) -> Iterator[dict]:
    """Materialise a synthetic ``work_order`` dataset on disk.

    Yields::

        {
            "parquet_root": Path,
            "dataset_version": str,           # WO snapshot
            "asset_dataset_version": str,     # Asset snapshot
            "row_count": int,                 # WO row count
            "asset_row_count": int,
            "build_seconds": float,
        }

    The Parquet layout is the same one production uses (ADR-002, time-
    partitioned by year/month under a ``dataset_version=`` directory),
    so timing measurements taken against this fixture transfer 1:1 to
    real ingest output.

    Both WO and Asset snapshots are written here because every analytics
    KPI joins the asset reference table; perf realism requires real
    rows on both sides of the join.
    """

    import time

    parquet_root = tmp_path_factory.mktemp("perf_parquet")
    writer = ParquetWriter(parquet_root)
    ingestion_timestamp = datetime.now(timezone.utc)

    # --- WO snapshot --------------------------------------------------
    wo_dv = generate_dataset_version()
    wo_metadata = DatasetMetadata(
        schema_version=SCHEMA_VERSION,
        dataset_version=wo_dv,
        ingestion_timestamp=ingestion_timestamp,
        formula_version="formula-v1",
    )

    t0 = time.perf_counter()
    rows = 0
    for chunk in chunked(generate_work_orders(perf_wo_count), _WRITE_BATCH_SIZE):
        result = writer.write(chunk, metadata=wo_metadata)
        rows += result.rows_written

    # --- Asset snapshot (separate dataset_version) -------------------
    asset_dv = generate_dataset_version()
    # generate_dataset_version() can collide on the second; force a
    # distinct timestamp suffix by waiting one second only when needed.
    if asset_dv == wo_dv:
        time.sleep(1.0)
        asset_dv = generate_dataset_version()
    asset_metadata = DatasetMetadata(
        schema_version=SCHEMA_VERSION,
        dataset_version=asset_dv,
        ingestion_timestamp=ingestion_timestamp,
    )
    asset_records = generate_assets()
    asset_rows = 0
    for chunk in chunked(asset_records, _WRITE_BATCH_SIZE):
        result = writer.write(chunk, metadata=asset_metadata)
        asset_rows += result.rows_written

    build_seconds = time.perf_counter() - t0

    yield {
        "parquet_root": Path(parquet_root),
        "dataset_version": wo_dv,
        "asset_dataset_version": asset_dv,
        "row_count": rows,
        "asset_row_count": asset_rows,
        "build_seconds": build_seconds,
    }


# ---------------------------------------------------------------------------
# Per-test timing capture: emit a compact summary at session end so a
# perf run prints its own baseline table without extra tooling.
# ---------------------------------------------------------------------------


_PERF_RECORDS: list = []


def pytest_runtest_logreport(report):
    if report.when != "call":
        return
    if not report.user_properties:
        return
    interesting = {
        k: v for k, v in report.user_properties if k.startswith("perf_")
    }
    if interesting:
        _PERF_RECORDS.append((report.nodeid, interesting))


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    if not _PERF_RECORDS:
        return
    terminalreporter.section("perf baseline")
    for nodeid, props in _PERF_RECORDS:
        terminalreporter.write_line(nodeid)
        for k, v in props.items():
            if isinstance(v, float):
                terminalreporter.write_line(f"  {k}: {v*1000:.1f} ms"
                                            if "seconds" in k
                                            else f"  {k}: {v}")
            else:
                terminalreporter.write_line(f"  {k}: {v}")


@pytest.fixture(scope="session")
def perf_baseline_period():
    """Span that includes ~all synthetic data with a small head/tail
    margin, so window-based filters (MTBF, MTTR) see representative
    volumes rather than degenerate empty windows."""

    return {
        "start": datetime(2024, 12, 1, tzinfo=timezone.utc),
        "end": datetime(2026, 1, 31, tzinfo=timezone.utc),
    }
