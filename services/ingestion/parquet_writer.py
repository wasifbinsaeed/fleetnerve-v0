"""Stage 4 — Parquet Writer.

Sinks validated canonical records to the partitioned Parquet layout defined
in ADR-002:

    /<root>/<entity>/dataset_version=<v>/year=<YYYY>/month=<MM>/<file>.parquet

ADR-002 partitioning rules:
    - Partition driver is `report_date` (canonical event time, spec §1.3).
    - Work Order and FRACAS are partitioned by year/month (FRACAS records
      that lack a `report_date` of their own are partitioned by the caller-
      supplied `record_partition_date`, e.g. the linked WO's report_date).
    - Asset Hierarchy, Failure Codes, PM Schedule are NOT time-partitioned;
      they land at /<entity>/dataset_version=<v>/<file>.parquet.

ADR-004 metadata is attached to the Parquet schema as key-value bytes so
every dataset is self-describing without an out-of-band lookup:
    - schema_version
    - formula_version (independent of schema_version per ADR-004)
    - dataset_version
    - ingestion_timestamp (UTC ISO-8601)
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Iterable, Optional, Sequence, Union

import pyarrow as pa
import pyarrow.parquet as pq
from pydantic import BaseModel

from schemas.canonical_v1 import (
    Asset,
    FailureCode,
    FracasRecord,
    PMSchedule,
    SCHEMA_VERSION,
    SystemMapping,
    WorkOrder,
)

# Folder-naming contract per ADR-002 — strict, case-sensitive, no whitespace.
_PARTITION_NAME = re.compile(r"^[A-Za-z0-9._-]+$")

_ENTITY_DIRS = {
    WorkOrder: "work_order",
    FracasRecord: "fracas",
    Asset: "asset",
    FailureCode: "failure_code",
    PMSchedule: "pm_schedule",
    SystemMapping: "system_mapping",
}

_TIME_PARTITIONED = {WorkOrder, FracasRecord}


@dataclass(frozen=True)
class DatasetMetadata:
    """ADR-004 dataset tags written into Parquet schema metadata."""

    schema_version: str
    dataset_version: str
    ingestion_timestamp: datetime
    formula_version: Optional[str] = None
    extra: dict = field(default_factory=dict)

    def to_kv(self) -> dict:
        kv: dict = {
            "schema_version": self.schema_version,
            "dataset_version": self.dataset_version,
            "ingestion_timestamp": _format_utc(self.ingestion_timestamp),
        }
        if self.formula_version is not None:
            kv["formula_version"] = self.formula_version
        for key, value in self.extra.items():
            kv[key] = value if isinstance(value, str) else json.dumps(value)
        return kv


@dataclass
class WriteResult:
    """Summary of a write operation."""

    dataset_version: str
    schema_version: str
    ingestion_timestamp: datetime
    entity: str
    rows_written: int = 0
    files_written: list = field(default_factory=list)


def _format_utc(ts: datetime) -> str:
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc).isoformat()


_DATASET_VERSION_PATTERN = re.compile(r"^\d{14}_[0-9a-f]{8}$")


def generate_dataset_version() -> str:
    """Generate a monotonic, unique dataset_version tag.

    Format: ``YYYYMMDDHHMMSS_<short_hash>`` where short_hash is 8 hex chars.
    Lexicographic ordering matches chronological order to the second, which
    simplifies "last 5" rollback selection (spec §1.9.1). Two calls in the
    same second remain unique via the hash suffix.
    """

    ts = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    return f"{ts}_{uuid.uuid4().hex[:8]}"


def _validate_partition_name(name: str) -> None:
    if not _PARTITION_NAME.match(name):
        raise ValueError(
            f"Invalid partition value {name!r}: must match {_PARTITION_NAME.pattern}"
        )


def _to_storage_value(value):
    """Convert pydantic-typed values into Arrow-compatible Python values."""

    if value is None:
        return None
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
    if isinstance(value, date):
        return value
    return value


def _record_to_dict(record: BaseModel) -> dict:
    return {
        name: _to_storage_value(getattr(record, name))
        for name in record.__class__.model_fields
    }


def _partition_date(record: BaseModel, override: Optional[date]) -> date:
    """Resolve the partition date for a record. Hard-fails if absent.

    Order of precedence:
      1. Caller-supplied override (used for FRACAS, where the partition
         driver is the linked WO's report_date per ADR-002).
      2. The record's own `report_date`.

    A missing/None report_date with no override is a fatal partitioning
    error — the writer must never silently drop or misroute a row.
    """

    if override is not None:
        return override

    rd = getattr(record, "report_date", None)
    if not rd:
        raise ValueError("report_date required for partitioning")

    if isinstance(rd, datetime):
        return rd.date()
    if isinstance(rd, date):
        return rd
    raise ValueError(
        f"report_date on {type(record).__name__} is not a date/datetime"
    )


class ParquetWriter:
    """Writes validated canonical records to the ADR-002 layout."""

    def __init__(
        self,
        root: Union[str, Path],
        *,
        compression: str = "snappy",
    ) -> None:
        self._root = Path(root).resolve()
        self._root.mkdir(parents=True, exist_ok=True)
        self._compression = compression

    @property
    def root(self) -> Path:
        return self._root

    def write(
        self,
        records: Sequence[BaseModel],
        *,
        metadata: DatasetMetadata,
        record_partition_date: Optional[date] = None,
    ) -> WriteResult:
        """Write a homogeneous batch of canonical records.

        All records must be instances of the same canonical model class.
        `record_partition_date` is required for entities that do not carry
        their own `report_date` (e.g. FRACAS, where the partition driver is
        the linked WO's report_date per ADR-002).
        """

        if not records:
            raise ValueError("write() called with no records")

        model_cls = type(records[0])
        for r in records:
            if type(r) is not model_cls:
                raise ValueError(
                    "ParquetWriter.write requires a homogeneous batch"
                )
        if model_cls not in _ENTITY_DIRS:
            raise ValueError(
                f"Unknown canonical model {model_cls.__name__}"
            )

        if metadata.schema_version != SCHEMA_VERSION:
            raise ValueError(
                f"Metadata schema_version {metadata.schema_version!r} does "
                f"not match active schema version {SCHEMA_VERSION!r}"
            )
        _validate_partition_name(metadata.dataset_version)
        if not _DATASET_VERSION_PATTERN.match(metadata.dataset_version):
            raise ValueError(
                f"dataset_version {metadata.dataset_version!r} does not match "
                f"required format YYYYMMDDHHMMSS_<short_hash> "
                f"({_DATASET_VERSION_PATTERN.pattern})"
            )

        entity_dir = _ENTITY_DIRS[model_cls]
        result = WriteResult(
            dataset_version=metadata.dataset_version,
            schema_version=metadata.schema_version,
            ingestion_timestamp=metadata.ingestion_timestamp,
            entity=entity_dir,
        )

        if model_cls in _TIME_PARTITIONED:
            self._write_time_partitioned(
                records, model_cls, entity_dir, metadata,
                record_partition_date, result,
            )
        else:
            self._write_reference(
                records, model_cls, entity_dir, metadata, result,
            )

        return result

    def _write_time_partitioned(
        self,
        records: Iterable[BaseModel],
        model_cls,
        entity_dir: str,
        metadata: DatasetMetadata,
        record_partition_date: Optional[date],
        result: WriteResult,
    ) -> None:
        # Bucket rows by (year, month) so each output file lives in exactly
        # one Hive-style partition.
        buckets: dict = {}
        for record in records:
            pdate = _partition_date(record, record_partition_date)
            key = (pdate.year, pdate.month)
            buckets.setdefault(key, []).append(record)

        for (year, month), batch in buckets.items():
            year_value = f"{year:04d}"
            month_value = f"{month:02d}"
            for value in (metadata.dataset_version, year_value, month_value):
                _validate_partition_name(value)
            partition_dir = (
                self._root
                / entity_dir
                / f"dataset_version={metadata.dataset_version}"
                / f"year={year_value}"
                / f"month={month_value}"
            )
            partition_dir.mkdir(parents=True, exist_ok=True)
            target = partition_dir / f"{uuid.uuid4().hex}.parquet"

            table = self._records_to_table(batch, model_cls, metadata)
            pq.write_table(
                table, target, compression=self._compression
            )
            result.files_written.append(target)
            result.rows_written += len(batch)

    def _write_reference(
        self,
        records: Sequence[BaseModel],
        model_cls,
        entity_dir: str,
        metadata: DatasetMetadata,
        result: WriteResult,
    ) -> None:
        _validate_partition_name(metadata.dataset_version)
        partition_dir = (
            self._root
            / entity_dir
            / f"dataset_version={metadata.dataset_version}"
        )
        partition_dir.mkdir(parents=True, exist_ok=True)
        target = partition_dir / f"{uuid.uuid4().hex}.parquet"

        table = self._records_to_table(records, model_cls, metadata)
        pq.write_table(table, target, compression=self._compression)
        result.files_written.append(target)
        result.rows_written += len(records)

    @staticmethod
    def _records_to_table(
        records: Iterable[BaseModel],
        model_cls,
        metadata: DatasetMetadata,
    ) -> pa.Table:
        rows = [_record_to_dict(r) for r in records]
        # Build column-oriented arrays so empty columns retain types
        # (pyarrow.Table.from_pylist infers types per row, so an all-None
        # column would otherwise be inferred as null type).
        columns: dict = {name: [] for name in model_cls.model_fields}
        for row in rows:
            for name in columns:
                columns[name].append(row.get(name))

        table = pa.table(columns)
        kv = {k: str(v) for k, v in metadata.to_kv().items()}
        table = table.replace_schema_metadata(
            {k.encode("utf-8"): v.encode("utf-8") for k, v in kv.items()}
        )
        return table
