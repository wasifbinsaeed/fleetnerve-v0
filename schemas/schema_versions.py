"""Per-entity schema version registry — EP-02-FOUND-001 (ADR-004).

Single source of truth for canonical entity schema versions. Per
ADR-004, each canonical entity carries its own ``schema_version`` so
individual entities can evolve without forcing a system-wide bump.

This module supersedes the prior single-global ``SCHEMA_VERSION``
constant in ``schemas.canonical_v1``. That constant is preserved as a
backward-compatible alias for the active backend release; new code
should call :func:`get_schema_version` against an entity name from
:data:`SCHEMA_VERSION_MAP` instead.

Taxonomy (PO-ratified 2026-05-07):
    Class-1 Operational : work_order, attribution, fracas_record
    Class-2 Reference   : asset_quantity, asset_parent, system_mapping,
                          asset_hierarchy, operating_hours

Versions are forward-only — once an entity advances to ``v2``, no
producer is allowed to write rows tagged with an older version. This
is enforced at runtime via :func:`assert_forward_only`.
"""

from __future__ import annotations

import re

CURRENT_SCHEMA_VERSION: str = "v1"
"""Active backend release version. Retained for legacy callers; new
code should resolve versions through :func:`get_schema_version`."""


SCHEMA_VERSION_MAP: dict = {
    # Class-1 Operational
    "work_order":      "v1",
    "attribution":     "v1",
    "fracas_record":   "v1",
    # Class-2 Reference
    "asset_quantity":  "v1",
    "asset_parent":    "v1",
    "system_mapping":  "v1",
    "asset_hierarchy": "v1",
    "operating_hours": "v1",
}
"""Canonical entity name -> active schema_version string. Authoritative
for all ingestion writers, parquet metadata stamps, and trace fields.

Keys are stable identifiers used in:
    - Parquet partition roots (``<root>/<entity>/dataset_version=...``)
    - Parquet schema metadata (``schema_version`` key)
    - Trace records emitted by the analytics query service
"""


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class SchemaVersionError(ValueError):
    """Base class for schema-version registry failures."""


class UnknownEntityError(SchemaVersionError):
    """Raised when an entity is not registered in SCHEMA_VERSION_MAP."""


class SchemaDowngradeError(SchemaVersionError):
    """Raised when forward-only enforcement detects a downgrade attempt."""


class InvalidVersionFormatError(SchemaVersionError):
    """Raised when a version string is not in vN[.N[.N...]] format."""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


_VERSION_RE = re.compile(r"^v(\d+)(?:\.\d+)*$")


def _parse_version(v) -> tuple:
    """Parse 'v1', 'v1.2', 'v2.0.3' into a tuple of ints for ordering."""

    if not isinstance(v, str) or not _VERSION_RE.match(v):
        raise InvalidVersionFormatError(
            f"version {v!r} is not in the expected vN[.N...] format"
        )
    return tuple(int(p) for p in v[1:].split("."))


def get_schema_version(entity: str) -> str:
    """Return the registered ``schema_version`` for an entity name.

    Raises :class:`UnknownEntityError` if the entity is not in
    :data:`SCHEMA_VERSION_MAP`.
    """

    try:
        return SCHEMA_VERSION_MAP[entity]
    except KeyError as exc:
        registered = sorted(SCHEMA_VERSION_MAP)
        raise UnknownEntityError(
            f"Entity {entity!r} is not registered in SCHEMA_VERSION_MAP. "
            f"Registered entities: {registered}"
        ) from exc


def assert_forward_only(entity: str, candidate: str) -> None:
    """Reject ``candidate`` if it is older than the registered version.

    Schema versions advance monotonically per ADR-004: a writer that
    attempts to stamp Parquet metadata with ``v1`` after the registry
    has moved to ``v2`` would corrupt the schema-version contract that
    the analytics service relies on for cross-version isolation.

    Equality is allowed; only strictly-older candidates are rejected.
    """

    current = get_schema_version(entity)
    if _parse_version(candidate) < _parse_version(current):
        raise SchemaDowngradeError(
            f"Entity {entity!r}: candidate version {candidate!r} is "
            f"older than the registered version {current!r}. Schema "
            f"versions are forward-only per ADR-004."
        )


__all__ = [
    "CURRENT_SCHEMA_VERSION",
    "SCHEMA_VERSION_MAP",
    "SchemaVersionError",
    "UnknownEntityError",
    "SchemaDowngradeError",
    "InvalidVersionFormatError",
    "get_schema_version",
    "assert_forward_only",
]
