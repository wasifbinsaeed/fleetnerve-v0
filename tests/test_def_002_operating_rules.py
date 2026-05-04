"""DEF-002 regression tests — Operating Rules code-level enforcement.

Bucket A from PM directive 2026-05-04:

    T-A1 — OR-005 status restriction (MTTR excludes INPRG)
    T-A2 — OR-002 conflict diagnostic on WO-FRACAS field overlap
    T-A3 — OR-009 cancellation set externalised + traced
    T-A4 — OR-006 line filter applied at SQL level, not parameter-only
    T-A5 — OR-003 station_code = LEFT(LOCATION, 3) derived at query time

Each test is constructed so it FAILS before the corresponding fix and
PASSES after, mirroring the T1–T5 pattern from DEF-001.
"""

from __future__ import annotations

import io
import json
import logging
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pytest


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _ingest_wo(parquet_root: Path, csv_bytes: bytes) -> str:
    """Ingest a WO CSV via the production pipeline and return dataset_version."""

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


def _ingest_minimal_asset(parquet_root: Path) -> str:
    """Ingest a single asset row covering AST-1; return dataset_version."""

    from services.ingestion import (
        AdapterMapper, DatasetMetadata, Normalizer, ParquetWriter, RawStore,
    )
    from services.ingestion.parquet_writer import generate_dataset_version

    csv = (
        b"ASSETTAG,ASSETDESCRIPTION,SYSTEM,SUBSYSTEM,EQUIPMENTPARENT,"
        b"ASSETCLASS,ISROTATABLE\n"
        b"AST-1,Bearing,Sig,Trk,ROOT,FIELD,false\n"
    )
    store = RawStore(parquet_root.parent / "raw")
    s = store.store(
        io.BytesIO(csv), file_family="asset",
        original_filename="a.csv", uploaded_by="qa@x",
    )
    ar = Normalizer("asset").normalize(
        AdapterMapper("asset").map_csv(store.open_text(s)).rows
    )
    dv = generate_dataset_version()
    ParquetWriter(parquet_root).write(
        ar.records,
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
    """Per-test temp dir with raw/ and parquet/ subdirs."""

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(os.path.realpath(tmp))
        (root / "raw").mkdir()
        (root / "parquet").mkdir()
        yield root


# ---------------------------------------------------------------------------
# T-A1 — OR-005 status restriction in MTTR
# ---------------------------------------------------------------------------


def test_T_A1_mttr_excludes_inprg_with_both_timestamps(workspace):
    """An INPRG WO with both ACTSTART and ACTFINISH set was previously
    counted toward MTTR aggregates. Per OR-005, only status ∈ {COMP,
    CLOSE} feeds repair-time aggregates. Without the fix this test
    fails: MTTR average would be different (INPRG row pulls it down/up)
    and total_cm count would be 4 not 3."""

    from services.analytics_query_service import (
        AnalyticsQueryService, KPIFilters, MTTRMode, Period, Scope,
    )

    csv = (
        # 3 COMP WOs with 2-hour repairs + 1 INPRG WO with a 6-hour
        # "repair" window. If OR-005 isn't applied, the INPRG row
        # contaminates total_cm and the average.
        b"WONUM,WORKTYPE,STATUS,DESCRIPTION,ASSETTAG,AFFECTEDDATE,ACTSTART,ACTFINISH\n"
        b"WO-1,CM,COMP,a,AST-1,2026-01-05T08:00:00,2026-01-05T08:00:00,2026-01-05T10:00:00\n"
        b"WO-2,CM,COMP,b,AST-1,2026-01-12T08:00:00,2026-01-12T08:00:00,2026-01-12T10:00:00\n"
        b"WO-3,CM,COMP,c,AST-1,2026-02-03T08:00:00,2026-02-03T08:00:00,2026-02-03T10:00:00\n"
        b"WO-4,CM,INPRG,d,AST-1,2026-02-10T08:00:00,2026-02-10T08:00:00,2026-02-10T14:00:00\n"
    )
    dv_wo = _ingest_wo(workspace / "parquet", csv)
    dv_a = _ingest_minimal_asset(workspace / "parquet")

    svc = AnalyticsQueryService(workspace / "parquet")
    period = Period(
        start=datetime(2026, 1, 1, tzinfo=timezone.utc),
        end=datetime(2026, 4, 1, tzinfo=timezone.utc),
    )
    f = KPIFilters(
        period=period, scope=Scope(),
        asset_dataset_version=dv_a, mttr_mode=MTTRMode.REPAIR,
    )

    mttr, _ = svc.get_mttr(f, dv_wo)
    # Only the 3 COMP rows count.
    assert mttr.total_cm_in_period == 3, (
        f"OR-005: total_cm should exclude INPRG, got {mttr.total_cm_in_period}"
    )
    assert mttr.valid_records == 3
    assert abs(mttr.value - 2.0) < 0.001, (
        f"OR-005: MTTR average should be 2.0h (3×2h ÷ 3); got {mttr.value}"
    )
    svc.close()


# ---------------------------------------------------------------------------
# T-A2 — OR-002 conflict diagnostic
# ---------------------------------------------------------------------------


def test_T_A2_fracas_conflict_diagnostic_logs_both_values(workspace, caplog):
    """Upload WO with STATUS=COMP, then FRACAS for same WONUM with
    STATUS=INPRG. OR-002 says WO is master (verified by the value used
    in calculations); the fix must ALSO log a conflict diagnostic that
    includes both values."""

    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from services.recompute import InMemorySnapshotRegistry
    from api.routes.ingest import (
        IngestionConfig, configure_ingestion, router,
    )

    # 1) Ingest WO via the API so its raw_store + parquet are wired
    # exactly as production. WO has WO-1 with STATUS=COMP.
    configure_ingestion(IngestionConfig(
        raw_store_root=workspace / "raw",
        parquet_root=workspace / "parquet",
        snapshot_registry=InMemorySnapshotRegistry(),
    ))
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app, raise_server_exceptions=False)

    wo_csv = (
        b"WONUM,WORKTYPE,STATUS,DESCRIPTION,ASSETTAG,AFFECTEDDATE,ACTSTART,ACTFINISH\n"
        b"WO-1,CM,COMP,a,AST-1,2026-01-05T08:00:00,2026-01-05T08:00:00,2026-01-05T10:00:00\n"
    )
    r = client.post(
        "/api/ingest/preview",
        files={"file": ("wo.csv", wo_csv, "text/csv")},
        data={"uploaded_by": "qa@x"},
    )
    raw_id_wo = r.json()["raw_id"]
    r = client.post("/api/ingest/commit", json={
        "raw_id": raw_id_wo, "mapping": {},
        "dataset_type": "work_order", "uploaded_by": "qa@x",
    })
    wo_dv = r.json()["dataset_version"]

    # 2) FRACAS file for same WONUM; STATUS column intentionally
    # disagrees with WO. (FRACAS schema auto-ignores STATUS — the
    # conflict is purely on the source side.)
    fracas_csv = (
        b"WONUM,STATUS,ITEMNUM,ITEMDESC,ITEMQTY,failureproblem,failurecause,failureremedy\n"
        b"WO-1,INPRG,IT-1,Bearing,1,Wear,Fatigue,Replace\n"
    )
    r = client.post(
        "/api/ingest/preview",
        files={"file": ("frcas.csv", fracas_csv, "text/csv")},
        data={"uploaded_by": "qa@x"},
    )
    raw_id_fracas = r.json()["raw_id"]

    # 3) FRACAS commit, passing wo_dataset_version so OR-002 audit fires.
    with caplog.at_level(logging.WARNING, logger="api.routes.ingest"):
        r = client.post("/api/ingest/commit", json={
            "raw_id": raw_id_fracas, "mapping": {},
            "dataset_type": "fracas", "uploaded_by": "qa@x",
            "wo_dataset_version": wo_dv,
        })
    assert r.status_code == 201, r.text[:300]

    # Find the conflict diagnostic in captured logs.
    conflict_records = [
        rec for rec in caplog.records
        if "wo_fracas_field_conflict" in rec.getMessage()
    ]
    assert len(conflict_records) >= 1, (
        f"OR-002: no conflict diagnostic emitted; records={[r.getMessage()[:100] for r in caplog.records]}"
    )

    payload = json.loads(conflict_records[0].getMessage())
    # Both values present in the diagnostic.
    assert payload["wonum"] == "WO-1"
    assert payload["field"] == "status"
    assert payload["wo_value"] == "COMP", (
        f"OR-002: WO value missing/wrong in diagnostic: {payload}"
    )
    assert payload["fracas_value"] == "INPRG", (
        f"OR-002: FRACAS value missing/wrong in diagnostic: {payload}"
    )
    assert payload["resolution"] == "wo_value_used"
    assert payload["rule"] == "OR-002"


# ---------------------------------------------------------------------------
# T-A3 — OR-009 externalised cancellation set
# ---------------------------------------------------------------------------


def test_T_A3_cancellation_set_is_configurable_no_code_change(workspace):
    """Demonstrate configurability of the cancellation set per OR-009.

    The PM directive's example used "CANCELED" (American spelling).
    That spelling cannot be ingested under canonical_v1's strict
    WorkOrderStatus enum (which lists only CAN), so this test instead
    demonstrates the *configurability mechanism* using values the v1
    schema accepts: CAN is in the default cancellation set, but a
    smaller custom set (CANCEL, CANCELLED only) leaves CAN out, which
    immediately changes failure counts without any code change.

    Once OR-007 / DEF-003 lands and the status field becomes data-
    driven, the same configurability will work for any spelling Maximo
    emits — including "CANCELED".
    """

    from services.analytics_query_service import (
        AnalyticsQueryService, KPIFilters, Period, Scope,
    )

    csv = (
        b"WONUM,WORKTYPE,STATUS,DESCRIPTION,ASSETTAG,AFFECTEDDATE\n"
        b"WO-1,CM,COMP,a,AST-1,2026-01-05T08:00:00\n"
        b"WO-2,CM,COMP,b,AST-1,2026-01-12T08:00:00\n"
        b"WO-3,CM,CAN,c,AST-1,2026-02-03T08:00:00\n"
        b"WO-4,CM,COMP,d,AST-1,2026-02-20T08:00:00\n"
    )
    dv_wo = _ingest_wo(workspace / "parquet", csv)
    dv_a = _ingest_minimal_asset(workspace / "parquet")
    period = Period(
        start=datetime(2026, 1, 1, tzinfo=timezone.utc),
        end=datetime(2026, 4, 1, tzinfo=timezone.utc),
    )
    f = KPIFilters(period=period, scope=Scope(), asset_dataset_version=dv_a)

    # Default cancellation set: CAN ∈ set → CAN row excluded → 3 failures.
    svc_default = AnalyticsQueryService(workspace / "parquet")
    mtbf_def, trace_def = svc_default.get_mtbf(f, dv_wo)
    assert mtbf_def.failure_count == 3, (
        f"default set excludes CAN (3 remaining); got {mtbf_def.failure_count}"
    )
    default_version = trace_def.cancellation_set_version
    svc_default.close()

    # Custom cancellation set: CAN NOT in set → CAN now counts → 4 failures.
    # No code change — only the constructor argument differed.
    svc_custom = AnalyticsQueryService(
        workspace / "parquet",
        cancellation_set=("CANCEL", "CANCELLED"),
    )
    mtbf_cust, trace_cust = svc_custom.get_mtbf(f, dv_wo)
    assert mtbf_cust.failure_count == 4, (
        f"custom set lacks CAN — CAN should now count (4 total); "
        f"got {mtbf_cust.failure_count}"
    )
    custom_version = trace_cust.cancellation_set_version
    svc_custom.close()

    # Trace records the version, and it changed when the set changed.
    assert default_version != custom_version, (
        "cancellation_set_version must differ when set differs"
    )
    assert default_version.startswith("cs-")
    assert custom_version.startswith("cs-")


def test_T_A3_cancellation_set_version_in_every_trace(workspace):
    """Every trace emitted by every metric carries
    cancellation_set_version, even when the set is the default."""

    from services.analytics_query_service import (
        AnalyticsQueryService, KPIFilters, Period, Scope,
    )

    csv = (
        b"WONUM,WORKTYPE,STATUS,DESCRIPTION,ASSETTAG,AFFECTEDDATE,ACTSTART,ACTFINISH\n"
        b"WO-1,CM,COMP,a,AST-1,2026-01-05T08:00:00,2026-01-05T08:00:00,2026-01-05T10:00:00\n"
    )
    dv_wo = _ingest_wo(workspace / "parquet", csv)
    dv_a = _ingest_minimal_asset(workspace / "parquet")
    svc = AnalyticsQueryService(workspace / "parquet")
    f = KPIFilters(
        period=Period(
            start=datetime(2026, 1, 1, tzinfo=timezone.utc),
            end=datetime(2026, 4, 1, tzinfo=timezone.utc),
        ),
        scope=Scope(),
        asset_dataset_version=dv_a,
    )

    summary, traces = svc.get_kpi_summary(f, dv_wo)
    pareto, t_p = svc.get_pareto_by_system(f, dv_wo)
    trend, t_t = svc.get_trend_by_month(f, dv_wo)
    all_traces = traces + [t_p, t_t]
    for tr in all_traces:
        assert tr.cancellation_set_version, (
            f"{tr.metric}: missing cancellation_set_version"
        )
        assert tr.cancellation_set_version.startswith("cs-")
    svc.close()


# ---------------------------------------------------------------------------
# T-A4 — OR-006 line filter applied at SQL
# ---------------------------------------------------------------------------


def test_T_A4_line_filter_applied_not_just_acknowledged(workspace):
    """Scope.line='L1' must change result counts. If the filter were
    only acknowledged at the parameter level (legacy behaviour), the
    L1 and unfiltered queries would return identical numbers."""

    from services.analytics_query_service import (
        AnalyticsQueryService, KPIFilters, Period, Scope,
    )

    csv = (
        b"WONUM,WORKTYPE,STATUS,DESCRIPTION,ASSETTAG,AFFECTEDDATE,CCLINE\n"
        b"WO-1,CM,COMP,a,AST-1,2026-01-05T08:00:00,L1\n"
        b"WO-2,CM,COMP,b,AST-1,2026-01-12T08:00:00,L1\n"
        b"WO-3,CM,COMP,c,AST-1,2026-02-03T08:00:00,L2\n"
        b"WO-4,CM,COMP,d,AST-1,2026-02-20T08:00:00,L2\n"
        b"WO-5,CM,COMP,e,AST-1,2026-03-08T08:00:00,L2\n"
    )
    dv_wo = _ingest_wo(workspace / "parquet", csv)
    dv_a = _ingest_minimal_asset(workspace / "parquet")
    svc = AnalyticsQueryService(workspace / "parquet")
    period = Period(
        start=datetime(2026, 1, 1, tzinfo=timezone.utc),
        end=datetime(2026, 4, 1, tzinfo=timezone.utc),
    )

    f_all = KPIFilters(period=period, scope=Scope(), asset_dataset_version=dv_a)
    f_l1 = KPIFilters(
        period=period, scope=Scope(line="L1"), asset_dataset_version=dv_a,
    )
    f_l2 = KPIFilters(
        period=period, scope=Scope(line="L2"), asset_dataset_version=dv_a,
    )

    all_failures = svc.get_mtbf(f_all, dv_wo)[0].failure_count
    l1_failures = svc.get_mtbf(f_l1, dv_wo)[0].failure_count
    l2_failures = svc.get_mtbf(f_l2, dv_wo)[0].failure_count

    assert all_failures == 5, f"unfiltered: 5 expected, got {all_failures}"
    assert l1_failures == 2, (
        f"OR-006: line=L1 must filter to 2; got {l1_failures} "
        f"(if equal to {all_failures}, filter was not applied at SQL level)"
    )
    assert l2_failures == 3, f"OR-006: line=L2 must filter to 3; got {l2_failures}"
    assert l1_failures + l2_failures == all_failures, (
        "L1 + L2 should partition the total"
    )
    svc.close()


# ---------------------------------------------------------------------------
# T-A5 — OR-003 station_code derived column
# ---------------------------------------------------------------------------


def test_T_A5_station_code_filter_uses_left_3_of_location(workspace):
    """Scope.station_code='2A3' returns only WOs whose LOCATION starts
    with '2A3'. The raw LOCATION value must NOT be mutated in storage —
    a different scope ('2B7') must still find its rows by their full
    LOCATION."""

    from services.analytics_query_service import (
        AnalyticsQueryService, KPIFilters, Period, Scope,
    )
    import pyarrow.parquet as pq

    csv = (
        b"WONUM,WORKTYPE,STATUS,DESCRIPTION,ASSETTAG,AFFECTEDDATE,LOCATION\n"
        b"WO-1,CM,COMP,a,AST-1,2026-01-05T08:00:00,2A3-PLATFORM\n"
        b"WO-2,CM,COMP,b,AST-1,2026-01-12T08:00:00,2A3-DEPOT\n"
        b"WO-3,CM,COMP,c,AST-1,2026-02-03T08:00:00,2B7-PLATFORM\n"
        b"WO-4,CM,COMP,d,AST-1,2026-02-20T08:00:00,2B7-CONCOURSE\n"
        b"WO-5,CM,COMP,e,AST-1,2026-03-08T08:00:00,2A3-CONCOURSE\n"
    )
    dv_wo = _ingest_wo(workspace / "parquet", csv)
    dv_a = _ingest_minimal_asset(workspace / "parquet")
    svc = AnalyticsQueryService(workspace / "parquet")
    period = Period(
        start=datetime(2026, 1, 1, tzinfo=timezone.utc),
        end=datetime(2026, 4, 1, tzinfo=timezone.utc),
    )

    f_2a3 = KPIFilters(
        period=period, scope=Scope(station_code="2A3"),
        asset_dataset_version=dv_a,
    )
    f_2b7 = KPIFilters(
        period=period, scope=Scope(station_code="2B7"),
        asset_dataset_version=dv_a,
    )

    n_2a3 = svc.get_mtbf(f_2a3, dv_wo)[0].failure_count
    n_2b7 = svc.get_mtbf(f_2b7, dv_wo)[0].failure_count
    assert n_2a3 == 3, f"OR-003: station_code=2A3 must match WO-1, WO-2, WO-5; got {n_2a3}"
    assert n_2b7 == 2, f"OR-003: station_code=2B7 must match WO-3, WO-4; got {n_2b7}"

    # Verify raw LOCATION was NOT mutated in Parquet storage.
    wo_root = workspace / "parquet" / "work_order" / f"dataset_version={dv_wo}"
    table = pq.read_table(wo_root, columns=["wonum", "location"])
    location_by_wonum = {
        row["wonum"]: row["location"]
        for row in table.to_pylist()
    }
    assert location_by_wonum["WO-1"] == "2A3-PLATFORM", (
        f"OR-003: LOCATION must be preserved verbatim; "
        f"got {location_by_wonum['WO-1']!r}"
    )
    assert location_by_wonum["WO-3"] == "2B7-PLATFORM"
    assert location_by_wonum["WO-5"] == "2A3-CONCOURSE"

    # Invalid station_code (not 3 chars) is rejected at filter validation.
    with pytest.raises(Exception):
        Scope(station_code="2A")  # 2 chars

    svc.close()
