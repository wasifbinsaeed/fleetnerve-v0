"""EP-02-FOUND-002 — LOCATION-prefix Line fallback + DQ flags.

Covers AC2/AC4/AC5/AC6/AC8 (unit branches) and AC9 (integration via
the real ingest pipeline + sidecar persistence).

Authoritative inputs:
    - ARCH-DEC-002 §3.1-3.2 (Line dimension + LOCATION fallback rule)
    - OR-006 (CCLINE Line filter)
    - PM clarifications Q-FOUND-002a (first-character rule, not
      delimiter) and Q-FOUND-002b (DQ flags aggregated, not per-row).
"""

from __future__ import annotations

import io
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from schemas.canonical_v1 import WorkOrder, WorkOrderStatus, WorkType
from services.ingestion.derive_line import (
    LineDQFlag,
    LineDQFlagType,
    LineDQSeverity,
    apply_derive_line,
    derive_line,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _wo(
    *,
    wonum: str = "WO-1",
    cc_line=None,
    location=None,
) -> WorkOrder:
    return WorkOrder(
        wonum=wonum,
        worktype=WorkType.CM,
        status=WorkOrderStatus.COMP,
        description="t",
        asset_tag="AST-1",
        report_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
        cc_line=cc_line,
        location=location,
    )


# ---------------------------------------------------------------------------
# AC2 — pure derive_line() resolution branches
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "cc_line, location, expected",
    [
        # CCLINE wins when recognised.
        ("L1", "1F4TS", "L1"),
        ("L2", "2A3SS", "L2"),
        ("L1", None, "L1"),
        # CCLINE missing — first-character rule on LOCATION.
        (None, "1F4TS", "L1"),
        (None, "1Z1ES", "L1"),
        (None, "2A3SS", "L2"),
        (None, "2E2SS", "L2"),
        # CCLINE present but unrecognised — falls through to LOCATION.
        ("L9", "1F4TS", "L1"),
        ("", "2A3SS", "L2"),
        # Neither resolves.
        (None, None, None),
        (None, "", None),
        (None, "XYZ", None),
        ("L9", None, None),
    ],
)
def test_AC2_derive_line_branches(cc_line, location, expected):
    """All AC2 / Q-FOUND-002a branches resolve as documented."""

    assert derive_line(cc_line, location) == expected


# ---------------------------------------------------------------------------
# AC4 — CCLINE present but disagrees with LOCATION inference
# ---------------------------------------------------------------------------


def test_AC4_ccline_location_mismatch_emits_warning_with_both_values():
    record = _wo(wonum="WO-CONFLICT", cc_line="L1", location="2A3SS")

    [updated], flags = apply_derive_line([record])

    # CCLINE wins per AC2 priority.
    assert updated.line == "L1"
    # One mismatch flag, severity warning, carrying both values.
    assert len(flags) == 1
    flag = flags[0]
    assert flag.flag_type is LineDQFlagType.CCLINE_LOCATION_MISMATCH
    assert flag.severity is LineDQSeverity.WARNING
    assert flag.wonum == "WO-CONFLICT"
    assert flag.cc_line == "L1"
    assert flag.location == "2A3SS"
    assert flag.derived_line == "L1"


def test_AC4_ccline_matches_location_emits_no_flag():
    record = _wo(wonum="WO-MATCH", cc_line="L1", location="1F4TS")

    [updated], flags = apply_derive_line([record])

    assert updated.line == "L1"
    assert flags == []  # no DQ event when both agree


# ---------------------------------------------------------------------------
# AC5 — CCLINE missing, LOCATION-prefix succeeds
# ---------------------------------------------------------------------------


def test_AC5_ccline_missing_inferred_from_location_emits_info():
    record = _wo(wonum="WO-INFER", cc_line=None, location="1F4TS")

    [updated], flags = apply_derive_line([record])

    assert updated.line == "L1"
    assert len(flags) == 1
    flag = flags[0]
    assert flag.flag_type is LineDQFlagType.CCLINE_MISSING_INFERRED_FROM_LOCATION
    assert flag.severity is LineDQSeverity.INFO
    assert flag.wonum == "WO-INFER"
    assert flag.derived_line == "L1"


# ---------------------------------------------------------------------------
# AC6 — both unresolvable
# ---------------------------------------------------------------------------


def test_AC6_line_unresolvable_emits_warning():
    record = _wo(wonum="WO-LOST", cc_line=None, location="XYZ")

    [updated], flags = apply_derive_line([record])

    assert updated.line is None
    assert len(flags) == 1
    flag = flags[0]
    assert flag.flag_type is LineDQFlagType.LINE_UNRESOLVABLE
    assert flag.severity is LineDQSeverity.WARNING
    assert flag.wonum == "WO-LOST"
    assert flag.derived_line is None


def test_AC6_blank_location_and_missing_ccline_unresolvable():
    record = _wo(wonum="WO-BLANK", cc_line=None, location=None)
    [updated], flags = apply_derive_line([record])
    assert updated.line is None
    assert flags[0].flag_type is LineDQFlagType.LINE_UNRESOLVABLE


# ---------------------------------------------------------------------------
# AC8 — multi-row pass: order preserved, flags accumulate per row
# ---------------------------------------------------------------------------


def test_AC8_batch_pass_preserves_order_and_aggregates_flags():
    records = [
        _wo(wonum="A", cc_line="L1", location="1F4TS"),  # match: no flag
        _wo(wonum="B", cc_line="L2", location="1F4TS"),  # mismatch
        _wo(wonum="C", cc_line=None, location="2A3SS"),  # inferred
        _wo(wonum="D", cc_line=None, location="ZZZ"),    # unresolvable
    ]

    updated, flags = apply_derive_line(records)

    assert [r.wonum for r in updated] == ["A", "B", "C", "D"]
    assert [r.line for r in updated] == ["L1", "L2", "L2", None]

    # Three flags (A produced none).
    assert len(flags) == 3
    by_wonum = {f.wonum: f for f in flags}
    assert by_wonum["B"].flag_type is LineDQFlagType.CCLINE_LOCATION_MISMATCH
    assert by_wonum["C"].flag_type is LineDQFlagType.CCLINE_MISSING_INFERRED_FROM_LOCATION
    assert by_wonum["D"].flag_type is LineDQFlagType.LINE_UNRESOLVABLE


# ---------------------------------------------------------------------------
# AC3 — Pydantic schema: WorkOrder.line is Literal["L1","L2"] | None
# ---------------------------------------------------------------------------


def test_AC3_workorder_line_field_accepts_L1_L2_None():
    # Construct with explicit values
    a = _wo()
    a.line = "L1"
    a.line = "L2"
    a.line = None


def test_AC3_workorder_line_field_rejects_other_values():
    """Strict-mode validate_assignment must reject non-{L1,L2,None}."""
    from pydantic import ValidationError

    record = _wo()
    with pytest.raises(ValidationError):
        record.line = "L9"


# ---------------------------------------------------------------------------
# AC9 — integration: real CSV through ingest pipeline, sidecar persisted
# ---------------------------------------------------------------------------


_AC9_CSV = (
    b"WONUM,WORKTYPE,STATUS,DESCRIPTION,ASSETTAG,AFFECTEDDATE,"
    b"CCLINE,LOCATION\n"
    b"WO-A,CM,COMP,match,AST-1,2026-01-01T00:00:00,L1,1F4TS\n"
    b"WO-B,CM,COMP,mismatch,AST-1,2026-01-01T00:00:00,L1,2A3SS\n"
    b"WO-C,CM,COMP,inferred,AST-1,2026-01-01T00:00:00,,1F4TS\n"
    b"WO-D,CM,COMP,unresolvable,AST-1,2026-01-01T00:00:00,,XYZ\n"
)


def test_AC9_end_to_end_ingest_writes_line_and_dq_sidecar(tmp_path):
    """Drive a 4-branch CSV through the real /api/ingest/commit path
    and confirm: (a) Parquet rows carry the resolved line; (b) the
    line_dq_flags.json sidecar exists and counts match expectations."""

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.routes.ingest import (
        IngestionConfig, configure_ingestion, router,
    )
    from services.recompute import InMemorySnapshotRegistry

    raw_root = tmp_path / "raw"
    parquet_root = tmp_path / "parquet"
    configure_ingestion(IngestionConfig(
        raw_store_root=raw_root,
        parquet_root=parquet_root,
        snapshot_registry=InMemorySnapshotRegistry(),
    ))
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app, raise_server_exceptions=False)

    preview = client.post(
        "/api/ingest/preview",
        files={"file": ("wo.csv", _AC9_CSV, "text/csv")},
        data={"uploaded_by": "qa@found002"},
    )
    assert preview.status_code == 200, preview.text
    raw_id = preview.json()["raw_id"]

    commit = client.post(
        "/api/ingest/commit",
        json={
            "raw_id": raw_id,
            "mapping": preview.json()["detected_mapping"],
            "dataset_type": "work_order",
            "uploaded_by": "qa@found002",
        },
    )
    assert commit.status_code in (200, 201), commit.text
    dataset_version = commit.json()["dataset_version"]

    # Sidecar must exist with the expected aggregate counts.
    sidecar = (
        parquet_root / "ingestion_logs" / dataset_version / "line_dq_flags.json"
    )
    assert sidecar.exists(), f"missing sidecar at {sidecar}"
    payload = json.loads(sidecar.read_text())
    assert payload["totals"]["total_flags"] == 3, payload["totals"]
    assert (
        payload["totals"]["by_type"][
            LineDQFlagType.CCLINE_LOCATION_MISMATCH.value
        ]
        == 1
    )
    assert (
        payload["totals"]["by_type"][
            LineDQFlagType.CCLINE_MISSING_INFERRED_FROM_LOCATION.value
        ]
        == 1
    )
    assert (
        payload["totals"]["by_type"][LineDQFlagType.LINE_UNRESOLVABLE.value]
        == 1
    )
    assert payload["totals"]["by_severity"]["warning"] == 2
    assert payload["totals"]["by_severity"]["info"] == 1

    # Confirm Parquet row.line was actually persisted with the resolved
    # values. Reading the Parquet directly avoids coupling to the
    # analytics service (which is the FOUND-003 surface).
    import pyarrow.parquet as pq

    wo_root = (
        parquet_root / "work_order" / f"dataset_version={dataset_version}"
    )
    parquet_files = list(wo_root.rglob("*.parquet"))
    assert parquet_files, f"no parquet files under {wo_root}"
    table = pq.read_table(wo_root, columns=["wonum", "line"])
    rows = {r["wonum"]: r["line"] for r in table.to_pylist()}
    assert rows == {
        "WO-A": "L1",
        "WO-B": "L1",   # CCLINE wins despite LOCATION conflict
        "WO-C": "L1",   # inferred from LOCATION
        "WO-D": None,   # unresolvable
    }


def test_AC9_zero_flags_still_writes_sidecar(tmp_path):
    """Per the helper's docstring, the sidecar is written even when
    there are no flags. The file's existence is an audit signal that
    derive_line ran."""

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.routes.ingest import (
        IngestionConfig, configure_ingestion, router,
    )
    from services.recompute import InMemorySnapshotRegistry

    raw_root = tmp_path / "raw"
    parquet_root = tmp_path / "parquet"
    configure_ingestion(IngestionConfig(
        raw_store_root=raw_root,
        parquet_root=parquet_root,
        snapshot_registry=InMemorySnapshotRegistry(),
    ))
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app, raise_server_exceptions=False)

    csv = (
        b"WONUM,WORKTYPE,STATUS,DESCRIPTION,ASSETTAG,AFFECTEDDATE,"
        b"CCLINE,LOCATION\n"
        b"WO-Z,CM,COMP,clean,AST-1,2026-01-01T00:00:00,L1,1F4TS\n"
    )

    preview = client.post(
        "/api/ingest/preview",
        files={"file": ("wo.csv", csv, "text/csv")},
        data={"uploaded_by": "qa@x"},
    )
    raw_id = preview.json()["raw_id"]
    commit = client.post(
        "/api/ingest/commit",
        json={
            "raw_id": raw_id,
            "mapping": preview.json()["detected_mapping"],
            "dataset_type": "work_order",
            "uploaded_by": "qa@x",
        },
    )
    assert commit.status_code in (200, 201), commit.text
    dataset_version = commit.json()["dataset_version"]
    sidecar = (
        Path(parquet_root) / "ingestion_logs" / dataset_version
        / "line_dq_flags.json"
    )
    assert sidecar.exists()
    payload = json.loads(sidecar.read_text())
    assert payload["totals"]["total_flags"] == 0
    assert payload["flags"] == []
