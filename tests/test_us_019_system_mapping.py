"""EP-02-US-019 regression tests — SystemMapping reference entity.

Tests cover the four T-019 cases from the revised brief:

    T-019-1 — Fully mapped dataset
    T-019-2 — Partially unmapped dataset (diagnostics surface)
    T-019-3 — Duplicate (PG, OG) rejection
    T-019-5 — Stored WO immutability (no derived system field written)

T-019-4 (version change reflected in trace) is deferred to US-020 per
PM directive 2026-05-04 — US-019 owns infrastructure only; trace
changes land in US-020.
"""

from __future__ import annotations

import io
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pytest


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _ingest_wo(parquet_root: Path, csv_bytes: bytes) -> str:
    from services.ingestion import (
        AdapterMapper, DatasetMetadata, Normalizer, ParquetWriter, RawStore,
    )
    from services.ingestion.parquet_writer import generate_dataset_version

    store = RawStore(parquet_root.parent / "raw")
    s = store.store(
        io.BytesIO(csv_bytes), file_family="work_order",
        original_filename="wo.csv", uploaded_by="qa@x",
    )
    nresult = Normalizer("work_order").normalize(
        AdapterMapper("work_order").map_csv(store.open_text(s)).rows
    )
    dv = generate_dataset_version()
    ParquetWriter(parquet_root).write(
        nresult.records,
        metadata=DatasetMetadata(
            schema_version="v1",
            dataset_version=dv,
            ingestion_timestamp=datetime.now(timezone.utc),
            formula_version="formula-v1",
        ),
    )
    return dv


@pytest.fixture
def workspace():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(os.path.realpath(tmp))
        (root / "raw").mkdir()
        (root / "parquet").mkdir()
        yield root


@pytest.fixture
def app_client_for(workspace):
    """Build a TestClient bound to the workspace fixture."""

    def _build():
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from api.routes.ingest import (
            IngestionConfig, configure_ingestion, router,
        )
        from services.recompute import InMemorySnapshotRegistry

        configure_ingestion(IngestionConfig(
            raw_store_root=workspace / "raw",
            parquet_root=workspace / "parquet",
            snapshot_registry=InMemorySnapshotRegistry(),
        ))
        app = FastAPI()
        app.include_router(router)
        return TestClient(app, raise_server_exceptions=False)

    return _build


def _commit_system_mapping_via_api(client, csv_bytes: bytes) -> dict:
    """Run /api/ingest/preview + /api/ingest/commit for system_mapping.
    Returns the commit response body. Auto-detection won't pick
    system_mapping; we set dataset_type explicitly."""

    r = client.post(
        "/api/ingest/preview",
        files={"file": ("sm.csv", csv_bytes, "text/csv")},
        data={"uploaded_by": "qa@x"},
    )
    if r.status_code != 200:
        return {"_preview_status": r.status_code, "_preview_body": r.json()}
    raw_id = r.json()["raw_id"]
    r = client.post("/api/ingest/commit", json={
        "raw_id": raw_id,
        "mapping": {},
        "dataset_type": "system_mapping",
        "uploaded_by": "qa@x",
    })
    return {"status_code": r.status_code, "body": r.json()}


# ---------------------------------------------------------------------------
# AC4 — schema sanity
# ---------------------------------------------------------------------------


def test_AC4_system_mapping_pydantic_model_is_present():
    from schemas.canonical_v1 import SystemMapping

    fields = SystemMapping.model_fields
    assert {"person_group", "owner_group", "system_code", "system_label"} == set(fields)
    for required in ("person_group", "owner_group", "system_code"):
        assert fields[required].is_required(), f"{required} must be required"
    assert not fields["system_label"].is_required()


def test_AC4_system_mapping_in_canonical_fields_dropdown(workspace, app_client_for):
    """Preview surfaces SystemMapping fields when the user picks
    system_mapping from the dataset_type dropdown. The frontend uses
    canonical_fields to populate per-entity mapping options."""

    from api.routes.ingest import _canonical_fields_for

    fields = _canonical_fields_for("system_mapping")
    names = {f.name for f in fields}
    assert {"person_group", "owner_group", "system_code", "system_label"} == names


# ---------------------------------------------------------------------------
# AC1 — upload via existing reference-data flow
# AC3 — new dataset_version per upload
# ---------------------------------------------------------------------------


def test_AC1_AC3_system_mapping_uploads_via_existing_flow(
    workspace, app_client_for
):
    """A SystemMapping CSV uploads through /api/ingest/preview +
    /api/ingest/commit. Each upload mints a new dataset_version
    (Parquet-versioned, matches Asset Hierarchy pattern)."""

    client = app_client_for()
    csv_a = (
        b"PERSONGROUP,OWNERGROUP,SYSTEM_CODE,SYSTEM_LABEL\n"
        b"BACSMC,MECIVIL,CIVIL,Civil Works\n"
        b"SIGCOOR1,MESMNS,SIG,Signalling\n"
    )
    out_a = _commit_system_mapping_via_api(client, csv_a)
    assert out_a["status_code"] == 201, out_a
    dv_a = out_a["body"]["dataset_version"]
    assert dv_a, "no dataset_version returned"

    # Second upload mints a different dataset_version.
    csv_b = (
        b"PERSONGROUP,OWNERGROUP,SYSTEM_CODE\n"
        b"BACSMC,MECIVIL,CIVIL\n"
        b"SIGCOOR1,MESMNS,SIG\n"
        b"RSTCOOR1,MESMNS,RST\n"
    )
    out_b = _commit_system_mapping_via_api(client, csv_b)
    assert out_b["status_code"] == 201, out_b
    dv_b = out_b["body"]["dataset_version"]
    assert dv_b != dv_a, "dataset_version should advance on each upload"

    # Both versions are on disk (last-5 retention rule).
    sm_root = workspace / "parquet" / "system_mapping"
    versions_on_disk = sorted(
        d.name for d in sm_root.iterdir() if d.is_dir()
    )
    assert f"dataset_version={dv_a}" in versions_on_disk
    assert f"dataset_version={dv_b}" in versions_on_disk


# ---------------------------------------------------------------------------
# AC6 — get_active_system_mapping_version
# ---------------------------------------------------------------------------


def test_AC6_get_active_system_mapping_version(workspace, app_client_for):
    """The active version is the most recent upload."""

    from services.system_mapping import SystemMappingService

    svc = SystemMappingService(workspace / "parquet")

    # Empty state: no SystemMapping uploaded yet.
    empty = svc.get_active_system_mapping_version()
    assert empty.active_version_id is None
    assert empty.active_row_count == 0

    client = app_client_for()
    csv = (
        b"PERSONGROUP,OWNERGROUP,SYSTEM_CODE\n"
        b"BACSMC,MECIVIL,CIVIL\n"
        b"SIGCOOR1,MESMNS,SIG\n"
    )
    out = _commit_system_mapping_via_api(client, csv)
    assert out["status_code"] == 201
    dv = out["body"]["dataset_version"]

    active = svc.get_active_system_mapping_version()
    assert active.active_version_id == dv
    assert active.active_row_count == 2
    assert active.activated_at is not None


# ---------------------------------------------------------------------------
# AC5 — resolve_system (matched + unmapped)
# T-019-1 — fully mapped dataset
# ---------------------------------------------------------------------------


def test_T_019_1_AC5_resolve_system_matched_and_unmapped(
    workspace, app_client_for
):
    """T-019-1 + AC5: resolve_system returns matched system for known
    pairs and 'unmapped' for unknown pairs without crashing."""

    from services.system_mapping import SystemMappingService

    client = app_client_for()
    csv = (
        b"PERSONGROUP,OWNERGROUP,SYSTEM_CODE,SYSTEM_LABEL\n"
        b"BACSMC,MECIVIL,CIVIL,Civil Works\n"
        b"SIGCOOR1,MESMNS,SIG,Signalling\n"
        b"RSTCOOR1,MESMNS,RST,Rolling Stock\n"
    )
    out = _commit_system_mapping_via_api(client, csv)
    assert out["status_code"] == 201, out
    dv = out["body"]["dataset_version"]

    svc = SystemMappingService(workspace / "parquet")

    # Known pair → matched.
    r = svc.resolve_system("SIGCOOR1", "MESMNS", mapping_version=dv)
    assert r.match_status == "matched"
    assert r.system_code == "SIG"
    assert r.system_label == "Signalling"
    assert r.mapping_version == dv

    # Active-version default works the same way.
    r2 = svc.resolve_system("BACSMC", "MECIVIL")
    assert r2.match_status == "matched"
    assert r2.system_code == "CIVIL"

    # Unknown pair → unmapped, never raises.
    r3 = svc.resolve_system("NOBODY", "NOWHERE", mapping_version=dv)
    assert r3.match_status == "unmapped"
    assert r3.system_code is None
    assert r3.system_label is None


# ---------------------------------------------------------------------------
# T-019-2 — partially unmapped dataset, diagnostics surface
# AC7 — get_system_mapping_diagnostics
# ---------------------------------------------------------------------------


def test_T_019_2_AC7_diagnostics_surface_unmapped_pairs(
    workspace, app_client_for
):
    """T-019-2 + AC7: when a WO has a (PG, OG) pair not in the
    SystemMapping, diagnostics report the pair, the affected WO count,
    and sample WONUM values."""

    from services.system_mapping import SystemMappingService

    client = app_client_for()
    # Mapping has BACSMC/MECIVIL but NOT (UNKNOWNCREW, MEFMHARD).
    sm_csv = (
        b"PERSONGROUP,OWNERGROUP,SYSTEM_CODE\n"
        b"BACSMC,MECIVIL,CIVIL\n"
        b"SIGCOOR1,MESMNS,SIG\n"
    )
    out = _commit_system_mapping_via_api(client, sm_csv)
    assert out["status_code"] == 201, out
    mapping_dv = out["body"]["dataset_version"]

    # WO data: 2 rows for the mapped pair, 3 rows for an unmapped pair.
    wo_csv = (
        b"WONUM,WORKTYPE,STATUS,DESCRIPTION,ASSETTAG,AFFECTEDDATE,PERSONGROUP,OWNERGROUP\n"
        b"WO-1,CM,COMP,a,AST-1,2026-01-05T08:00:00,BACSMC,MECIVIL\n"
        b"WO-2,CM,COMP,b,AST-1,2026-01-12T08:00:00,BACSMC,MECIVIL\n"
        b"WO-3,CM,COMP,c,AST-1,2026-02-03T08:00:00,UNKNOWNCREW,MEFMHARD\n"
        b"WO-4,CM,COMP,d,AST-1,2026-02-20T08:00:00,UNKNOWNCREW,MEFMHARD\n"
        b"WO-5,CM,COMP,e,AST-1,2026-03-08T08:00:00,UNKNOWNCREW,MEFMHARD\n"
    )
    wo_dv = _ingest_wo(workspace / "parquet", wo_csv)

    svc = SystemMappingService(workspace / "parquet")
    diag = svc.get_system_mapping_diagnostics(
        dataset_version=wo_dv, mapping_version=mapping_dv,
    )
    assert diag.unmapped_wonum_count == 3, (
        f"expected 3 unmapped WOs, got {diag.unmapped_wonum_count}"
    )
    assert diag.unmapped_pair_count == 1
    assert len(diag.unmapped_pair_breakdown) == 1
    pair = diag.unmapped_pair_breakdown[0]
    assert pair.person_group == "UNKNOWNCREW"
    assert pair.owner_group == "MEFMHARD"
    assert pair.affected_wo_count == 3
    assert set(pair.sample_wonum_values) == {"WO-3", "WO-4", "WO-5"}


def test_T_019_2_diagnostic_when_all_wo_pairs_match(
    workspace, app_client_for
):
    """Companion to T-019-1: when every (PG, OG) is mapped, diagnostics
    report zero unmapped — no UNMAPPED rows surface."""

    from services.system_mapping import SystemMappingService

    client = app_client_for()
    sm_csv = (
        b"PERSONGROUP,OWNERGROUP,SYSTEM_CODE\n"
        b"BACSMC,MECIVIL,CIVIL\n"
        b"SIGCOOR1,MESMNS,SIG\n"
    )
    sm_out = _commit_system_mapping_via_api(client, sm_csv)
    sm_dv = sm_out["body"]["dataset_version"]

    wo_csv = (
        b"WONUM,WORKTYPE,STATUS,DESCRIPTION,ASSETTAG,AFFECTEDDATE,PERSONGROUP,OWNERGROUP\n"
        b"WO-1,CM,COMP,a,AST-1,2026-01-05T08:00:00,BACSMC,MECIVIL\n"
        b"WO-2,CM,COMP,b,AST-1,2026-01-12T08:00:00,SIGCOOR1,MESMNS\n"
    )
    wo_dv = _ingest_wo(workspace / "parquet", wo_csv)

    svc = SystemMappingService(workspace / "parquet")
    diag = svc.get_system_mapping_diagnostics(
        dataset_version=wo_dv, mapping_version=sm_dv,
    )
    assert diag.unmapped_wonum_count == 0
    assert diag.unmapped_pair_count == 0
    assert diag.unmapped_pair_breakdown == []


# ---------------------------------------------------------------------------
# T-019-3 — duplicate (PG, OG) rejects upload, no version created
# ---------------------------------------------------------------------------


def test_T_019_3_duplicate_pair_rejects_upload(workspace, app_client_for):
    """A SystemMapping CSV with duplicate (person_group, owner_group)
    pairs must be rejected at commit. No Parquet snapshot is written.
    Existing SystemMapping versions on disk (none in this test) remain
    untouched."""

    from services.system_mapping import SystemMappingService

    client = app_client_for()
    bad_csv = (
        b"PERSONGROUP,OWNERGROUP,SYSTEM_CODE\n"
        b"BACSMC,MECIVIL,CIVIL\n"
        b"BACSMC,MECIVIL,DUPLICATED_CIVIL\n"  # same pair, different code
        b"SIGCOOR1,MESMNS,SIG\n"
    )
    out = _commit_system_mapping_via_api(client, bad_csv)
    assert out["status_code"] == 400, out
    detail = out["body"].get("detail", "")
    assert "duplicat" in detail.lower() or "composite key" in detail.lower(), (
        f"expected duplicate-pair message, got: {detail}"
    )

    # No system_mapping snapshot exists on disk.
    sm_root = workspace / "parquet" / "system_mapping"
    if sm_root.exists():
        committed = [d for d in sm_root.iterdir() if d.is_dir()]
        assert committed == [], (
            f"upload was rejected but Parquet snapshot was written: {committed}"
        )

    # Service confirms no active version.
    svc = SystemMappingService(workspace / "parquet")
    active = svc.get_active_system_mapping_version()
    assert active.active_version_id is None


def test_T_019_3_missing_required_field_rejects_upload(
    workspace, app_client_for
):
    """Reference data must be perfect — any row failing per-row
    validation (e.g. missing system_code) fails the entire upload
    (no 10% threshold)."""

    client = app_client_for()
    bad_csv = (
        b"PERSONGROUP,OWNERGROUP,SYSTEM_CODE\n"
        b"BACSMC,MECIVIL,CIVIL\n"
        b"SIGCOOR1,MESMNS,\n"   # empty system_code
    )
    out = _commit_system_mapping_via_api(client, bad_csv)
    assert out["status_code"] == 400, out
    detail = out["body"].get("detail", "")
    assert "all-or-nothing" in detail.lower() or "reference" in detail.lower()


# ---------------------------------------------------------------------------
# T-019-5 — stored WO immutability (no derived system field written)
# AC8 — existing datasets remain readable
# ---------------------------------------------------------------------------


def test_T_019_5_AC8_stored_wo_has_no_derived_system_field(
    workspace, app_client_for
):
    """T-019-5 + AC8: after a SystemMapping upload and a resolve_system
    call, the WO Parquet on disk must contain ONLY the canonical
    WorkOrder columns. No derived system / system_code / system_label
    column has been silently appended to WO storage."""

    import pyarrow.parquet as pq
    from schemas.canonical_v1 import WorkOrder
    from services.system_mapping import SystemMappingService

    # Ingest a WO snapshot first so we can verify it stays untouched.
    wo_csv = (
        b"WONUM,WORKTYPE,STATUS,DESCRIPTION,ASSETTAG,AFFECTEDDATE,PERSONGROUP,OWNERGROUP\n"
        b"WO-1,CM,COMP,a,AST-1,2026-01-05T08:00:00,BACSMC,MECIVIL\n"
        b"WO-2,CM,COMP,b,AST-1,2026-01-12T08:00:00,SIGCOOR1,MESMNS\n"
    )
    wo_dv = _ingest_wo(workspace / "parquet", wo_csv)

    # Snapshot WO column set BEFORE any SystemMapping action. Reading
    # one parquet file's own schema — partition columns (year/month/
    # dataset_version) live in the directory layout, not in the file
    # schema, so they're correctly absent here.
    wo_root = workspace / "parquet" / "work_order" / f"dataset_version={wo_dv}"
    cols_before = set(pq.read_schema(
        next(wo_root.rglob("*.parquet"))
    ).names)

    expected_cols = set(WorkOrder.model_fields)
    assert cols_before == expected_cols, (
        f"WO Parquet had unexpected columns at ingest: "
        f"extra={cols_before - expected_cols}, "
        f"missing={expected_cols - cols_before}"
    )

    # Upload SystemMapping and run resolve + diagnostics — neither must
    # mutate WO storage.
    client = app_client_for()
    sm_csv = (
        b"PERSONGROUP,OWNERGROUP,SYSTEM_CODE\n"
        b"BACSMC,MECIVIL,CIVIL\n"
        b"SIGCOOR1,MESMNS,SIG\n"
    )
    out = _commit_system_mapping_via_api(client, sm_csv)
    assert out["status_code"] == 201
    sm_dv = out["body"]["dataset_version"]

    svc = SystemMappingService(workspace / "parquet")
    svc.resolve_system("BACSMC", "MECIVIL", mapping_version=sm_dv)
    svc.get_system_mapping_diagnostics(
        dataset_version=wo_dv, mapping_version=sm_dv,
    )

    # WO column set AFTER. Must equal BEFORE.
    cols_after = set(pq.read_schema(
        next(wo_root.rglob("*.parquet"))
    ).names)
    assert cols_after == cols_before, (
        f"WO Parquet was mutated. Added columns: {cols_after - cols_before}"
    )

    # No derived system column appears anywhere in WO storage.
    forbidden = {"system", "system_code", "system_label", "derived_system"}
    leaked = forbidden & cols_after
    assert not leaked, f"WO storage contains derived system field(s): {leaked}"

    # AC8: existing WO dataset is still readable end-to-end (cold
    # recompute on the same dv still works after the SystemMapping upload).
    table = pq.read_table(wo_root, columns=["wonum", "person_group", "owner_group"])
    rows = table.to_pylist()
    assert {r["wonum"] for r in rows} == {"WO-1", "WO-2"}


# ---------------------------------------------------------------------------
# AC9 / AC10 — analytics service and trace contract are NOT modified
# ---------------------------------------------------------------------------


def test_AC9_analytics_service_signature_unchanged():
    """Sanity guard: AnalyticsQueryService and its KPIFilters / Trace
    surface area are NOT touched by US-019. If a future PR adds
    system_mapping_version to the trace, it should be US-020 (the
    follow-up that owns analytics changes), not US-019."""

    from services.analytics_query_service import (
        AnalyticsQueryService, KPIFilters, Scope, Trace,
    )

    # Trace should NOT yet contain system_mapping_version. That field
    # lands in US-020.
    trace_fields = set(Trace.model_fields)
    assert "system_mapping_version" not in trace_fields, (
        "system_mapping_version added to Trace prematurely — "
        "this should land in US-020, not US-019"
    )

    # Scope should NOT have a system_mapping_version-aware system field.
    # Scope.system today is the existing Asset.system filter; OR-001's
    # query-time rewrite is US-020's job.
    scope_fields = set(Scope.model_fields)
    assert "system" in scope_fields  # pre-existing
    assert "system_mapping_version" not in scope_fields
