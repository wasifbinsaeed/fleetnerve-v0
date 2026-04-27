"""Cold recompute engine (services.recompute).

Triggered after a successful ingestion (per ADR-001). Validates the freshly
written Parquet dataset, runs lightweight pre-aggregations, and registers
the snapshot in PostgreSQL. KPIs are NOT computed here — they live in
services.analytics.
"""

from services.recompute.cold_recompute import (
    EmptyDatasetError,
    InMemorySnapshotRegistry,
    MissingColumnsError,
    PostgresSnapshotRegistry,
    RecomputeError,
    SnapshotRecord,
    SnapshotRegistry,
    cold_recompute,
)

__all__ = [
    "cold_recompute",
    "SnapshotRecord",
    "SnapshotRegistry",
    "InMemorySnapshotRegistry",
    "PostgresSnapshotRegistry",
    "RecomputeError",
    "EmptyDatasetError",
    "MissingColumnsError",
]
