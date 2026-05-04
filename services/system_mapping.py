"""SystemMapping reference-data lookup service (EP-02-US-019 / OR-001).

Resolves ``(PERSONGROUP, OWNERGROUP) -> System`` against versioned
SystemMapping snapshots stored under the ADR-002 Parquet layout, and
emits diagnostics on unmapped pairs found in WO data.

Scope (per the revised EP-02-US-019 brief):
    - Reference-data lookup primitives only.
    - This service does NOT modify the analytics query service or any
      metric trace — both of those land in EP-02-US-020.
    - The standing rule against new analytics functions (services/
      analytics_query_service.py) is preserved: this is a reference-data
      service, not analytics. It uses pyarrow directly for reads — no
      DuckDB connection is opened.

Versioning:
    Every SystemMapping upload creates a new ``dataset_version=`` Parquet
    snapshot under ``<parquet_root>/system_mapping/``. The "active" version
    is the lex-greatest one on disk per ADR-001's last-5 retention rule.
    The ``YYYYMMDDHHMMSS_<short_hash>`` format produced by
    ``services.ingestion.parquet_writer.generate_dataset_version`` sorts
    chronologically.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import pyarrow.parquet as pq
from pydantic import BaseModel, ConfigDict


# ---------------------------------------------------------------------------
# Public Pydantic response models
# ---------------------------------------------------------------------------


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ActiveMappingVersion(_Strict):
    """Result of get_active_system_mapping_version()."""

    active_version_id: Optional[str]
    active_row_count: int
    activated_at: Optional[datetime]


class ResolveResult(_Strict):
    """Result of resolve_system()."""

    person_group: str
    owner_group: str
    system_code: Optional[str]
    system_label: Optional[str]
    match_status: str  # 'matched' | 'unmapped'
    mapping_version: str


class UnmappedPair(_Strict):
    """One row in the unmapped-pair breakdown."""

    person_group: str
    owner_group: str
    affected_wo_count: int
    sample_wonum_values: list


class MappingDiagnostics(_Strict):
    """Result of get_system_mapping_diagnostics()."""

    dataset_version: str
    mapping_version: str
    unmapped_wonum_count: int
    unmapped_pair_count: int
    unmapped_pair_breakdown: list


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class SystemMappingError(RuntimeError):
    """Base class for system-mapping service failures."""


class NoActiveMappingError(SystemMappingError):
    """Raised when no SystemMapping snapshot exists yet."""


class MappingVersionNotFoundError(SystemMappingError):
    """Raised when the requested mapping_version is not on disk."""


class WoDatasetNotFoundError(SystemMappingError):
    """Raised when get_system_mapping_diagnostics is called against a
    WO dataset_version that doesn't exist."""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


_SAMPLE_WONUMS_PER_PAIR = 5


def _system_mapping_root(parquet_root: Path) -> Path:
    return Path(parquet_root) / "system_mapping"


def _mapping_version_dir(parquet_root: Path, mapping_version: str) -> Path:
    return _system_mapping_root(parquet_root) / f"dataset_version={mapping_version}"


def _wo_version_dir(parquet_root: Path, dataset_version: str) -> Path:
    return Path(parquet_root) / "work_order" / f"dataset_version={dataset_version}"


def _list_mapping_versions(parquet_root: Path) -> list:
    """Return all SystemMapping versions on disk, lex-ordered ascending.

    Each entry is the bare ``dataset_version`` string (no ``dataset_version=``
    prefix). Returns an empty list if no system_mapping snapshots exist.
    """

    root = _system_mapping_root(parquet_root)
    if not root.exists():
        return []
    versions: list = []
    for child in root.iterdir():
        if child.is_dir() and child.name.startswith("dataset_version="):
            versions.append(child.name[len("dataset_version="):])
    versions.sort()
    return versions


def _read_mapping_table(
    parquet_root: Path, mapping_version: str, *, columns: Optional[list] = None
):
    base = _mapping_version_dir(parquet_root, mapping_version)
    if not base.exists() or not any(base.rglob("*.parquet")):
        raise MappingVersionNotFoundError(
            f"No SystemMapping snapshot at dataset_version={mapping_version}"
        )
    return pq.read_table(base, columns=columns)


def _activated_at(parquet_root: Path, mapping_version: str) -> Optional[datetime]:
    """Read the ingestion_timestamp metadata stamped on the Parquet
    file by ParquetWriter (ADR-004 §2)."""

    base = _mapping_version_dir(parquet_root, mapping_version)
    sample: Optional[Path] = None
    for f in base.rglob("*.parquet"):
        sample = f
        break
    if sample is None:
        return None
    schema_md = pq.read_schema(sample).metadata or {}
    decoded = {
        (k.decode() if isinstance(k, bytes) else k):
            (v.decode() if isinstance(v, bytes) else v)
        for k, v in schema_md.items()
    }
    iso = decoded.get("ingestion_timestamp")
    if iso is None:
        return None
    try:
        return datetime.fromisoformat(iso)
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _CachedLookup:
    """Per-call lookup cache: (PG, OG) -> (system_code, system_label)."""

    table: dict


class SystemMappingService:
    """SystemMapping reference-data lookup service.

    Stateless beyond the Parquet root reference. Each call re-reads the
    relevant snapshot — Parquet reads are fast for reference-sized tables
    (24 rows for v0 per OR-001's locked mapping). Caching a hot version
    is a future optimisation if profile data justifies it.
    """

    def __init__(self, parquet_root) -> None:
        self._parquet_root = Path(parquet_root).resolve()

    @property
    def parquet_root(self) -> Path:
        return self._parquet_root

    # -----------------------------------------------------------------
    # AC6 — get_active_system_mapping_version
    # -----------------------------------------------------------------

    def get_active_system_mapping_version(self) -> ActiveMappingVersion:
        """Return the most recent SystemMapping snapshot on disk.

        Per ADR-001's last-5 retention rule, "active" = lex-greatest
        ``dataset_version`` (chronologically most recent given the
        YYYYMMDDHHMMSS_<short_hash> format). Returns an empty record
        when no SystemMapping has ever been ingested.
        """

        versions = _list_mapping_versions(self._parquet_root)
        if not versions:
            return ActiveMappingVersion(
                active_version_id=None,
                active_row_count=0,
                activated_at=None,
            )
        active = versions[-1]
        try:
            table = _read_mapping_table(
                self._parquet_root, active, columns=["person_group"]
            )
        except MappingVersionNotFoundError:
            return ActiveMappingVersion(
                active_version_id=None,
                active_row_count=0,
                activated_at=None,
            )
        return ActiveMappingVersion(
            active_version_id=active,
            active_row_count=table.num_rows,
            activated_at=_activated_at(self._parquet_root, active),
        )

    # -----------------------------------------------------------------
    # AC5 — resolve_system
    # -----------------------------------------------------------------

    def resolve_system(
        self,
        person_group: str,
        owner_group: str,
        mapping_version: Optional[str] = None,
    ) -> ResolveResult:
        """Resolve one (PG, OG) tuple against a SystemMapping version.

        If ``mapping_version`` is None, uses the active version. Returns
        a result with ``match_status='unmapped'`` and ``system_code=None``
        when the pair is not in the mapping.
        """

        if mapping_version is None:
            active = self.get_active_system_mapping_version()
            if active.active_version_id is None:
                raise NoActiveMappingError(
                    "No SystemMapping snapshot exists yet — upload one first."
                )
            mapping_version = active.active_version_id

        lookup = self._build_lookup(mapping_version)
        key = (person_group, owner_group)
        match = lookup.table.get(key)
        if match is None:
            return ResolveResult(
                person_group=person_group,
                owner_group=owner_group,
                system_code=None,
                system_label=None,
                match_status="unmapped",
                mapping_version=mapping_version,
            )
        code, label = match
        return ResolveResult(
            person_group=person_group,
            owner_group=owner_group,
            system_code=code,
            system_label=label or code,
            match_status="matched",
            mapping_version=mapping_version,
        )

    # -----------------------------------------------------------------
    # AC7 — get_system_mapping_diagnostics
    # -----------------------------------------------------------------

    def get_system_mapping_diagnostics(
        self,
        dataset_version: str,
        mapping_version: Optional[str] = None,
    ) -> MappingDiagnostics:
        """Walk the WO snapshot at ``dataset_version`` and report every
        ``(PERSONGROUP, OWNERGROUP)`` pair that the active SystemMapping
        cannot resolve. Output drives the Data Quality dashboard
        diagnostic surface per OR-001.
        """

        if mapping_version is None:
            active = self.get_active_system_mapping_version()
            if active.active_version_id is None:
                raise NoActiveMappingError(
                    "No SystemMapping snapshot exists yet — upload one first."
                )
            mapping_version = active.active_version_id

        wo_root = _wo_version_dir(self._parquet_root, dataset_version)
        if not wo_root.exists() or not any(wo_root.rglob("*.parquet")):
            raise WoDatasetNotFoundError(
                f"No WO snapshot at dataset_version={dataset_version}"
            )

        lookup = self._build_lookup(mapping_version)
        wo_table = pq.read_table(
            wo_root, columns=["wonum", "person_group", "owner_group"]
        )

        # Aggregate unmapped pairs in a single pass.
        breakdown: dict = {}
        unmapped_wonum_count = 0
        for row in wo_table.to_pylist():
            pg = row.get("person_group")
            og = row.get("owner_group")
            wonum = row.get("wonum")
            key = (pg, og)
            if key in lookup.table:
                continue
            unmapped_wonum_count += 1
            entry = breakdown.setdefault(
                key, {"count": 0, "samples": []}
            )
            entry["count"] += 1
            if (
                len(entry["samples"]) < _SAMPLE_WONUMS_PER_PAIR
                and wonum is not None
            ):
                entry["samples"].append(str(wonum))

        # Deterministic order: by descending affected count, then
        # by (pg, og) alphabetically.
        ordered_keys = sorted(
            breakdown.keys(),
            key=lambda k: (
                -breakdown[k]["count"],
                "" if k[0] is None else k[0],
                "" if k[1] is None else k[1],
            ),
        )
        unmapped_breakdown = [
            UnmappedPair(
                person_group="" if k[0] is None else k[0],
                owner_group="" if k[1] is None else k[1],
                affected_wo_count=breakdown[k]["count"],
                sample_wonum_values=breakdown[k]["samples"],
            )
            for k in ordered_keys
        ]

        return MappingDiagnostics(
            dataset_version=dataset_version,
            mapping_version=mapping_version,
            unmapped_wonum_count=unmapped_wonum_count,
            unmapped_pair_count=len(unmapped_breakdown),
            unmapped_pair_breakdown=unmapped_breakdown,
        )

    # -----------------------------------------------------------------
    # Internal lookup builder
    # -----------------------------------------------------------------

    def _build_lookup(self, mapping_version: str) -> _CachedLookup:
        table = _read_mapping_table(
            self._parquet_root,
            mapping_version,
            columns=["person_group", "owner_group", "system_code", "system_label"],
        )
        lookup: dict = {}
        for row in table.to_pylist():
            key = (row.get("person_group"), row.get("owner_group"))
            lookup[key] = (row.get("system_code"), row.get("system_label"))
        return _CachedLookup(table=lookup)


__all__ = [
    "SystemMappingService",
    "ActiveMappingVersion",
    "ResolveResult",
    "UnmappedPair",
    "MappingDiagnostics",
    "SystemMappingError",
    "NoActiveMappingError",
    "MappingVersionNotFoundError",
    "WoDatasetNotFoundError",
]
