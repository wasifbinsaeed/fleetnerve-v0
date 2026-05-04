"""Stage 2 — Adapter Mapping.

Translates source CSV headers into canonical field names. This stage performs
*only* header-level renaming. It does not coerce types, does not validate
values, does not drop rows. Cell values pass through as raw strings.

Two adapters share this implementation:
    - CSV Adapter (MVP)
    - Maximo REST Adapter (post-MVP)

per spec §1.9 the downstream pipeline must be adapter-agnostic, so both
adapters call into the same mapping primitive.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Iterable, Iterator, Mapping, Optional, Union


def _canon_key(header: str) -> str:
    """Normalise a header for case- and punctuation-insensitive matching."""

    return "".join(ch for ch in header.lower() if ch.isalnum())


@dataclass(frozen=True)
class MappedRow:
    """A single source row remapped into canonical field names.

    Values remain as the raw strings the source produced. Null/empty handling
    and type conversion are the normaliser's responsibility.
    """

    row_index: int
    data: dict


@dataclass
class MappingResult:
    """Aggregate output of a mapping pass over a source file."""

    file_family: str
    detected_headers: list[str]
    mapping: dict
    unmapped_headers: list[str]
    rows: list[MappedRow] = field(default_factory=list)


# Canonical alias tables per file family. Keys are canonical field names.
# Each canonical field lists the recognised source-column names; comparisons
# are case-insensitive and ignore non-alphanumeric characters.
#
# Sources (in priority order, per spec):
#   - the documented Maximo source column (spec §1.3, §1.4)
#   - common analyst variants seen in the wild (e.g. "WO_ID", "Work Order")
#
# Adding a new alias is a non-breaking change. Removing or renaming a
# canonical key requires a schema version bump per ADR-004.

_WO_ALIASES: Mapping[str, tuple[str, ...]] = {
    "wonum": ("WONUM", "WO", "WO_ID", "Work Order", "Work Order Number"),
    "worktype": ("WORKTYPE", "Work Type", "WO Type"),
    "status": ("STATUS", "WO Status"),
    "description": ("DESCRIPTION", "Description"),
    "asset_tag": ("ASSETTAG", "Asset Tag", "Asset"),
    "asset_num": ("ASSETNUM", "Asset Num", "Asset Number"),
    "asset_desc": ("ASSETDESC", "Asset Description"),
    "parent_asset": ("PARENT", "Parent Asset", "Parent"),
    "report_date": ("AFFECTEDDATE", "Affected Date", "Report Date"),
    "act_start": ("ACTSTART", "Actual Start"),
    "act_finish": ("ACTFINISH", "Actual Finish"),
    "targ_start_date": ("TARGSTARTDATE", "Target Start", "Target Start Date"),
    "targ_comp_date": ("TARGCOMPDATE", "Target Completion", "Target Completion Date"),
    "sched_start": ("SCHEDSTART", "Scheduled Start"),
    "sched_finish": ("SCHEDFINISH", "Scheduled Finish"),
    "failure_code": ("FAILURECODE", "Failure Code"),
    "failure_desc": ("FAILURE_DESC", "Failure Description"),
    "problem_code": ("PROBLEM", "Problem Code"),
    "problem_desc": ("PROBLEM_DESC", "Problem Description"),
    "cause_code": ("CAUSE", "Cause Code"),
    "cause_desc": ("CAUSE_DESC", "Cause Description"),
    "remedy_code": ("REMEDY", "Remedy Code"),
    "remedy_desc": ("REMEDY_DESC", "Remedy Description"),
    "wo_priority": ("WOPRIORITY", "Priority", "WO Priority"),
    "cc_line": ("CCLINE", "Line"),
    "cc_department": ("CCDEPARTMENT", "Department"),
    "cc_asset_group": ("CCASSETGROUP", "Asset Group"),
    "cc_division": ("CCDIVISION", "Division"),
    "cc_ops_affected": ("CCOPSAFFECTED", "Ops Affected"),
    "cc_reliability": ("CCRELIABILITY", "Reliability", "Operational Impact"),
    "cc_evac_loc": ("CCEVACLOC", "Evacuation Location"),
    "cc_init_attr": ("CCINITATTR", "Initial Attribution", "FRB"),
    "cc_warranty_comments": ("CCWARRANTYCOMMENTS", "Warranty Comments"),
    "cc_work_under_warranty": ("CCWORKUNDERWARRANTY", "Under Warranty", "Warranty"),
    "delay_hours": ("CCTRDELAY", "Train Delay", "Delay Hours"),
    "location": ("LOCATION", "Location"),
    "person_group": ("PERSONGROUP", "Person Group"),
    "owner_group": ("OWNERGROUP", "Owner Group"),
    "sne_constraint": ("SNECONSTRAINT", "Start No Earlier Than"),
    "fnl_constraint": ("FNLCONSTRAINT", "Finish No Later Than"),
}

# Per spec §1.4 "Fields explicitly NOT in FRACAS canonical schema" — these
# source columns are auto-ignored by mapping, NOT routed elsewhere. They do
# not appear in the alias table at all so they fall into unmapped_headers
# and are dropped.
_FRACAS_ALIASES: Mapping[str, tuple[str, ...]] = {
    "wonum": ("WONUM", "WO", "Work Order"),
    "orig_record_id": ("ORIGRECORDID", "Original Record ID"),
    "item_num": ("ITEMNUM", "Item", "Spare ID", "Spare Part"),
    "item_desc": ("ITEMDESC", "Item Description"),
    "item_qty": ("ITEMQTY", "Quantity", "Item Quantity"),
    "total_regular_hrs": ("TOTAL_REGULARHRS", "TOTAL REGULAR HRS", "Total Regular Hours"),
    "failure_problem": ("failureproblem", "Failure Problem"),
    "failure_cause": ("failurecause", "Failure Cause"),
    "failure_remedy": ("failureremedy", "Failure Remedy"),
}

_FRACAS_AUTO_IGNORED: frozenset = frozenset(
    _canon_key(name)
    for name in (
        "description",
        "worktype",
        "location",
        "assetnum",
        "ccavailability",
        "status",
        "ccreliability",
        "ccworkunderwarranty",
        "ccwarrantycomments",
        "cctrdelay",
        "ccdepartment",
        "actstart",
        "actfinish",
        "reportdate",
        "affecteddate",
        "ownergroup",
        "persongroup",
    )
)

_ASSET_ALIASES: Mapping[str, tuple[str, ...]] = {
    "asset_tag": ("ASSETTAG", "Asset Tag", "Tag"),
    "asset_description": ("ASSETDESCRIPTION", "Asset Description", "Description"),
    "system": ("SYSTEM", "System"),
    "subsystem": ("SUBSYSTEM", "Subsystem"),
    "equipment_parent": ("EQUIPMENTPARENT", "Equipment Parent", "Parent"),
    "location": ("LOCATION", "Location"),
    "line": ("LINE", "Line", "CCLINE", "Route"),
    "asset_class": ("ASSETCLASS", "Asset Class", "Class"),
    "is_rotatable": ("ISROTATABLE", "Is Rotatable", "Rotatable"),
    "install_date": ("INSTALLDATE", "Install Date"),
    "removal_date": ("REMOVALDATE", "Removal Date"),
    "manufacturer": ("MANUFACTURER", "Manufacturer", "OEM"),
    "model": ("MODEL", "Model"),
    "serial_number": ("SERIALNUMBER", "Serial Number", "Serial"),
}

_FAILURE_CODE_ALIASES: Mapping[str, tuple[str, ...]] = {
    "code": ("CODE", "Failure Code", "Code"),
    "description": ("DESCRIPTION", "Description"),
    "category": ("CATEGORY", "Category"),
    "subcategory": ("SUBCATEGORY", "Subcategory"),
}

_PM_SCHEDULE_ALIASES: Mapping[str, tuple[str, ...]] = {
    "asset_tag": ("ASSETTAG", "Asset Tag"),
    "pm_task_id": ("PMTASKID", "PM Task ID", "Task ID"),
    "pm_description": ("PMDESCRIPTION", "PM Description", "Description"),
    "frequency_days": ("FREQUENCYDAYS", "Frequency Days", "Frequency"),
    "last_completed": ("LASTCOMPLETED", "Last Completed"),
    "job_plan_reference": ("JOBPLANREFERENCE", "Job Plan Reference", "Job Plan"),
}

# OR-001 / ADR-005 D-5 / EP-02-US-019. Maps (PERSONGROUP, OWNERGROUP) to a
# canonical System grouping. Source columns mirror the Maximo names plus
# common analyst variants ("PG"/"OG" shorthand, "System" alone).
_SYSTEM_MAPPING_ALIASES: Mapping[str, tuple[str, ...]] = {
    "person_group": ("PERSONGROUP", "Person Group", "PG"),
    "owner_group": ("OWNERGROUP", "Owner Group", "OG"),
    "system_code": ("SYSTEM_CODE", "System Code", "SYSTEM", "System"),
    "system_label": ("SYSTEM_LABEL", "System Label", "Label"),
}


_FAMILY_ALIASES: Mapping[str, Mapping[str, tuple[str, ...]]] = {
    "work_order": _WO_ALIASES,
    "fracas": _FRACAS_ALIASES,
    "asset": _ASSET_ALIASES,
    "failure_code": _FAILURE_CODE_ALIASES,
    "pm_schedule": _PM_SCHEDULE_ALIASES,
    "system_mapping": _SYSTEM_MAPPING_ALIASES,
}

_FAMILY_AUTO_IGNORED: Mapping[str, frozenset] = {
    "fracas": _FRACAS_AUTO_IGNORED,
}


class AdapterMapper:
    """Stage 2: header → canonical-name remapping.

    Construct one per file family. Pass an explicit override map to short-
    circuit alias lookup for headers that the auto-detector cannot resolve
    (e.g. user-confirmed mappings from the upload preview, per spec §1.9).
    """

    def __init__(
        self,
        file_family: str,
        *,
        override_mapping: Optional[Mapping[str, str]] = None,
    ) -> None:
        if file_family not in _FAMILY_ALIASES:
            raise ValueError(
                f"Unknown file_family {file_family!r}. "
                f"Expected one of: {sorted(_FAMILY_ALIASES)}"
            )
        self._file_family = file_family
        self._aliases = _FAMILY_ALIASES[file_family]
        self._auto_ignored = _FAMILY_AUTO_IGNORED.get(file_family, frozenset())
        self._lookup = self._build_lookup(self._aliases)
        self._override = {
            _canon_key(src): canon for src, canon in (override_mapping or {}).items()
        }

    @property
    def file_family(self) -> str:
        return self._file_family

    @staticmethod
    def _build_lookup(aliases: Mapping[str, tuple[str, ...]]) -> dict:
        lookup: dict = {}
        for canonical, source_names in aliases.items():
            lookup[_canon_key(canonical)] = canonical
            for src in source_names:
                lookup[_canon_key(src)] = canonical
        return lookup

    def resolve_headers(
        self, headers: Iterable[str]
    ) -> tuple[dict, list[str]]:
        """Return (header→canonical mapping, unmapped headers)."""

        mapping: dict = {}
        unmapped: list[str] = []
        seen_canonical: set = set()

        for header in headers:
            key = _canon_key(header)
            if not key:
                continue

            if key in self._override:
                canonical = self._override[key]
            elif key in self._lookup:
                canonical = self._lookup[key]
            elif key in self._auto_ignored:
                continue
            else:
                unmapped.append(header)
                continue

            if canonical in seen_canonical:
                raise ValueError(
                    f"Multiple source columns mapped to canonical "
                    f"{canonical!r} (latest: {header!r})"
                )
            mapping[header] = canonical
            seen_canonical.add(canonical)

        return mapping, unmapped

    def map_rows(
        self,
        rows: Iterable[Mapping[str, str]],
        header_mapping: Mapping[str, str],
    ) -> Iterator[MappedRow]:
        """Apply a header mapping to an iterable of source rows.

        Source columns absent from `header_mapping` are dropped.
        """

        for index, row in enumerate(rows):
            data: dict = {}
            for source_col, canonical in header_mapping.items():
                if source_col in row:
                    data[canonical] = row[source_col]
            yield MappedRow(row_index=index, data=data)

    def map_csv(
        self,
        source: Union[str, Path, IO[str]],
        *,
        encoding: str = "utf-8-sig",
        delimiter: str = ",",
    ) -> MappingResult:
        """Convenience entry point: parse a CSV and return a MappingResult."""

        if isinstance(source, (str, Path)):
            handle = Path(source).open("r", encoding=encoding, newline="")
            close_after = True
        else:
            handle = source
            close_after = False

        try:
            reader = csv.DictReader(handle, delimiter=delimiter)
            headers = list(reader.fieldnames or [])
            mapping, unmapped = self.resolve_headers(headers)
            rows = list(self.map_rows(reader, mapping))
        finally:
            if close_after:
                handle.close()

        return MappingResult(
            file_family=self._file_family,
            detected_headers=headers,
            mapping=mapping,
            unmapped_headers=unmapped,
            rows=rows,
        )
