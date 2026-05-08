"""LOCATION-prefix Line fallback + DQ flag emission — EP-02-FOUND-002.

Implements ARCH-DEC-002 §3.1-3.2 / OR-006 Line dimension resolution.

Each WO row resolves to one of three Line states:

    1. ``CCLINE`` is a recognised Line ('L1' or 'L2') — use it.
    2. ``CCLINE`` is missing/unrecognised, but ``LOCATION`` starts with
       '1' or '2' — infer Line from the first character (DQ info flag).
    3. Neither path resolves — Line is None, DQ warning flag.

Plus a fourth case where CCLINE is recognised AND disagrees with the
LOCATION first-character inference: this is a genuine data-quality
incident and is emitted as a warning. CCLINE wins (matches AC2's
priority order) but the conflict is recorded for the DQ dashboard.

Per the FOUND-002 brief Q-FOUND-002b clarification: DQ flags are an
aggregated stream, NOT per-row Parquet columns. The Parquet WO row
carries only the resolved ``line`` field; per-row DQ context is
recoverable by joining DQ flags by ``wonum``.

The eventual ``/api/admin/data-quality`` endpoint (out of scope for
this story per AC7) consumes this stream. For now the ingest commit
handler captures it and persists a JSON sidecar alongside the
rejection log so operators can inspect it before that endpoint exists.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Iterable, Optional

from schemas.canonical_v1 import WorkOrder


# ---------------------------------------------------------------------------
# DQ flag types
# ---------------------------------------------------------------------------


class LineDQFlagType(str, enum.Enum):
    """Discriminator for the three Line-resolution events the ingestion
    layer can emit. Values are stable identifiers that the downstream
    dashboard groups on; do not rename without coordinating with R3."""

    CCLINE_LOCATION_MISMATCH = "ccline_location_mismatch"
    CCLINE_MISSING_INFERRED_FROM_LOCATION = (
        "ccline_missing_inferred_from_location"
    )
    LINE_UNRESOLVABLE = "line_unresolvable"


class LineDQSeverity(str, enum.Enum):
    INFO = "info"
    WARNING = "warning"


# Severity is fixed per type — see AC4/AC5/AC6.
_SEVERITY_BY_TYPE = {
    LineDQFlagType.CCLINE_LOCATION_MISMATCH: LineDQSeverity.WARNING,
    LineDQFlagType.CCLINE_MISSING_INFERRED_FROM_LOCATION: LineDQSeverity.INFO,
    LineDQFlagType.LINE_UNRESOLVABLE: LineDQSeverity.WARNING,
}


@dataclass(frozen=True)
class LineDQFlag:
    """A single DQ event raised during the derive-line pass.

    Carries enough detail to render the future DQ dashboard row and to
    join back to the offending WO in the active dataset.
    """

    flag_type: LineDQFlagType
    severity: LineDQSeverity
    wonum: str
    cc_line: Optional[str]
    location: Optional[str]
    derived_line: Optional[str]
    message: str
    raised_at: datetime = field(
        default_factory=lambda: datetime.now(timezone.utc)
    )

    def to_dict(self) -> dict:
        return {
            "flag_type": self.flag_type.value,
            "severity": self.severity.value,
            "wonum": self.wonum,
            "cc_line": self.cc_line,
            "location": self.location,
            "derived_line": self.derived_line,
            "message": self.message,
            "raised_at": self.raised_at.isoformat(),
        }


# ---------------------------------------------------------------------------
# Pure resolution logic
# ---------------------------------------------------------------------------


_RECOGNISED_LINES = frozenset({"L1", "L2"})


def _infer_from_location(location: Optional[str]) -> Optional[str]:
    """Apply the first-character LOCATION rule (Q-FOUND-002a).

    Per the PM clarification, this is character-based, not delimiter-
    based: '1F4TS' -> L1, '2A3SS' -> L2, anything else -> None.
    """

    if not location:
        return None
    first = location[0]
    if first == "1":
        return "L1"
    if first == "2":
        return "L2"
    return None


def derive_line(
    cc_line: Optional[str], location: Optional[str]
) -> Optional[str]:
    """Resolve a single (CCLINE, LOCATION) pair to a canonical Line.

    Pure function — no side effects, no DQ-flag emission. The DQ
    surface lives in :func:`apply_derive_line` which has access to the
    full row and can carry ``wonum`` into each emitted flag.
    """

    if cc_line in _RECOGNISED_LINES:
        return cc_line
    return _infer_from_location(location)


# ---------------------------------------------------------------------------
# Pass over a batch: mutate records in-place + accumulate DQ flags
# ---------------------------------------------------------------------------


def apply_derive_line(
    records: Iterable[WorkOrder],
) -> tuple[list, list]:
    """Run the derive-line pass over a batch of WorkOrder instances.

    Returns ``(updated_records, dq_flags)``. The records list is the
    same instances, mutated in place — the caller does not need to
    swap references. ``validate_assignment=True`` on CanonicalModel
    means the assignment is type-checked, so an internal logic bug
    that produced a non-Literal value would surface immediately.

    The four cases (matching AC2/AC4/AC5/AC6):

        - CCLINE in {L1,L2} and matches LOCATION inference:
          set line, no flag.
        - CCLINE in {L1,L2} and CONFLICTS with LOCATION inference:
          set line=CCLINE (CCLINE wins, AC2 priority), emit
          ``ccline_location_mismatch`` warning.
        - CCLINE missing and LOCATION-prefix succeeds:
          set line=inferred, emit
          ``ccline_missing_inferred_from_location`` info.
        - Both unresolvable:
          set line=None, emit ``line_unresolvable`` warning.
    """

    record_list = list(records)
    flags: list = []

    for record in record_list:
        cc_line = record.cc_line
        location = record.location
        wonum = record.wonum

        location_inferred = _infer_from_location(location)
        cc_line_recognised = cc_line in _RECOGNISED_LINES

        if cc_line_recognised:
            # CCLINE wins per AC2. Conflict is a separate signal.
            record.line = cc_line  # type: ignore[assignment]
            if (
                location_inferred is not None
                and location_inferred != cc_line
            ):
                flag_type = LineDQFlagType.CCLINE_LOCATION_MISMATCH
                flags.append(
                    LineDQFlag(
                        flag_type=flag_type,
                        severity=_SEVERITY_BY_TYPE[flag_type],
                        wonum=wonum,
                        cc_line=cc_line,
                        location=location,
                        derived_line=cc_line,
                        message=(
                            f"CCLINE={cc_line!r} disagrees with "
                            f"LOCATION first-character "
                            f"({location_inferred!r}); CCLINE wins."
                        ),
                    )
                )
            continue

        if location_inferred is not None:
            record.line = location_inferred  # type: ignore[assignment]
            flag_type = LineDQFlagType.CCLINE_MISSING_INFERRED_FROM_LOCATION
            flags.append(
                LineDQFlag(
                    flag_type=flag_type,
                    severity=_SEVERITY_BY_TYPE[flag_type],
                    wonum=wonum,
                    cc_line=cc_line,
                    location=location,
                    derived_line=location_inferred,
                    message=(
                        f"CCLINE missing/unrecognised "
                        f"({cc_line!r}); inferred {location_inferred!r} "
                        f"from LOCATION first character."
                    ),
                )
            )
            continue

        # Neither resolves.
        record.line = None
        flag_type = LineDQFlagType.LINE_UNRESOLVABLE
        flags.append(
            LineDQFlag(
                flag_type=flag_type,
                severity=_SEVERITY_BY_TYPE[flag_type],
                wonum=wonum,
                cc_line=cc_line,
                location=location,
                derived_line=None,
                message=(
                    f"Cannot resolve Line: CCLINE={cc_line!r}, "
                    f"LOCATION={location!r}."
                ),
            )
        )

    return record_list, flags


__all__ = [
    "LineDQFlag",
    "LineDQFlagType",
    "LineDQSeverity",
    "apply_derive_line",
    "derive_line",
]
