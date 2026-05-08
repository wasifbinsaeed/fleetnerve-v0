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

import csv
import json
import logging
import threading
import time
import uuid
from collections import OrderedDict, defaultdict, deque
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
from services.ingestion.derive_line import apply_derive_line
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


_ENTITIES = (
    "work_order", "fracas", "asset",
    "failure_code", "pm_schedule", "system_mapping",
)
EntityLiteral = Literal[
    "work_order", "fracas", "asset",
    "failure_code", "pm_schedule", "system_mapping",
]
PreviewEntityLiteral = Literal["work_order", "fracas", "asset"]

# EP-02-US-019: reference-data entities require an all-or-nothing commit
# (per OR-001 / ADR-005 D-5: reference data must be perfect, no 10%
# rejection threshold). Any rejection fails the entire upload. Composite
# uniqueness is enforced separately, before write.
_ZERO_REJECTION_ENTITIES: frozenset = frozenset({"system_mapping"})

# EP-02-US-019: per-entity composite uniqueness keys. If a row's key
# tuple appears more than once in a single upload, the upload is
# rejected before any Parquet write.
_COMPOSITE_UNIQUENESS_KEYS: dict = {
    "system_mapping": ("person_group", "owner_group"),
}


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


@dataclass(frozen=True)
class _PreviewEntry:
    """An in-flight preview's bookkeeping. Created by /preview, consumed by
    /commit. Holds enough state to re-open the stored file and reattach
    the audit chain at commit time.
    """

    raw_id: str
    stored_path: Path
    original_filename: str
    uploaded_by: str
    preview_ts: datetime


# raw_id → _PreviewEntry. Bounded; oldest entries are evicted on overflow
# so memory stays predictable across long-running processes. v0 hands this
# in-process; production swaps in a Redis-backed store with TTL.
_preview_index: "OrderedDict[str, _PreviewEntry]" = None  # type: ignore[assignment]
_preview_lock = threading.Lock()
_PREVIEW_INDEX_MAX = 1000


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

    global _config, _activity, _rate_limiter, _preview_index
    _config = cfg
    with _activity_lock:
        _activity = deque(_activity, maxlen=cfg.activity_history)
    _rate_limiter = _RateLimiter(
        limit=cfg.upload_rate_limit_per_hour,
        window_seconds=_RATE_WINDOW_SECONDS,
    )
    with _preview_lock:
        _preview_index = OrderedDict()


def _record_preview(entry: _PreviewEntry) -> None:
    with _preview_lock:
        if _preview_index is None:
            return
        _preview_index[entry.raw_id] = entry
        while len(_preview_index) > _PREVIEW_INDEX_MAX:
            _preview_index.popitem(last=False)


def _lookup_preview(raw_id: str) -> Optional[_PreviewEntry]:
    with _preview_lock:
        if _preview_index is None:
            return None
        return _preview_index.get(raw_id)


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


class CanonicalField(_Strict):
    """One selectable canonical field for the mapping dropdown."""

    name: str
    required: bool
    description: Optional[str] = None


class PreviewResponse(_Strict):
    detected_columns: list
    sample_rows: list
    detected_type: PreviewEntityLiteral
    detected_mapping: dict
    # Full catalogue of canonical fields available for the detected entity,
    # so the frontend mapping UI can offer every target — including
    # `cc_line` and `asset_desc` — as a dropdown option, not just the ones
    # the auto-detector matched.
    canonical_fields: list
    unmapped_headers: list
    raw_id: str


class CommitRequest(_Strict):
    """JSON body for ``POST /api/ingest/commit``.

    The CSV itself is NOT re-uploaded at commit; the file already lives in
    raw_store from ``/preview``. Commit references it by ``raw_id`` and
    supplies the user-confirmed mapping plus the entity it should be
    ingested as.

    Optional ``wo_dataset_version`` is consumed only when ``dataset_type``
    is ``"fracas"`` — it identifies the WO snapshot against which OR-002
    conflict diagnostics are emitted. Without it, FRACAS still ingests
    cleanly; the audit pass is simply skipped.
    """

    raw_id: str = Field(..., min_length=1, max_length=128)
    mapping: dict
    dataset_type: EntityLiteral
    uploaded_by: str = Field(..., min_length=1, max_length=200)
    wo_dataset_version: Optional[str] = None


class CommitResponse(_Strict):
    upload_id: str
    raw_id: str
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


# Per spec §1.4 + OR-002: WO-canonical fields whose source columns
# appear in the FRACAS export but are auto-ignored by the FRACAS mapper
# (because WO is master). Mapping is FRACAS source-column-name →
# WO canonical field name.
_FRACAS_TO_WO_OVERLAP: dict = {
    "DESCRIPTION": "description",
    "WORKTYPE": "worktype",
    "LOCATION": "location",
    "ASSETNUM": "asset_num",
    "STATUS": "status",
    "CCRELIABILITY": "cc_reliability",
    "CCWORKUNDERWARRANTY": "cc_work_under_warranty",
    "CCWARRANTYCOMMENTS": "cc_warranty_comments",
    "CCTRDELAY": "delay_hours",
    "CCDEPARTMENT": "cc_department",
    "ACTSTART": "act_start",
    "ACTFINISH": "act_finish",
    "OWNERGROUP": "owner_group",
    "PERSONGROUP": "person_group",
}


def _persist_line_dq_flags(
    parquet_root: Path,
    *,
    dataset_version: str,
    raw_id: Optional[str],
    source_filename: Optional[str],
    flags: list,
) -> Path:
    """Write FOUND-002 Line DQ flags to a JSON sidecar.

    Lives at ``<parquet_root>/ingestion_logs/<dataset_version>/line_dq_flags.json``.
    Always written (even on zero flags) so the file's existence is an
    audit signal that derive_line ran successfully on the upload.

    Note: this sidecar is the interim surface. The eventual
    ``/api/admin/data-quality`` endpoint (AC7, future story) will
    consume from a proper store; until then, operators inspect via
    this file.
    """

    log_dir = Path(parquet_root) / "ingestion_logs" / dataset_version
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "line_dq_flags.json"

    counts_by_type: dict = {}
    counts_by_severity: dict = {}
    for flag in flags:
        counts_by_type[flag.flag_type.value] = (
            counts_by_type.get(flag.flag_type.value, 0) + 1
        )
        counts_by_severity[flag.severity.value] = (
            counts_by_severity.get(flag.severity.value, 0) + 1
        )

    payload = {
        "dataset_version": dataset_version,
        "raw_id": raw_id,
        "source_filename": source_filename,
        "logged_at": datetime.now(timezone.utc).isoformat(),
        "totals": {
            "total_flags": len(flags),
            "by_type": counts_by_type,
            "by_severity": counts_by_severity,
        },
        "flags": [flag.to_dict() for flag in flags],
    }

    with log_path.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)

    return log_path


def _emit_wo_fracas_conflict_diagnostics(
    *,
    fracas_source_path: Path,
    wo_dataset_version: str,
    parquet_root: Path,
    upload_id: str,
) -> int:
    """OR-002 audit pass.

    For every row in the FRACAS source CSV, compare WO-canonical field
    values against the WO record with the same WONUM in
    ``wo_dataset_version``. Emit one structured diagnostic per conflict.

    Returns the count of conflicts emitted (exposed for testing).

    Scope notes:
      - This is an INTEGRITY AUDIT, not an analytics query — it does not
        run through ``services.analytics_query_service`` and does not
        violate the EP-RAMS-001 standing rule.
      - WO is master per OR-002: the comparison is purely diagnostic.
        FRACAS-side values are NOT written to canonical storage; the
        adapter already drops them at mapping time.
      - Missing WO snapshot or unreadable WO Parquet → log a single
        info-level skip and return 0. Never fails the commit.
    """

    import pyarrow.parquet as pq

    wo_root = (
        parquet_root / "work_order"
        / f"dataset_version={wo_dataset_version}"
    )
    if not wo_root.exists():
        logger.info(
            json.dumps({
                "event": "wo_fracas_conflict_audit_skipped",
                "reason": "wo_dataset_not_found",
                "wo_dataset_version": wo_dataset_version,
                "upload_id": upload_id,
            })
        )
        return 0

    # Read only the WO columns we'll compare. Keyed lookup by wonum.
    wo_columns = ["wonum"] + sorted(set(_FRACAS_TO_WO_OVERLAP.values()))
    try:
        wo_table = pq.read_table(wo_root, columns=wo_columns)
    except Exception as exc:
        logger.info(
            json.dumps({
                "event": "wo_fracas_conflict_audit_skipped",
                "reason": f"wo_read_failed: {exc}",
                "wo_dataset_version": wo_dataset_version,
                "upload_id": upload_id,
            })
        )
        return 0

    wo_lookup: dict = {}
    for row in wo_table.to_pylist():
        wonum = row.get("wonum")
        if wonum is not None:
            wo_lookup[str(wonum)] = row

    conflict_count = 0
    try:
        with fracas_source_path.open(
            "r", encoding="utf-8-sig", newline=""
        ) as fh:
            reader = csv.DictReader(fh)
            present_overlaps = [
                (src, wo_field)
                for src, wo_field in _FRACAS_TO_WO_OVERLAP.items()
                if src in (reader.fieldnames or [])
            ]
            for row_idx, row in enumerate(reader):
                wonum = row.get("WONUM")
                if not wonum:
                    continue
                wo_row = wo_lookup.get(str(wonum))
                if wo_row is None:
                    continue
                for src_col, wo_field in present_overlaps:
                    fracas_val = row.get(src_col)
                    if fracas_val is None or str(fracas_val).strip() == "":
                        continue
                    wo_val = wo_row.get(wo_field)
                    # Stringify both for comparison; canonical types are
                    # heterogeneous (datetime, enum, str) but the audit
                    # only flags genuine mismatches.
                    fracas_norm = str(fracas_val).strip()
                    wo_norm = "" if wo_val is None else str(wo_val).strip()
                    if fracas_norm != wo_norm:
                        conflict_count += 1
                        logger.warning(
                            json.dumps({
                                "event": "wo_fracas_field_conflict",
                                "rule": "OR-002",
                                "wonum": str(wonum),
                                "field": wo_field,
                                "source_column": src_col,
                                "wo_value": wo_norm,
                                "fracas_value": fracas_norm,
                                "resolution": "wo_value_used",
                                "wo_dataset_version": wo_dataset_version,
                                "upload_id": upload_id,
                                "fracas_row_index": row_idx,
                            })
                        )
    except OSError as exc:
        logger.info(
            json.dumps({
                "event": "wo_fracas_conflict_audit_skipped",
                "reason": f"fracas_read_failed: {exc}",
                "upload_id": upload_id,
            })
        )
        return conflict_count

    logger.info(
        json.dumps({
            "event": "wo_fracas_conflict_audit_complete",
            "rule": "OR-002",
            "wo_dataset_version": wo_dataset_version,
            "upload_id": upload_id,
            "conflicts_logged": conflict_count,
        })
    )
    return conflict_count


_CANONICAL_MODELS = {
    "work_order": "WorkOrder",
    "fracas": "FracasRecord",
    "asset": "Asset",
    "failure_code": "FailureCode",
    "pm_schedule": "PMSchedule",
    "system_mapping": "SystemMapping",
}


def _canonical_fields_for(entity: str) -> list:
    """Return the full catalogue of canonical fields for an entity, in
    "required first, then optional" order.

    Sourced from the Pydantic model so the catalogue stays in lockstep
    with ``schemas/canonical_v1.py`` — no parallel hand-maintained list.
    """

    from schemas import canonical_v1

    model_cls = getattr(canonical_v1, _CANONICAL_MODELS[entity])
    required: list = []
    optional: list = []
    for name, info in model_cls.model_fields.items():
        bucket = required if info.is_required() else optional
        bucket.append(
            CanonicalField(
                name=name,
                required=info.is_required(),
                description=info.description,
            )
        )
    return required + optional


def _detect_entity(headers: Iterable[str]) -> tuple:
    """Pick the entity family whose alias table covers the most headers.

    Returns (family, mapping, unmapped). Resilient to per-family
    duplicate-canonical collisions: if one family's alias table maps two
    distinct source headers to the same canonical (which is correct
    defensive behavior in the mapper), that family scores 0 and detection
    falls through to the next family — it does NOT crash detection.

    Architectural invariant per DEF-001: no single family's collision can
    take down the preview endpoint, regardless of which family is being
    auditioned.
    """

    headers = list(headers)
    best: Optional[tuple] = None
    for family in ("work_order", "fracas", "asset"):
        try:
            mapper = AdapterMapper(family)
            mapping, unmapped = mapper.resolve_headers(headers)
            score = len(mapping)
        except ValueError:
            score = 0
            mapping = {}
            unmapped = list(headers)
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

    # Header-only probe (DEF-001): read field names with stdlib csv.reader
    # — RFC 4180 compliant for quoted-comma fields — without going through
    # any family's alias table. Family detection happens after, against
    # ALL families, with per-family ValueError handled defensively.
    try:
        with store.open_text(stored) as fh:
            reader = csv.reader(fh)
            headers = next(reader, None)
            first_data_row = next(reader, None)
    except UnicodeDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"File appears to use {exc.encoding} encoding. "
                f"Please save as UTF-8 CSV."
            ),
        ) from exc
    except csv.Error as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Unable to parse CSV: {exc}",
        ) from exc

    if not headers or all(not h.strip() for h in headers):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Header row not detected. Expected column names in row 1.",
        )

    # Spot-check field-count consistency on the first data row. If the
    # first data row has a different count than the header, almost always
    # the cause is unescaped commas in a free-text field (R3 §4).
    if first_data_row is not None and len(first_data_row) != len(headers):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"File contains {len(headers)} columns but row 2 contains "
                f"{len(first_data_row)}; check for unescaped commas in "
                f"free-text fields."
            ),
        )

    detected_type, mapping, unmapped = _detect_entity(headers)

    # Second pass: re-read with the detected family's alias table so
    # sample_rows surface canonical field names. Specific errors for the
    # most common parse failures; an opaque ValueError here would be a
    # mapper bug, surfaced as 422 with the family in the message rather
    # than a generic 500.
    try:
        with store.open_text(stored) as fh:
            result = AdapterMapper(detected_type).map_csv(fh)
    except UnicodeDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"File appears to use {exc.encoding} encoding. "
                f"Please save as UTF-8 CSV."
            ),
        ) from exc
    except csv.Error as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Unable to parse CSV: {exc}",
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"Unable to map columns under detected family "
                f"{detected_type!r}: {exc}"
            ),
        ) from exc

    sample_rows = [r.data for r in result.rows[:_PREVIEW_SAMPLE_LIMIT]]

    _record_preview(
        _PreviewEntry(
            raw_id=stored.raw_id,
            stored_path=stored.stored_path,
            original_filename=stored.original_filename,
            uploaded_by=stored.uploaded_by,
            preview_ts=stored.ingestion_timestamp,
        )
    )

    return PreviewResponse(
        detected_columns=headers,
        sample_rows=sample_rows,
        detected_type=detected_type,
        detected_mapping=result.mapping,
        canonical_fields=_canonical_fields_for(detected_type),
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
async def commit_upload(request: CommitRequest) -> CommitResponse:
    """Commit a previously-previewed upload.

    Looks up the file already stored by ``/preview`` (keyed by ``raw_id``),
    applies the user-confirmed mapping, then runs:

        adapter_mapper → normalizer → parquet_writer → cold_recompute.

    No file body at this endpoint — the CSV stays where ``/preview`` put it.
    Rejects if the row-rejection rate ≥ threshold (spec §1.9).
    """

    cfg = _get_config()
    _check_rate_limit(request.uploaded_by, count_this_request=True)

    upload_id = uuid.uuid4().hex
    started_at = datetime.now(timezone.utc)
    entity = request.dataset_type
    raw_id = request.raw_id
    uploaded_by = request.uploaded_by

    # Resolve the preview reference. Not finding it is a client error —
    # the frontend either skipped /preview or is replaying a stale id.
    preview = _lookup_preview(raw_id)
    if preview is None or not preview.stored_path.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                f"raw_id {raw_id!r} not found. Re-run /api/ingest/preview "
                f"and use the new raw_id."
            ),
        )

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

    # Backward-compat alias: legacy clients still poll status with raw_id.
    _status_aliases[raw_id] = upload_id

    _set_status(upload_id, "processing", 30)

    # ----- Stage 2: adapter_mapper -----
    try:
        mapper = AdapterMapper(entity, override_mapping=request.mapping)
        with preview.stored_path.open(
            "r", encoding="utf-8-sig", newline=""
        ) as fh:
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
    except OSError as exc:
        _finalize_failure(upload_id, activity_entry, str(exc))
        logger.exception("commit: failed to re-open preview file")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to re-open preview file: {exc}",
        ) from exc

    # ----- Stage 3: normalizer -----
    norm = Normalizer(entity)
    n_result = norm.normalize(mapping_result.rows)
    total_rows = n_result.total_rows
    rejected_count = n_result.rejected_rows

    # spec §1.9 validation rule: ≥ threshold of rows rejected → reject upload.
    # EP-02-US-019: reference-data entities require all-or-nothing — any
    # rejection fails the upload (threshold effectively 0%).
    is_zero_rejection_entity = entity in _ZERO_REJECTION_ENTITIES
    threshold_pct = 0.0 if is_zero_rejection_entity else cfg.rejection_threshold_pct
    fails_threshold = total_rows == 0 or (
        is_zero_rejection_entity and rejected_count > 0
    ) or (
        not is_zero_rejection_entity and
        rejected_count / max(total_rows, 1) * 100.0 >= threshold_pct
    )
    if fails_threshold:
        # Still persist the rejection log for audit even though we abort.
        try:
            n_result.persist_rejections(
                cfg.parquet_root,
                dataset_version=f"rejected-{upload_id}",
                raw_id=raw_id,
                source_filename=preview.original_filename,
            )
        except Exception:
            logger.exception("commit: failed to persist rejection log")

        if is_zero_rejection_entity:
            msg = (
                f"Upload rejected: {rejected_count}/{total_rows} rows failed "
                f"validation. Reference data ({entity}) requires "
                f"all-or-nothing commit (per OR-001 / ADR-005 D-5)."
            )
        else:
            msg = (
                f"Upload rejected: {rejected_count}/{total_rows} rows failed "
                f"validation (threshold {threshold_pct}%)"
            )
        _finalize_failure(upload_id, activity_entry, msg)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=msg
        )

    # EP-02-FOUND-002: derive Line for WO rows and accumulate DQ flags.
    # Runs *after* threshold check (so we don't pay the pass on a soon-
    # to-be-rejected upload) but *before* parquet write (so the derived
    # Line lands in the persisted snapshot). DQ flag persistence is
    # best-effort: failure does not block the commit.
    line_dq_flags: list = []
    if entity == "work_order":
        n_result.records, line_dq_flags = apply_derive_line(n_result.records)

    # EP-02-US-019: composite-uniqueness pre-check. For entities with a
    # registered uniqueness key (currently system_mapping on
    # person_group + owner_group), reject the entire upload if any tuple
    # repeats. Pydantic only enforces per-row validation — cross-row
    # uniqueness lives here.
    composite_key = _COMPOSITE_UNIQUENESS_KEYS.get(entity)
    if composite_key:
        seen: dict = {}
        duplicates: list = []
        for record in n_result.records:
            key_tuple = tuple(getattr(record, f) for f in composite_key)
            if key_tuple in seen:
                duplicates.append(key_tuple)
            else:
                seen[key_tuple] = True
        if duplicates:
            msg = (
                f"Upload rejected: composite key "
                f"{composite_key!r} duplicated for "
                f"{len(duplicates)} pair(s) in upload "
                f"(first: {duplicates[0]}). "
                f"Reference data must have unique keys."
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
    # FRACAS records carry no native report_date (per spec §1.4 they're
    # 1:N to WO and the date is sourced from the linked WO at query
    # time). Use the upload date as the partition driver — keeps all
    # rows from one upload in one year/month bucket; the per-WO date is
    # reconstructed via the WO join when analytics need it.
    record_partition_date = (
        started_at.date() if entity == "fracas" else None
    )
    try:
        write_result = writer.write(
            n_result.records,
            metadata=metadata,
            record_partition_date=record_partition_date,
        )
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
            raw_id=raw_id,
            source_filename=preview.original_filename,
        )
    except Exception:
        logger.exception("commit: failed to persist rejection log")

    # EP-02-FOUND-002: persist DQ flag sidecar (always, even when empty,
    # so the existence of the file is itself an audit signal). Storage
    # of these flags is the responsibility of a future
    # /api/admin/data-quality endpoint per AC7; this sidecar is the
    # interim surface so flags are inspectable today.
    if entity == "work_order":
        try:
            _persist_line_dq_flags(
                cfg.parquet_root,
                dataset_version=dataset_version,
                raw_id=raw_id,
                source_filename=preview.original_filename,
                flags=line_dq_flags,
            )
        except Exception:
            logger.exception("commit: failed to persist Line DQ flags")

    # OR-002 audit: when FRACAS commits with a wo_dataset_version
    # reference, emit conflict diagnostics for every WO-canonical field
    # the FRACAS source disagreed with WO on. Best-effort — never fails
    # the commit. WO is master; FRACAS values were already dropped at
    # mapping time, so this is purely diagnostic.
    if entity == "fracas" and request.wo_dataset_version is not None:
        try:
            _emit_wo_fracas_conflict_diagnostics(
                fracas_source_path=preview.stored_path,
                wo_dataset_version=request.wo_dataset_version,
                parquet_root=cfg.parquet_root,
                upload_id=upload_id,
            )
        except Exception:
            logger.exception("commit: OR-002 conflict audit failed (non-fatal)")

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
            raw_id=raw_id,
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
    "CanonicalField",
    "CommitRequest",
    "CommitResponse",
    "StatusResponse",
    "ActivityEntry",
]
