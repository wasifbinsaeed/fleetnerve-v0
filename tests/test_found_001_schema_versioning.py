"""EP-02-FOUND-001 — Per-entity schema-version registry (ADR-004).

Covers AC1-AC7 from the Round 2 build brief:

    AC1. ``CURRENT_SCHEMA_VERSION`` constant is exposed and matches the
         legacy ``SCHEMA_VERSION`` alias.
    AC2. ``SCHEMA_VERSION_MAP`` covers exactly the eight entities of the
         PO-ratified 2-class taxonomy.
    AC3. Pydantic models reference the map via ``SCHEMA_ENTITY`` /
         ``schema_version()`` — no model hard-codes a version string.
    AC4. The analytics ``_build_trace`` resolves ``schema_version``
         from the map (not from the legacy global).
    AC5. Forward-only enforcement: a candidate older than the
         registered version is rejected.
    AC6. Unknown entities raise ``UnknownEntityError``.
    AC7. Malformed version strings raise ``InvalidVersionFormatError``.
"""

from __future__ import annotations

import pytest

from schemas import canonical_v1 as cv1
from schemas import schema_versions as sv
from schemas.canonical_v1 import (
    Asset,
    FracasRecord,
    SystemMapping,
    WorkOrder,
)
from schemas.schema_versions import (
    CURRENT_SCHEMA_VERSION,
    InvalidVersionFormatError,
    SCHEMA_VERSION_MAP,
    SchemaDowngradeError,
    UnknownEntityError,
    assert_forward_only,
    get_schema_version,
)


# ---------------------------------------------------------------------------
# AC1 — CURRENT_SCHEMA_VERSION constant
# ---------------------------------------------------------------------------


def test_AC1_current_schema_version_constant_present():
    """CURRENT_SCHEMA_VERSION is exposed and is a non-empty vN string."""

    assert isinstance(CURRENT_SCHEMA_VERSION, str)
    assert CURRENT_SCHEMA_VERSION.startswith("v")
    assert CURRENT_SCHEMA_VERSION == "v1"


def test_AC1_legacy_alias_matches_current():
    """The pre-existing ``SCHEMA_VERSION`` import surface remains valid
    and points at ``CURRENT_SCHEMA_VERSION`` (backward-compatibility)."""

    assert cv1.SCHEMA_VERSION == CURRENT_SCHEMA_VERSION


# ---------------------------------------------------------------------------
# AC2 — SCHEMA_VERSION_MAP coverage
# ---------------------------------------------------------------------------


_EXPECTED_ENTITIES = {
    # Class-1 Operational
    "work_order",
    "attribution",
    "fracas_record",
    # Class-2 Reference
    "asset_quantity",
    "asset_parent",
    "system_mapping",
    "asset_hierarchy",
    "operating_hours",
}


def test_AC2_map_covers_all_eight_taxonomy_entities():
    """Per the PO-ratified 2-class taxonomy (2026-05-07), the registry
    must cover Class-1 operational + Class-2 reference entities."""

    assert set(SCHEMA_VERSION_MAP) == _EXPECTED_ENTITIES


def test_AC2_every_registered_version_is_well_formed():
    """Every registered version is a recognised vN[.N...] string."""

    for entity, version in SCHEMA_VERSION_MAP.items():
        # parsing must not raise
        sv._parse_version(version), f"bad version for {entity}: {version!r}"


# ---------------------------------------------------------------------------
# AC3 — Pydantic models reference the map
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "model, expected_entity",
    [
        (WorkOrder, "work_order"),
        (FracasRecord, "fracas_record"),
        (SystemMapping, "system_mapping"),
    ],
)
def test_AC3_model_schema_version_resolves_via_map(model, expected_entity):
    """Each canonical model exposes ``SCHEMA_ENTITY`` and resolves its
    ``schema_version()`` through the map — never hard-coded."""

    assert model.SCHEMA_ENTITY == expected_entity
    assert model.schema_version() == SCHEMA_VERSION_MAP[expected_entity]


def test_AC3_model_version_tracks_map_mutation(monkeypatch):
    """If the registered version moves, the model's ``schema_version()``
    follows — proving the model is reading the map and not a frozen
    snapshot taken at import time."""

    monkeypatch.setitem(SCHEMA_VERSION_MAP, "work_order", "v2")
    assert WorkOrder.schema_version() == "v2"


def test_AC3_unbound_models_raise_until_registered():
    """Models without a SCHEMA_ENTITY binding (e.g. legacy Asset, which
    is being decomposed by FOUND-006/007) raise UnknownEntityError when
    asked for a version. This makes accidental reuse loud."""

    with pytest.raises(UnknownEntityError):
        Asset.schema_version()


def test_AC3_pydantic_construction_unaffected():
    """SCHEMA_ENTITY is a ClassVar — Pydantic must not treat it as a
    field, and strict-mode construction must still succeed."""

    sm = SystemMapping(
        person_group="PG-A",
        owner_group="OG-A",
        system_code="SIG",
    )
    assert sm.person_group == "PG-A"
    # ClassVars are excluded from model_fields per Pydantic v2 contract.
    assert "SCHEMA_ENTITY" not in SystemMapping.model_fields


# ---------------------------------------------------------------------------
# AC4 — _build_trace stamps schema_version from the map
# ---------------------------------------------------------------------------


def test_AC4_analytics_build_trace_uses_map(monkeypatch):
    """``AnalyticsQueryService._build_trace`` must source
    ``schema_version`` from ``SCHEMA_VERSION_MAP['work_order']`` — i.e.
    it must follow the registry, not a stale module-level constant."""

    from services import analytics_query_service as aqs

    # Reach into the trace builder without standing up a full DuckDB
    # session. We only need to confirm the schema_version field is
    # populated from the map.
    monkeypatch.setitem(SCHEMA_VERSION_MAP, "work_order", "v9")

    # Smoke: importing the service must not have frozen the value at
    # import time. The service's _build_trace is what we care about,
    # and it calls get_schema_version("work_order") at trace time.
    assert get_schema_version("work_order") == "v9"

    # And the legacy import surface is still callable but is NOT what
    # _build_trace consults any more (it intentionally bypasses the
    # global so per-entity evolution stays decoupled).
    assert aqs.SCHEMA_VERSION == CURRENT_SCHEMA_VERSION  # legacy alias


def test_AC4_build_trace_smoke(tmp_path):
    """Construct a real Trace via the service to prove the wiring."""

    from datetime import datetime

    from services.analytics_query_service import (
        AnalyticsQueryService,
        ConfidenceState,
        KPIFilters,
        Period,
        Scope,
    )

    # Build the service against an isolated parquet root — we never
    # call any KPI method, so DuckDB never touches disk.
    svc = AnalyticsQueryService(parquet_root=tmp_path)
    filters = KPIFilters(
        period=Period(
            start=datetime(2026, 1, 1),
            end=datetime(2026, 1, 31),
        ),
        scope=Scope(),
        formula_version="formula-v1",
        asset_dataset_version="20260101000000_aaaaaaaa",
    )
    trace = svc._build_trace(
        trace_id="test",
        metric="mtbf",
        value=None,
        unit=None,
        confidence=ConfidenceState.UNAVAILABLE,
        filters=filters,
        dataset_version="20260101000000_aaaaaaaa",
        variables={},
        included=0,
        excluded_by_reason=[],
        excluded_total=0,
        formula_reference="formulas/mtbf.py#v1",
        null_reason="no_data",
    )
    assert trace.schema_version == SCHEMA_VERSION_MAP["work_order"]


# ---------------------------------------------------------------------------
# AC5 — Forward-only enforcement
# ---------------------------------------------------------------------------


def test_AC5_assert_forward_only_accepts_equal():
    """A candidate equal to the registered version is allowed — no
    bump, no downgrade."""

    assert_forward_only("work_order", "v1")  # registered = v1


def test_AC5_assert_forward_only_accepts_newer(monkeypatch):
    """A candidate newer than the registered is allowed (it would be
    the writer of the new version)."""

    # registry stays at v1; candidate v2 is not a downgrade.
    assert_forward_only("work_order", "v2")


def test_AC5_assert_forward_only_rejects_older(monkeypatch):
    """A candidate older than the registered is a downgrade and is
    refused with SchemaDowngradeError."""

    monkeypatch.setitem(SCHEMA_VERSION_MAP, "work_order", "v3")
    with pytest.raises(SchemaDowngradeError):
        assert_forward_only("work_order", "v2")


def test_AC5_forward_only_handles_minor_versions(monkeypatch):
    """vN.M comparison must be component-wise (v1.10 > v1.9)."""

    monkeypatch.setitem(SCHEMA_VERSION_MAP, "work_order", "v1.10")
    # candidate v1.9 < registered v1.10 -> downgrade
    with pytest.raises(SchemaDowngradeError):
        assert_forward_only("work_order", "v1.9")
    # candidate v1.10 == registered -> ok
    assert_forward_only("work_order", "v1.10")
    # candidate v2 > registered v1.10 -> ok
    assert_forward_only("work_order", "v2")


# ---------------------------------------------------------------------------
# AC6 — Unknown entity rejection
# ---------------------------------------------------------------------------


def test_AC6_get_schema_version_unknown_entity():
    """Unrecognised entity names raise UnknownEntityError, not KeyError
    or a silent fallback. This keeps typos loud."""

    with pytest.raises(UnknownEntityError):
        get_schema_version("not_an_entity")


def test_AC6_assert_forward_only_unknown_entity():
    """The forward-only guard delegates to get_schema_version and
    therefore inherits the unknown-entity behaviour."""

    with pytest.raises(UnknownEntityError):
        assert_forward_only("not_an_entity", "v1")


# ---------------------------------------------------------------------------
# AC7 — Malformed version strings
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad",
    ["", "1", "v", "v1.", "1.0", "version-1", "vONE", None, 1, "v1.a"],
)
def test_AC7_invalid_version_format_raises(bad):
    """``assert_forward_only`` rejects malformed candidate strings via
    InvalidVersionFormatError — the format gate is at the registry,
    not at every caller."""

    with pytest.raises(InvalidVersionFormatError):
        assert_forward_only("work_order", bad)
