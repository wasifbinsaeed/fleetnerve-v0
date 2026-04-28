"""FastAPI ingestion router.

Thin orchestration layer over the existing ingestion + recompute services.
Owns no business logic, no SQL, and no KPI calculation. Every step is
delegated to:

    - services.ingestion.raw_store           (Stage 1)
    - services.ingestion.adapter_mapper      (Stage 2)
    - services.ingestion.normalizer          (Stage 3)
    - services.ingestion.parquet_writer      (Stage 4)
    - services.recompute.cold_recompute      (post-ingest)

Endpoints (mounted under ``/api`` by the application):

    POST /api/ingest/preview            — raw_store + mapper, returns headers
    POST /api/ingest/commit             — full pipeline + cold_recompute
    GET  /api/ingest/status/{upload_id} — status of an ongoing/completed upload
    GET  /api/admin/recent-activity     — recent uploads (in-memory)

Wire-up:

    from api.routes.ingest import router, configure_ingestion
    configure_ingestion(IngestionConfig(...))
    app.include_router(router)
"""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Literal, Optional

from fastapi import (
    APIRouter,
    File,
    Form,
    HTTPException,
    Path as PathParam,
    Request,
    UploadFile,
    status,
)
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from schemas.canonical_v1 import SCHEMA_VERSION
from services.ingestion import (
    AdapterMapper,
    DatasetMetadata,
    Normalizer,
    ParquetWriter,
    RawStore,
)
from services.ingestion.parquet_writer import generate_dataset_version
from services.recompute import (
    EmptyDatasetError,
    MissingColumnsError,
    SnapshotRegistry,
    cold_recompute,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["ingestion"])


# ---------------------------------------------------------------------------
# Module-level configuration
# ---------------------------------------------------------------------------


_ENTITIES = ("work_order", "fracas", "asset", "failure_code", "pm_schedule")
EntityLiteral = Literal[
    "work_order", "fracas", "asset", "failure_code", "pm_schedule"
]
PreviewEntityLiteral = Literal["work_order", "fracas", "asset"]


_MB = 1024 * 1024
_DEFAULT_MAX_UPLOAD_BYTES = 100 * _MB  # spec §8.5
_DEFAULT_RATE_LIMIT_PER_HOUR = 5  # spec §8.3 / EP-02-US-014
_RATE_WINDOW_SECONDS = 3600


@dataclass
class IngestionConfig:
    """Runtime wiring for the ingestion router.

    Set once at application startup via ``configure_ingestion(...)``. Tests
    may swap it mid-flight by calling ``configure_ingestion`` again with a
    different config.
    """

    raw_store_root: Path
    parquet_root: Path
    snapshot_registry: SnapshotRegistry
    formula_version: str = "formula-v1"
    rejection_threshold_pct: float = 10.0
    activity_history: int = 50
    # spec §8.5 — file type allow-list is .csv only and max size 100 MB.
    max_upload_bytes: int = _DEFAULT_MAX_UPLOAD_BYTES
    # spec §8.3 / EP-02-US-014 — Uploads: 5 per user per hour.
    upload_rate_limit_per_hour: int = _DEFAULT_RATE_LIMIT_PER_HOUR
    # Whether /preview consumes rate budget. Defaults to False so analysts
    # can iterate on column mappings freely; /commit always counts.
    rate_limit_preview: bool = False


_config: Optional[IngestionConfig] = None
_activity_lock = threading.Lock()
_activity: deque = deque(maxlen=50)
_status_table: dict = {}
# raw_id → upload_id alias map. Transitional: lets the existing frontend
# (which poll-tracks by raw_id, per the EP-02-EP-03 deviation note) keep
# working until it's updated to use the upload_id returned by /commit.
# Remove once the frontend is on the new contract.
_status_aliases: dict = {}


class _RateLimiter:
    """Sliding-window rate limiter, in-memory, thread-safe.

    Per spec §8.3 / EP-02-US-014: 5 uploads per user per hour. Implemented
    as a per-key deque of monotonic timestamps; expired entries are pruned
    at check time. Suitable for a single-process v0 deployment; production
    should swap for a Redis-backed counter.
    """

    def __init__(self, limit: int, window_seconds: int) -> None:
        self._limit = limit
        self._window = window_seconds
        self._events: dict = defaultdict(deque)
        self._lock = threading.Lock()

    def check_and_record(self, key: str) -> None:
        if self._limit <= 0:
            return
        now = time.monotonic()
        cutoff = now - self._window
        with self._lock:
            dq = self._events[key]
            while dq and dq[0] < cutoff:
                dq.popleft()
            if len(dq) >= self._limit:
                retry_after = max(1, int(dq[0] + self._window - now) + 1)
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=(
                        f"Upload rate limit exceeded ({self._limit} per "
                        f"hour). Retry after ~{retry_after}s."
                    ),
                    headers={"Retry-After": str(retry_after)},
                )
            dq.append(now)

    def reset(self) -> None:
        with self._lock:
            self._events.clear()


_rate_limiter: Optional[_RateLimiter] = None


def configure_ingestion(cfg: IngestionConfig) -> None:
    """Bind the ingestion configuration. Call once at app startup."""

    global _config, _activity, _rate_limiter
    _config = cfg
    with _activity_lock:
        _activity = deque(_activity, maxlen=cfg.activity_history)
    _rate_limiter = _RateLimiter(
        limit=cfg.upload_rate_limit_per_hour,
        window_seconds=_RATE_WINDOW_SECONDS,
    )


def _get_config() -> IngestionConfig:
    if _config is None:
        raise RuntimeError(
            "Ingestion router not configured. "
            "Call api.routes.ingest.configure_ingestion(...) at startup."
        )
    return _config


def _check_upload_size(
    file: UploadFile, request: Request, max_bytes: int
) -> None:
    """Enforce spec §8.5 100 MB cap before any byte hits the disk.

    Order of evidence:
      1. ``UploadFile.size`` — populated by Starlette when the stream is
         fully buffered (most common case for multipart form bodies).
      2. ``Content-Length`` request header — present whenever the client
         honestly declares the payload size.

    If neither is available, this guard cannot fire deterministically; the
    raw_store layer caps actual bytes written by the OS-level upload limit
    of the surrounding application (e.g. nginx ``client_max_body_size``).
    """

    declared = getattr(file, "size", None)
    if declared is not None and declared > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=(
                f"Upload exceeds {max_bytes // _MB} MB cap "
                f"(declared {declared} bytes, spec §8.5)"
            ),
        )
    cl = request.headers.get("content-length")
    if cl is not None:
        try:
            cl_int = int(cl)
        except ValueError:
            return
        if cl_int > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=(
                    f"Upload exceeds {max_bytes // _MB} MB cap "
                    f"(Content-Length {cl_int}, spec §8.5)"
                ),
            )


def _check_rate_limit(uploaded_by: str, *, count_this_request: bool) -> None:
    if not count_this_request or _rate_limiter is None:
        return
    _rate_limiter.check_and_record(f"upload:{uploaded_by}")


# ---------------------------------------------------------------------------
# Pydantic response models
# ---------------------------------------------------------------------------


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PreviewResponse(_Strict):
    detected_columns: list
    sample_rows: list
    detected_type: PreviewEntityLiteral
    detected_mapping: dict
    unmapped_headers: list
    raw_id: str


class CommitResponse(_Strict):
    upload_id: str
    dataset_version: str
    status: Literal["READY"]
    row_count: int
    rejected_count: int
    duration_ms: int


class StatusResponse(_Strict):
    upload_id: str
    step: Literal["upload", "processing", "recompute", "done", "failed"]
    progress: int = Field(..., ge=0, le=100)
    dataset_version: Optional[str] = None
    error: Optional[str] = None


class ActivityEntry(_Strict):
    upload_id: str
    dataset_version: Optional[str]
    type: EntityLiteral
    status: Literal["success", "failed", "processing"]
    row_count: Optional[int] = None
    rejected_count: Optional[int] = None
    timestamp: datetime
    uploaded_by: Optional[str] = None


# ---------------------------------------------------------------------------
# Internal helpers (orchestration only)
# ---------------------------------------------------------------------------


_PREVIEW_SAMPLE_LIMIT = 10


def _detect_entity(headers: Iterable[str]) -> tuple:
    """Pick the entity family whose alias table covers the most headers.

    Returns (family, mapping, unmapped). Limited to the three primary
    transactional/reference families exposed by the preview endpoint.
    """

    headers = list(headers)
    best: Optional[tuple] = None
    for family in ("work_order", "fracas", "asset"):
        mapper = AdapterMapper(family)
        mapping, unmapped = mapper.resolve_headers(headers)
        score = len(mapping)
        if best is None or score > best[0]:
            best = (score, family, mapping, unmapped)
    assert best is not None
    return best[1], best[2], best[3]


def _record_activity(entry: ActivityEntry) -> None:
    with _activity_lock:
        _activity.appendleft(entry)


def _set_status(
    upload_id: str,
    step: str,
    progress: int,
    *,
    dataset_version: Optional[str] = None,
    error: Optional[str] = None,
) -> None:
    _status_table[upload_id] = {
        "upload_id": upload_id,
        "step": step,
        "progress": progress,
        "dataset_version": dataset_version,
        "error": error,
    }


def _validation_error(exc: ValidationError) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail=exc.errors(),
    )


def _ensure_csv(filename: Optional[str]) -> None:
    """spec §8.5: file type allow-list is .csv only for MVP."""

    if not filename or not filename.lower().endswith(".csv"):
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Only .csv files are accepted (spec §8.5)",
        )


# ---------------------------------------------------------------------------
# POST /api/ingest/preview
# ---------------------------------------------------------------------------


@router.post(
    "/ingest/preview",
    response_model=PreviewResponse,
    status_code=status.HTTP_200_OK,
)
def preview_upload(
    request: Request,
    file: UploadFile = File(..., description="CSV file to preview"),
    uploaded_by: str = Form(
        ..., description="User identifier for audit trail (spec §7.4)"
    ),
) -> PreviewResponse:
    """Raw-store the upload and run the mapper. No normalisation, no write.

    Returns the first ``_PREVIEW_SAMPLE_LIMIT`` rows mapped to canonical
    field names, the auto-detected entity family, and the resolved
    header mapping for the frontend to confirm.
    """

    _ensure_csv(file.filename)
    cfg = _get_config()
    _check_upload_size(file, request, cfg.max_upload_bytes)
    _check_rate_limit(uploaded_by, count_this_request=cfg.rate_limit_preview)

    store = RawStore(cfg.raw_store_root)
    try:
        stored = store.store(
            file.file,
            file_family="preview",
            original_filename=file.filename or "upload.csv",
            uploaded_by=uploaded_by,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except OSError as exc:
        logger.exception("preview: raw_store failed")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to persist upload: {exc}",
        ) from exc

    # Read headers using a tiny non-mapping pass first, then re-map per
    # detected entity. Cheap because adapter_mapper is header-only.
    try:
        with store.open_text(stored) as fh:
            probe = AdapterMapper("work_order").map_csv(fh)
    except UnicodeDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"CSV decode error: {exc}",
        ) from exc

    headers = probe.detected_headers
    if not headers:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="CSV has no header row",
        )

    detected_type, mapping, unmapped = _detect_entity(headers)

    # Re-map the rows under the detected family so sample_rows surfaces
    # the canonical field names the frontend will work with.
    with store.open_text(stored) as fh:
        result = AdapterMapper(detected_type).map_csv(fh)

    sample_rows = [r.data for r in result.rows[:_PREVIEW_SAMPLE_LIMIT]]

    return PreviewResponse(
        detected_columns=headers,
        sample_rows=sample_rows,
        detected_type=detected_type,
        detected_mapping=result.mapping,
        unmapped_headers=result.unmapped_headers,
        raw_id=stored.raw_id,
    )


# ---------------------------------------------------------------------------
# POST /api/ingest/commit
# ---------------------------------------------------------------------------


@router.post(
    "/ingest/commit",
    response_model=CommitResponse,
    status_code=status.HTTP_201_CREATED,
)
def commit_upload(
    request: Request,
    file: UploadFile = File(..., description="CSV file to ingest"),
    entity: EntityLiteral = Form(
        ..., description="Canonical entity family"
    ),
    mapping: str = Form(
        "{}",
        description=(
            "JSON object mapping source-column names to canonical field "
            "names. Empty object falls back to alias auto-detection."
        ),
    ),
    uploaded_by: str = Form(
        ..., description="User identifier for audit trail (spec §7.4)"
    ),
) -> CommitResponse:
    """Run the full pipeline: raw_store → adapter_mapper → normalizer →
    parquet_writer → cold_recompute. Reject if rejection rate ≥ threshold.
    """

    _ensure_csv(file.filename)
    cfg = _get_config()
    _check_upload_size(file, request, cfg.max_upload_bytes)
    _check_rate_limit(uploaded_by, count_this_request=True)
    upload_id = uuid.uuid4().hex
    started_at = datetime.now(timezone.utc)

    try:
        override_mapping = json.loads(mapping) if mapping else {}
        if not isinstance(override_mapping, dict):
            raise ValueError("mapping must be a JSON object")
    except (json.JSONDecodeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid mapping payload: {exc}",
        ) from exc

    _set_status(upload_id, "upload", 5)
    activity_entry = ActivityEntry(
        upload_id=upload_id,
        dataset_version=None,
        type=entity,
        status="processing",
        timestamp=started_at,
        uploaded_by=uploaded_by,
    )
    _record_activity(activity_entry)

    # ----- Stage 1: raw_store -----
    store = RawStore(cfg.raw_store_root)
    try:
        stored = store.store(
            file.file,
            file_family=entity,
            original_filename=file.filename or "upload.csv",
            uploaded_by=uploaded_by,
        )
    except ValueError as exc:
        _finalize_failure(upload_id, activity_entry, str(exc))
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except OSError as exc:
        _finalize_failure(upload_id, activity_entry, str(exc))
        logger.exception("commit: raw_store failed")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to persist upload: {exc}",
        ) from exc

    # Register raw_id → upload_id alias so legacy callers polling status
    # with raw_id (per EP-02-EP-03 deviation note) continue to work.
    _status_aliases[stored.raw_id] = upload_id

    _set_status(upload_id, "processing", 30)

    # ----- Stage 2: adapter_mapper -----
    try:
        mapper = AdapterMapper(entity, override_mapping=override_mapping)
        with store.open_text(stored) as fh:
            mapping_result = mapper.map_csv(fh)
    except ValueError as exc:
        _finalize_failure(upload_id, activity_entry, str(exc))
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except UnicodeDecodeError as exc:
        _finalize_failure(upload_id, activity_entry, str(exc))
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"CSV decode error: {exc}",
        ) from exc

    # ----- Stage 3: normalizer -----
    norm = Normalizer(entity)
    n_result = norm.normalize(mapping_result.rows)
    total_rows = n_result.total_rows
    rejected_count = n_result.rejected_rows

    # spec §1.9 validation rule: ≥ threshold of rows rejected → reject upload
    if total_rows == 0 or (
        rejected_count / max(total_rows, 1) * 100.0
        >= cfg.rejection_threshold_pct
    ):
        # Still persist the rejection log for audit even though we abort.
        try:
            n_result.persist_rejections(
                cfg.parquet_root,
                dataset_version=f"rejected-{upload_id}",
                raw_id=stored.raw_id,
                source_filename=stored.original_filename,
            )
        except Exception:
            logger.exception("commit: failed to persist rejection log")

        msg = (
            f"Upload rejected: {rejected_count}/{total_rows} rows failed "
            f"validation (threshold {cfg.rejection_threshold_pct}%)"
        )
        _finalize_failure(upload_id, activity_entry, msg)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=msg
        )

    # ----- Stage 4: parquet_writer -----
    dataset_version = generate_dataset_version()
    metadata = DatasetMetadata(
        schema_version=SCHEMA_VERSION,
        dataset_version=dataset_version,
        ingestion_timestamp=started_at,
        formula_version=cfg.formula_version,
    )
    writer = ParquetWriter(cfg.parquet_root)
    try:
        write_result = writer.write(n_result.records, metadata=metadata)
    except ValueError as exc:
        _finalize_failure(upload_id, activity_entry, str(exc))
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    except Exception as exc:
        _finalize_failure(upload_id, activity_entry, str(exc))
        logger.exception("commit: parquet_writer failed")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Parquet write failed: {exc}",
        ) from exc

    # Persist rejection log alongside the dataset (always, per audit policy).
    try:
        n_result.persist_rejections(
            cfg.parquet_root,
            dataset_version=dataset_version,
            raw_id=stored.raw_id,
            source_filename=stored.original_filename,
        )
    except Exception:
        logger.exception("commit: failed to persist rejection log")

    _set_status(upload_id, "recompute", 70, dataset_version=dataset_version)

    # ----- Stage 5: cold_recompute -----
    try:
        recompute_out = cold_recompute(
            parquet_root=cfg.parquet_root,
            dataset_version=dataset_version,
            entity=entity,
            schema_version=SCHEMA_VERSION,
            formula_version=cfg.formula_version,
            ingestion_timestamp=started_at,
            registry=cfg.snapshot_registry,
        )
    except (EmptyDatasetError, MissingColumnsError) as exc:
        _finalize_failure(upload_id, activity_entry, str(exc))
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    except Exception as exc:
        _finalize_failure(upload_id, activity_entry, str(exc))
        logger.exception("commit: cold_recompute failed")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Cold recompute failed: {exc}",
        ) from exc

    duration_ms = recompute_out["duration_ms"]
    row_count = write_result.rows_written

    _set_status(
        upload_id, "done", 100, dataset_version=dataset_version,
    )
    _replace_activity(
        activity_entry,
        ActivityEntry(
            upload_id=upload_id,
            dataset_version=dataset_version,
            type=entity,
            status="success",
            row_count=row_count,
            rejected_count=rejected_count,
            timestamp=started_at,
            uploaded_by=uploaded_by,
        ),
    )

    try:
        return CommitResponse(
            upload_id=upload_id,
            dataset_version=dataset_version,
            status="READY",
            row_count=row_count,
            rejected_count=rejected_count,
            duration_ms=duration_ms,
        )
    except ValidationError as exc:
        raise _validation_error(exc)


def _finalize_failure(
    upload_id: str, original: ActivityEntry, error: str
) -> None:
    _set_status(upload_id, "failed", 100, error=error)
    _replace_activity(
        original,
        ActivityEntry(
            upload_id=original.upload_id,
            dataset_version=original.dataset_version,
            type=original.type,
            status="failed",
            row_count=None,
            rejected_count=None,
            timestamp=original.timestamp,
            uploaded_by=original.uploaded_by,
        ),
    )


def _replace_activity(
    original: ActivityEntry, replacement: ActivityEntry
) -> None:
    """Swap an in-flight (status='processing') entry for its terminal state."""

    with _activity_lock:
        for i, entry in enumerate(_activity):
            if entry.upload_id == original.upload_id:
                _activity[i] = replacement
                return
        _activity.appendleft(replacement)


# ---------------------------------------------------------------------------
# GET /api/ingest/status/{upload_id}
# ---------------------------------------------------------------------------


@router.get("/ingest/status/{upload_id}", response_model=StatusResponse)
def upload_status(
    upload_id: str = PathParam(
        ..., min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$"
    ),
) -> StatusResponse:
    """Return the latest known status for an upload.

    v0 has no background workers — uploads complete inside the /commit
    request, so this endpoint typically reports either ``done`` or
    ``failed``. The intermediate ``upload``/``processing``/``recompute``
    states exist for forward compatibility with a future async pipeline.

    Backward-compat: legacy callers (per EP-02-EP-03 deviation note) poll
    with the commit-time ``raw_id`` instead of ``upload_id``. The lookup
    falls back through ``_status_aliases`` for those cases. Remove the
    fallback once the frontend is on the new contract.
    """

    record = _status_table.get(upload_id)
    if record is None:
        aliased_id = _status_aliases.get(upload_id)
        if aliased_id is not None:
            record = _status_table.get(aliased_id)
            if record is not None:
                # Telemetry for the deprecation window. Once this PR
                # merges and these warnings stop appearing in logs, the
                # alias map and the fallback below can be removed.
                logger.warning(
                    json.dumps(
                        {
                            "event": "status_polled_with_raw_id",
                            "raw_id": upload_id,
                            "resolved_upload_id": aliased_id,
                            "note": (
                                "deprecated; clients must poll with "
                                "upload_id from the /commit response"
                            ),
                        }
                    )
                )
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"upload_id {upload_id!r} not found",
        )
    return StatusResponse(**record)


# ---------------------------------------------------------------------------
# GET /api/admin/recent-activity
# ---------------------------------------------------------------------------


@router.get(
    "/admin/recent-activity",
    response_model=list,
)
def recent_activity(limit: int = 25) -> list:
    """Recent uploads, newest first. In-memory ring buffer for v0.

    Production deployment should back this with the upload-history table
    (spec §7.3); the router contract stays the same.
    """

    if limit < 1 or limit > 200:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="limit must be in [1, 200]",
        )
    with _activity_lock:
        snapshot = list(_activity)[:limit]
    return snapshot


__all__ = [
    "router",
    "configure_ingestion",
    "IngestionConfig",
    "PreviewResponse",
    "CommitResponse",
    "StatusResponse",
    "ActivityEntry",
]
