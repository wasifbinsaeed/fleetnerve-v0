"""Stage 3 — Normalisation + Validation.

Takes mapped rows (canonical-keyed dicts of raw strings) and produces strict
Pydantic v2 model instances. Responsibilities:

    - null/empty handling: empty strings, whitespace, and the explicit tokens
      "null", "n/a", "none" are coerced to None before construction.
    - type conversion: str → int / float / bool / date / datetime, and IntEnum
      ints. Performed up-front because canonical_v1 runs in strict mode (no
      implicit coercion).
    - validation: each row is constructed against the canonical model. Failures
      are captured per-row with structured detail; valid rows are returned as
      model instances.

Per spec §1.9.5 and the user's brief: rows missing a required field
(including `report_date` for WorkOrder) are rejected with a structured error.
"""

from __future__ import annotations

import enum
import json
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import (
    Any,
    Iterable,
    Mapping,
    Optional,
    Type,
    Union,
    get_args,
    get_origin,
)

from pydantic import BaseModel, ValidationError

from schemas.canonical_v1 import (
    Asset,
    CCReliability,
    FailureCode,
    FracasRecord,
    PMSchedule,
    SCHEMA_VERSION,
    SystemMapping,
    WorkOrder,
)
from services.ingestion.adapter_mapper import MappedRow

_NULL_TOKENS: frozenset = frozenset({"", "null", "none", "n/a", "na", "-"})
_TRUE_TOKENS: frozenset = frozenset({"true", "1", "yes", "y", "t"})
_FALSE_TOKENS: frozenset = frozenset({"false", "0", "no", "n", "f"})

# Maximo localized datetime: e.g. "Jan 1, 2026 2:00 AM", "Mar 28, 2026 9:00 AM".
# Locale-independent regex parser — does not rely on %b under LC_TIME.
import re as _re

_MAXIMO_DT_RE = _re.compile(
    r"^(?P<mon>Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+"
    r"(?P<day>\d{1,2}),\s+(?P<year>\d{4})\s+"
    r"(?P<hour>\d{1,2}):(?P<minute>\d{2})\s+(?P<ampm>AM|PM)$"
)
_MONTHS = {
    "Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "May": 5, "Jun": 6,
    "Jul": 7, "Aug": 8, "Sep": 9, "Oct": 10, "Nov": 11, "Dec": 12,
}


def _try_parse_maximo_datetime(value: str) -> Optional[datetime]:
    m = _MAXIMO_DT_RE.match(value)
    if m is None:
        return None
    hour = int(m["hour"]) % 12
    if m["ampm"] == "PM":
        hour += 12
    return datetime(
        year=int(m["year"]),
        month=_MONTHS[m["mon"]],
        day=int(m["day"]),
        hour=hour,
        minute=int(m["minute"]),
    )


@dataclass(frozen=True)
class RejectedRow:
    """A row that did not pass conversion or validation."""

    row_index: int
    reason: str
    errors: list = field(default_factory=list)
    raw: dict = field(default_factory=dict)


@dataclass
class NormalizationResult:
    """Aggregate output of a normalisation pass."""

    schema_version: str
    model: str
    total_rows: int = 0
    valid_rows: int = 0
    rejected_rows: int = 0
    records: list = field(default_factory=list)
    rejections: list = field(default_factory=list)

    def persist_rejections(
        self,
        root: Union[str, Path],
        *,
        dataset_version: str,
        raw_id: Optional[str] = None,
        source_filename: Optional[str] = None,
    ) -> Path:
        """Write rejected rows to ``<root>/ingestion_logs/<dataset_version>/rejected_rows.json``.

        Always writes — even when there are zero rejections — so the
        existence of the log file is itself an audit signal that an
        ingestion attempt completed. Returns the log file path.
        """

        log_dir = Path(root) / "ingestion_logs" / dataset_version
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / "rejected_rows.json"

        payload = {
            "schema_version": self.schema_version,
            "model": self.model,
            "dataset_version": dataset_version,
            "raw_id": raw_id,
            "source_filename": source_filename,
            "logged_at": datetime.now(timezone.utc).isoformat(),
            "totals": {
                "total_rows": self.total_rows,
                "valid_rows": self.valid_rows,
                "rejected_rows": self.rejected_rows,
            },
            "rejections": [
                {
                    "row_index": rej.row_index,
                    "reason": rej.reason,
                    "errors": rej.errors,
                    "raw": rej.raw,
                }
                for rej in self.rejections
            ],
        }

        with log_path.open("w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, default=_json_default)

        return log_path


def _json_default(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    raise TypeError(
        f"Object of type {type(value).__name__} is not JSON serializable"
    )


def _strip_optional(annotation: Any) -> tuple[Any, bool]:
    """Return (inner_type, is_optional) for an Optional[X] annotation."""

    origin = get_origin(annotation)
    if origin is Union:
        args = [a for a in get_args(annotation) if a is not type(None)]
        if len(args) == 1:
            return args[0], True
        return Union[tuple(args)], True
    return annotation, False


def _is_null_token(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str) and value.strip().lower() in _NULL_TOKENS:
        return True
    return False


def _coerce_bool(value: str) -> bool:
    token = value.strip().lower()
    if token in _TRUE_TOKENS:
        return True
    if token in _FALSE_TOKENS:
        return False
    raise ValueError(f"cannot interpret {value!r} as boolean")


def _coerce_datetime(value: str) -> datetime:
    raw = value.strip()
    # ISO 8601 first (cheapest, most common). Tolerate trailing Z (UTC)
    # which datetime.fromisoformat() didn't accept before 3.11.
    iso_candidate = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    try:
        return datetime.fromisoformat(iso_candidate)
    except ValueError:
        pass
    # Maximo localised, e.g. "Jan 1, 2026 2:00 AM" (DEF-001 R2).
    parsed = _try_parse_maximo_datetime(raw)
    if parsed is not None:
        return parsed
    raise ValueError(
        f"datetime value {value!r} is not ISO 8601 nor Maximo localised "
        f"(e.g. 'Jan 1, 2026 2:00 AM')"
    )


def _coerce_date(value: str) -> date:
    raw = value.strip()
    if "T" in raw or " " in raw:
        # Allow ISO datetimes to be truncated to a date when the field type
        # is date (e.g. install_date supplied as "2026-01-18T00:00:00").
        return _coerce_datetime(raw).date()
    return date.fromisoformat(raw)


def _coerce_value(target: Any, value: Any) -> Any:
    """Coerce a raw string into the model's target type.

    Strict-mode Pydantic will not do this for us (by design — see ADR-004).
    Strings that already match the target type pass through untouched.
    """

    if value is None:
        return None
    if not isinstance(value, str):
        return value

    raw = value.strip()
    if raw == "":
        return None

    # Enums (including IntEnum). Construct via the enum class so member
    # names, member values, and integer-like ints are all accepted.
    if isinstance(target, type) and issubclass(target, enum.Enum):
        if issubclass(target, enum.IntEnum):
            try:
                return target(int(raw))
            except (ValueError, KeyError):
                pass
            try:
                return target[raw]
            except KeyError as exc:
                raise ValueError(
                    f"{raw!r} is not a valid {target.__name__} value"
                ) from exc
        # Plain (string) Enum
        try:
            return target(raw)
        except ValueError:
            try:
                return target[raw]
            except KeyError as exc:
                raise ValueError(
                    f"{raw!r} is not a valid {target.__name__} value"
                ) from exc

    if target is str:
        return raw
    if target is bool:
        return _coerce_bool(raw)
    if target is int:
        return int(raw)
    if target is float:
        return float(raw)
    if target is datetime:
        return _coerce_datetime(raw)
    if target is date:
        return _coerce_date(raw)

    # Unknown target — let Pydantic surface the error in strict mode.
    return raw


class Normalizer:
    """Stage 3: typed conversion + Pydantic validation.

    One Normalizer is bound to a single canonical model. The model controls
    which fields are required and which are optional; the normaliser does
    not encode that knowledge separately.
    """

    _SUPPORTED: Mapping[str, Type[BaseModel]] = {
        "work_order": WorkOrder,
        "fracas": FracasRecord,
        "asset": Asset,
        "failure_code": FailureCode,
        "pm_schedule": PMSchedule,
        "system_mapping": SystemMapping,
    }

    def __init__(self, file_family: str) -> None:
        if file_family not in self._SUPPORTED:
            raise ValueError(
                f"Unknown file_family {file_family!r}. "
                f"Expected one of: {sorted(self._SUPPORTED)}"
            )
        self._file_family = file_family
        self._model = self._SUPPORTED[file_family]
        self._field_types: dict = {}
        self._field_optional: dict = {}
        for name, info in self._model.model_fields.items():
            inner, is_opt = _strip_optional(info.annotation)
            self._field_types[name] = inner
            # A field is required if Pydantic marks it as such. Optional[X]
            # in the annotation is independent of "required" semantics.
            self._field_optional[name] = not info.is_required()

    @property
    def model(self) -> Type[BaseModel]:
        return self._model

    @property
    def file_family(self) -> str:
        return self._file_family

    def normalize_row(
        self, row: Mapping[str, Any]
    ) -> tuple[Optional[BaseModel], Optional[str], list]:
        """Normalise a single row.

        Returns (model_instance, error_reason, error_details). Exactly one of
        the first two is non-None.
        """

        prepared: dict = {}
        for canonical_name, target_type in self._field_types.items():
            if canonical_name not in row:
                continue
            raw_value = row[canonical_name]
            if _is_null_token(raw_value):
                prepared[canonical_name] = None
                continue
            try:
                prepared[canonical_name] = _coerce_value(
                    target_type, raw_value
                )
            except (ValueError, TypeError) as exc:
                return (
                    None,
                    "type_conversion_failed",
                    [
                        {
                            "field": canonical_name,
                            "message": str(exc),
                            "raw_value": raw_value,
                        }
                    ],
                )

        try:
            instance = self._model(**prepared)
        except ValidationError as exc:
            return None, "validation_failed", exc.errors()

        return instance, None, []

    def normalize(
        self, rows: Iterable[Union[MappedRow, Mapping[str, Any]]]
    ) -> NormalizationResult:
        result = NormalizationResult(
            schema_version=SCHEMA_VERSION,
            model=self._model.__name__,
        )

        for item in rows:
            if isinstance(item, MappedRow):
                row_index = item.row_index
                data = item.data
            else:
                row_index = result.total_rows
                data = dict(item)

            result.total_rows += 1

            instance, reason, errors = self.normalize_row(data)
            if instance is None:
                result.rejected_rows += 1
                result.rejections.append(
                    RejectedRow(
                        row_index=row_index,
                        reason=reason or "unknown",
                        errors=errors,
                        raw=dict(data),
                    )
                )
            else:
                result.valid_rows += 1
                result.records.append(instance)

        return result
