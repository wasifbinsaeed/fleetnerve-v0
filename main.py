"""FleetNerve backend entry point.

Wires the ingestion + analytics routers, configures both modules at
startup, mounts CORS for the local SvelteKit dev server, and runs Uvicorn
on port 8000.

Run:

    python main.py

Environment variables (optional — defaults shown):

    FLEETNERVE_DATA_DIR        ./data
    FLEETNERVE_RAW_STORE_DIR   <FLEETNERVE_DATA_DIR>/raw
    FLEETNERVE_PARQUET_DIR     <FLEETNERVE_DATA_DIR>/parquet
    FLEETNERVE_HOST            127.0.0.1
    FLEETNERVE_PORT            8000
    FLEETNERVE_FORMULA_VERSION formula-v1
"""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api.routes import analytics as analytics_routes
from api.routes import ingest as ingest_routes
from services.analytics_query_service import AnalyticsQueryService
from services.recompute import InMemorySnapshotRegistry

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger("fleetnerve")


# Local SvelteKit dev server. 127.0.0.1 and localhost are distinct origins
# in CORS land — both are listed so either form works during development.
_DEV_FRONTEND_ORIGINS = (
    "http://127.0.0.1:5173",
    "http://localhost:5173",
)

# Singletons created at startup, closed at shutdown. Held at module scope
# so the lifespan handler can reach both ends of the lifecycle.
_analytics_service: AnalyticsQueryService | None = None


def _resolve_data_dirs() -> tuple[Path, Path]:
    base = Path(os.environ.get("FLEETNERVE_DATA_DIR", "data")).resolve()
    raw = Path(
        os.environ.get("FLEETNERVE_RAW_STORE_DIR", base / "raw")
    ).resolve()
    parquet = Path(
        os.environ.get("FLEETNERVE_PARQUET_DIR", base / "parquet")
    ).resolve()
    raw.mkdir(parents=True, exist_ok=True)
    parquet.mkdir(parents=True, exist_ok=True)
    return raw, parquet


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Configure both routers at startup; release resources at shutdown."""

    global _analytics_service

    raw_dir, parquet_dir = _resolve_data_dirs()
    formula_version = os.environ.get(
        "FLEETNERVE_FORMULA_VERSION", "formula-v1"
    )

    # Snapshot registry. v0 default is in-memory; production swaps in
    # PostgresSnapshotRegistry by editing this line (no other code changes).
    snapshot_registry = InMemorySnapshotRegistry()

    # Wire ingestion router.
    ingest_routes.configure_ingestion(
        ingest_routes.IngestionConfig(
            raw_store_root=raw_dir,
            parquet_root=parquet_dir,
            snapshot_registry=snapshot_registry,
            formula_version=formula_version,
        )
    )

    # Wire analytics router.
    _analytics_service = AnalyticsQueryService(parquet_dir)
    analytics_routes.set_analytics_service(_analytics_service)

    logger.info(
        "fleetnerve startup: raw=%s parquet=%s formula_version=%s",
        raw_dir, parquet_dir, formula_version,
    )

    try:
        yield
    finally:
        if _analytics_service is not None:
            _analytics_service.close()
            _analytics_service = None
        logger.info("fleetnerve shutdown complete")


app = FastAPI(
    title="FleetNerve API",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(_DEV_FRONTEND_ORIGINS),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)

app.include_router(ingest_routes.router)
app.include_router(analytics_routes.router)


@app.get("/health", tags=["meta"])
def health() -> dict:
    return {"status": "ok"}


if __name__ == "__main__":
    import uvicorn

    host = os.environ.get("FLEETNERVE_HOST", "127.0.0.1")
    port = int(os.environ.get("FLEETNERVE_PORT", "8000"))
    uvicorn.run("main:app", host=host, port=port, reload=False)
