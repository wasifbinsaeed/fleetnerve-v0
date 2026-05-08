# Generated from functional-specs §1.1–1.6. Do not modify manually.
"""Canonical schema v1 for FleetNerve.

Schema version: v1
Per ADR-004 (Canonical Schema Versioning Mechanism), this module is import-only
at runtime and immutable once published. Breaking changes require a new
canonical_vN.py module rather than edits to this one.

Defines the five canonical entities:
    - Asset            (§1.2)
    - WorkOrder        (§1.3)
    - FracasRecord     (§1.4)
    - FailureCode      (§1.5)
    - PMSchedule       (§1.6)

Plus the SystemMapping reference entity (EP-02-US-019, OR-001, ADR-005 D-5).
SystemMapping is an additive reference type for query-time grouping of WOs by
(PERSONGROUP, OWNERGROUP). Adding a nullable optional row-level entity is
backward-compatible per ADR-004 §13 — no schema_version bump required.
"""

from __future__ import annotations

from datetime import date, datetime
from enum import Enum, IntEnum
from typing import ClassVar, Optional

from pydantic import BaseModel, ConfigDict, Field

from schemas.schema_versions import (
    CURRENT_SCHEMA_VERSION,
    SCHEMA_VERSION_MAP,
    UnknownEntityError,
    get_schema_version,
)

# Backward-compatible alias for the single-global-version era. New code
# should resolve per-entity versions through
# ``schemas.schema_versions.get_schema_version(<entity>)`` instead.
SCHEMA_VERSION: str = CURRENT_SCHEMA_VERSION


# ---------------------------------------------------------------------------
# Base
# ---------------------------------------------------------------------------


class CanonicalModel(BaseModel):
    """Base model enforcing strict validation across all canonical entities.

    - extra="forbid": unknown fields raise ValidationError.
    - strict=True: no implicit type coercion (e.g. "1" -> 1 is rejected).

    Subclasses bind themselves to the per-entity schema-version registry
    by setting ``SCHEMA_ENTITY`` to a key in
    :data:`schemas.schema_versions.SCHEMA_VERSION_MAP`. ``schema_version()``
    then resolves the registered version through the map — no model
    hard-codes its own version string.
    """

    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        validate_assignment=True,
    )

    SCHEMA_ENTITY: ClassVar[Optional[str]] = None

    @classmethod
    def schema_version(cls) -> str:
        if cls.SCHEMA_ENTITY is None:
            raise UnknownEntityError(
                f"{cls.__name__} has no SCHEMA_ENTITY binding. Register "
                f"the entity in SCHEMA_VERSION_MAP and set the "
                f"SCHEMA_ENTITY ClassVar on the model."
            )
        return get_schema_version(cls.SCHEMA_ENTITY)


# ---------------------------------------------------------------------------
# Enums (§1.2, §1.3)
# ---------------------------------------------------------------------------


class AssetClass(str, Enum):
    """Asset class. Drives operating hours rule (§1.2, §1.8)."""

    FIELD = "FIELD"
    OCC = "OCC"


class WorkType(str, Enum):
    """Work Order type (§1.3)."""

    CM = "CM"
    PM = "PM"


class WorkOrderStatus(str, Enum):
    """Work Order status (§1.3)."""

    OPEN = "OPEN"
    INPRG = "INPRG"
    COMP = "COMP"
    CLOSE = "CLOSE"
    CAN = "CAN"


class WOPriority(IntEnum):
    """Maximo priority (§1.3). Values: 1, 2, 3."""

    P1 = 1
    P2 = 2
    P3 = 3


class CCReliability(str, Enum):
    """Operational-impact classification (§1.3).

    Drives criticality consequence score (§3.2). Exact source strings are
    confirmed against a populated CSV row at Phase 1 entry; the canonical enum
    uses the semantic groups defined in §3.2.
    """

    TRAIN_WITHDRAWN = "Train Withdrawn"
    SERVICE_AFFECTING_WITH_DELAY = "Service Affecting + Train Delay"
    SERVICE_AFFECTING_NO_DELAY = "Service Affecting, No Delay"
    NOT_SERVICE_AFFECTING = "Not Service Affecting"


# ---------------------------------------------------------------------------
# Asset (§1.2)
# ---------------------------------------------------------------------------


class Asset(CanonicalModel):
    """Asset entity (§1.2).

    Reference data, version-tracked. A physical piece of equipment or system
    component. For rotatables (`is_rotatable=True`), the same `asset_tag` may
    represent different physical units over time, differentiated by
    `install_date` (§1.2.1).
    """

    asset_tag: str = Field(
        ...,
        description="Canonical ID. Unique for fixed assets; for rotatables, see §1.2.1.",
    )
    asset_description: str = Field(..., description="Human-readable name.")
    system: str = Field(..., description="Top-level system (one of 12).")
    subsystem: str = Field(..., description="Subsystem under system.")
    equipment_parent: str = Field(
        ..., description="Parent equipment or 'ROOT' if top-level."
    )
    location: Optional[str] = Field(
        None, description="Station, line segment, or depot. May be missing."
    )
    line: Optional[str] = Field(
        None,
        description="Line / route identifier (e.g., L1, L2). Used for per-line RAMS metric grouping.",
    )
    asset_class: AssetClass = Field(
        ..., description="FIELD or OCC. Drives operating hours rule."
    )
    is_rotatable: bool = Field(
        ...,
        description="True for rotatable assets (motors, pumps, actuators, valves, boards). Affects lifecycle handling.",
    )
    install_date: Optional[date] = Field(
        None,
        description="Installation date of the current physical unit. Required for rotatables; critical for §1.2.1 lifecycle handling.",
    )
    removal_date: Optional[date] = Field(
        None,
        description="Date the asset (or its current unit, for rotatables) was removed from service.",
    )
    manufacturer: Optional[str] = Field(None, description="OEM.")
    model: Optional[str] = Field(None, description="Model number.")
    serial_number: Optional[str] = Field(
        None,
        description="Physical unit serial number. Especially important for rotatables.",
    )


# ---------------------------------------------------------------------------
# Work Order (§1.3)
# ---------------------------------------------------------------------------


class WorkOrder(CanonicalModel):
    """Work Order entity (§1.3).

    Transactional. Source: Maximo 7.6 CSV export (CCWOCMANDACC, 41 columns).
    Required fields: wonum, worktype, status, description, asset_tag,
    report_date.
    """

    SCHEMA_ENTITY: ClassVar[str] = "work_order"

    wonum: str = Field(
        ..., description="Canonical WO identifier. FRACAS join key."
    )
    worktype: WorkType = Field(
        ...,
        description="CM or PM. All other source values rejected at ingestion.",
    )
    status: WorkOrderStatus = Field(
        ..., description="OPEN, INPRG, COMP, CLOSE, CAN."
    )
    description: str = Field(..., description="Free text.")
    asset_tag: str = Field(
        ..., description="Links to asset entity (canonical asset ID)."
    )
    asset_num: Optional[str] = Field(
        None,
        description="Maximo internal asset number. Carried for traceability.",
    )
    asset_desc: Optional[str] = Field(
        None, description="Asset description, surfaced alongside asset tag."
    )
    parent_asset: Optional[str] = Field(
        None,
        description="Asset parent identifier. Useful for asset hierarchy validation.",
    )
    report_date: datetime = Field(
        ...,
        description="When the failure occurred / was detected. Sourced from Maximo AFFECTEDDATE (no REPORTDATE field exists in the WO export).",
    )
    act_start: Optional[datetime] = Field(
        None, description="Actual start of work."
    )
    act_finish: Optional[datetime] = Field(
        None, description="Actual finish of work."
    )
    targ_start_date: Optional[datetime] = Field(
        None, description="Target start date."
    )
    targ_comp_date: Optional[datetime] = Field(
        None, description="Target completion date."
    )
    sched_start: Optional[datetime] = Field(
        None, description="Scheduled start."
    )
    sched_finish: Optional[datetime] = Field(
        None, description="Scheduled finish."
    )
    failure_code: Optional[str] = Field(
        None, description="Links to failure code reference."
    )
    failure_desc: Optional[str] = Field(
        None, description="Free-text failure description."
    )
    problem_code: Optional[str] = Field(None, description="Symptom code.")
    problem_desc: Optional[str] = Field(
        None,
        description="Symptom description. Powers Most Common Problems panel in full MVP.",
    )
    cause_code: Optional[str] = Field(None, description="Root cause code.")
    cause_desc: Optional[str] = Field(
        None,
        description="Cause description. Powers Most Common Causes panel in full MVP.",
    )
    remedy_code: Optional[str] = Field(None, description="Action taken code.")
    remedy_desc: Optional[str] = Field(
        None,
        description="Remedy description. Powers Most Common Remedies panel in full MVP.",
    )
    wo_priority: Optional[WOPriority] = Field(
        None,
        description="Maximo priority (1, 2, 3). Powers Priority filter in full MVP.",
    )
    cc_line: Optional[str] = Field(
        None,
        description="Line number (e.g., L1, L2). Powers Line filter in full MVP.",
    )
    cc_department: Optional[str] = Field(
        None, description="Department classification."
    )
    cc_asset_group: Optional[str] = Field(
        None, description="Asset group classification."
    )
    cc_division: Optional[str] = Field(
        None, description="Division classification."
    )
    cc_ops_affected: Optional[str] = Field(
        None,
        description="Operations-affected indicator. Not used; criticality is sourced from cc_reliability.",
    )
    cc_reliability: Optional[CCReliability] = Field(
        None,
        description="Operational-impact classification. Drives criticality consequence score (§3.2).",
    )
    cc_evac_loc: Optional[str] = Field(
        None, description="Evacuation location indicator."
    )
    cc_init_attr: Optional[str] = Field(
        None,
        description="Initial attribution — likely the FRB attribution source. Powers FRB filter in full MVP.",
    )
    cc_warranty_comments: Optional[str] = Field(
        None, description="Free-text warranty notes."
    )
    cc_work_under_warranty: Optional[str] = Field(
        None,
        description="Warranty status flag. Powers Warranty filter in full MVP.",
    )
    delay_hours: Optional[float] = Field(
        None,
        description="Train delay duration in hours. Surfaced in Top Failing Assets.",
    )
    location: Optional[str] = Field(None, description="Physical location.")
    person_group: Optional[str] = Field(
        None, description="Assigned person group."
    )
    owner_group: Optional[str] = Field(None, description="Owner group.")
    sne_constraint: Optional[datetime] = Field(
        None, description="'Start no earlier than' constraint."
    )
    fnl_constraint: Optional[datetime] = Field(
        None, description="'Finish no later than' constraint."
    )


# ---------------------------------------------------------------------------
# FRACAS Record (§1.4)
# ---------------------------------------------------------------------------


class FracasRecord(CanonicalModel):
    """FRACAS record entity (§1.4).

    1:N to WO, keyed by (wonum, item_num). Delta-only payload: WO is canonical
    for every field WO contains; FRACAS contributes only spare consumption
    rows, analyst-confirmed classifications, and a linkage identifier.
    """

    SCHEMA_ENTITY: ClassVar[str] = "fracas_record"

    wonum: str = Field(
        ...,
        description="Joins to WO. Every FRACAS wonum must exist in the active WO dataset (referential integrity at ingestion).",
    )
    orig_record_id: Optional[str] = Field(
        None, description="FRACAS-side internal record identifier."
    )
    item_num: Optional[str] = Field(
        None,
        description="Spare part identifier. Powers Spare Parts Consumption table in full MVP. Part of composite dedup key.",
    )
    item_desc: Optional[str] = Field(
        None, description="Spare part description."
    )
    item_qty: Optional[float] = Field(
        None, description="Quantity of spare consumed."
    )
    total_regular_hrs: Optional[float] = Field(
        None, description="Total regular labour hours on the WO."
    )
    failure_problem: Optional[str] = Field(
        None,
        description="Analyst-confirmed problem text. Distinct from WO problem_desc.",
    )
    failure_cause: Optional[str] = Field(
        None, description="Analyst-confirmed cause text."
    )
    failure_remedy: Optional[str] = Field(
        None, description="Analyst-confirmed remedy text."
    )


# ---------------------------------------------------------------------------
# Failure Code (§1.5)
# ---------------------------------------------------------------------------


class FailureCode(CanonicalModel):
    """Failure Code entity (§1.5).

    Reference data. Flat or hierarchical (Category > Subcategory > Code).
    Alignment to ISO 14224 / IEC 60300 is optional for MVP.
    """

    code: str = Field(..., description="Canonical code.")
    description: str = Field(..., description="Human-readable.")
    category: Optional[str] = Field(
        None, description="Top-level category, if hierarchical."
    )
    subcategory: Optional[str] = Field(
        None, description="Mid-level, if hierarchical."
    )


# ---------------------------------------------------------------------------
# PM Schedule (§1.6)
# ---------------------------------------------------------------------------


class PMSchedule(CanonicalModel):
    """PM Schedule entity (§1.6).

    Reference data. PM cadence is defined per asset, not per asset class.
    """

    asset_tag: str = Field(..., description="Links to asset entity.")
    pm_task_id: str = Field(..., description="Canonical PM task identifier.")
    pm_description: str = Field(..., description="What the PM does.")
    frequency_days: int = Field(
        ..., description="Days between PM occurrences."
    )
    last_completed: Optional[date] = Field(
        None, description="Last time PM was done. Computed if absent."
    )
    job_plan_reference: Optional[str] = Field(
        None, description="Standard job plan ID."
    )


# ---------------------------------------------------------------------------
# System Mapping (OR-001 / ADR-005 D-5 / EP-02-US-019)
# ---------------------------------------------------------------------------


class SystemMapping(CanonicalModel):
    """SystemMapping reference entity.

    Maps ``(PERSONGROUP, OWNERGROUP)`` pairs from Maximo to the FleetNerve
    canonical system grouping per OR-001. Reference data, version-tracked
    via the existing Parquet ``dataset_version=`` directory pattern (no
    PostgreSQL — see ADR-005 D-5 + EP-02-US-019 revised brief).

    Composite uniqueness on ``(person_group, owner_group)`` within a
    single upload is enforced at ingestion time (not by Pydantic — which
    is per-row only — but by the ingest commit handler before the
    Parquet write).
    """

    SCHEMA_ENTITY: ClassVar[str] = "system_mapping"

    person_group: str = Field(
        ...,
        description="Maximo PERSONGROUP value (the crew assigned to do the work).",
    )
    owner_group: str = Field(
        ...,
        description="Maximo OWNERGROUP value (the team owning the work order).",
    )
    system_code: str = Field(
        ...,
        description=(
            "Canonical system grouping result, e.g. 'SIG', 'RST', "
            "'MEP Hard'. Per OR-001 this is the analytical rollup key."
        ),
    )
    system_label: Optional[str] = Field(
        None,
        description=(
            "Optional human-readable label. Defaults to system_code at "
            "display time when null."
        ),
    )


__all__ = [
    "SCHEMA_VERSION",
    "CURRENT_SCHEMA_VERSION",
    "SCHEMA_VERSION_MAP",
    "get_schema_version",
    "CanonicalModel",
    "AssetClass",
    "WorkType",
    "WorkOrderStatus",
    "WOPriority",
    "CCReliability",
    "Asset",
    "WorkOrder",
    "FracasRecord",
    "FailureCode",
    "PMSchedule",
    "SystemMapping",
]
