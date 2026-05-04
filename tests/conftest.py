"""pytest configuration shared across the test suite."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from typing import Iterator

import pytest

# Make the repo root importable regardless of how pytest is invoked.
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture
def app_client() -> Iterator:
    """A fresh FastAPI app + TestClient backed by an isolated tmp dir.

    Each test gets its own raw_store/parquet roots and an in-memory
    snapshot registry, so tests cannot leak data into each other.
    """

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.routes.ingest import (
        IngestionConfig, configure_ingestion, router,
    )
    from services.recompute import InMemorySnapshotRegistry

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(os.path.realpath(tmp))
        configure_ingestion(IngestionConfig(
            raw_store_root=tmp_path / "raw",
            parquet_root=tmp_path / "parquet",
            snapshot_registry=InMemorySnapshotRegistry(),
        ))
        app = FastAPI()
        app.include_router(router)
        yield TestClient(app, raise_server_exceptions=False)
