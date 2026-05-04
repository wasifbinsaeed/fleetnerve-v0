"""DEF-001 regression tests.

Original defect: real CCRSTFRCAS export (27,277 rows) hit "File preview
failed." Root cause was a duplicate-canonical collision in the WO
mapper's alias table when the file contained both REPORTDATE and
AFFECTEDDATE columns; the resulting ValueError leaked as a 500.

These tests guard the fix on five fronts:

    T1 — RFC 4180 quoted commas
    T2 — Maximo localised dates do not crash preview
    T3 — Real-shape FRACAS preview returns 200 + family=fracas
    T4 — Specific error messages, not "File preview failed"
    T5 — Family-detection resilience to per-family ValueError
"""

from __future__ import annotations

import csv
import io
from datetime import datetime

import pytest


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


# CCRSTFRCAS canonical header, per functional-specs §1.4. Lowercase tail
# (failureproblem/cause/remedy) is intentional per spec — do not normalise.
FRACAS_HEADER = (
    "WONUM,DESCRIPTION,WORKTYPE,LOCATION,ASSETNUM,CCAVAILABILITY,STATUS,"
    "CCRELIABILITY,CCWORKUNDERWARRANTY,CCWARRANTYCOMMENTS,CCTRDELAY,"
    "CCDEPARTMENT,ACTSTART,ACTFINISH,ORIGRECORDID,REPORTDATE,AFFECTEDDATE,"
    "OWNERGROUP,PERSONGROUP,ITEMNUM,ITEMDESC,ITEMQTY,TOTAL_REGULARHRS,"
    "failureproblem,failurecause,failureremedy"
)


def _fracas_row(wonum: str, *, dt: str = "Jan 1, 2026 2:00 AM") -> str:
    """Build one CCRSTFRCAS-shaped data row with quoted Maximo dates."""

    return (
        f'{wonum},Bearing,CM,STN-A,AST-1,N,COMP,Train Withdrawn,N,,1.5,Mech,'
        f'"{dt}","{dt}",ORG-1,"{dt}","{dt}",MECH,JDOE,'
        f'IT-1,Bearing 6203,1,2.5,Wear,Fatigue,Replace'
    )


def _fracas_csv(n_rows: int = 100) -> bytes:
    body = "\n".join([FRACAS_HEADER] + [_fracas_row(f"WO-{i}") for i in range(n_rows)])
    return (body + "\n").encode("utf-8")


# ---------------------------------------------------------------------------
# T1 — RFC 4180 parsing
# ---------------------------------------------------------------------------


def test_T1_rfc4180_quoted_commas_parse_to_correct_field_count():
    """Quoted fields containing literal commas count as ONE field."""

    body = (
        "a,b,c,d\n"
        '"x,y","Jan 1, 2026 2:00 AM",ok,"trailing"\n'
    )
    rows = list(csv.reader(io.StringIO(body)))
    assert len(rows[0]) == 4, "header should have 4 fields"
    assert len(rows[1]) == 4, (
        "data row should have 4 fields despite commas inside quotes; "
        f"got {rows[1]!r}"
    )
    # And the quoted commas survive intact in the parsed values.
    assert rows[1][0] == "x,y"
    assert rows[1][1] == "Jan 1, 2026 2:00 AM"


def test_T1_rfc4180_full_fracas_row_parses_to_26_fields():
    rows = list(csv.reader(io.StringIO(_fracas_csv(1).decode())))
    assert len(rows[0]) == 26
    assert len(rows[1]) == 26


# ---------------------------------------------------------------------------
# T2 — Maximo localised dates do not crash preview
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("raw,expected", [
    ("Jan 1, 2026 2:00 AM",  datetime(2026, 1, 1, 2, 0)),
    ("Mar 28, 2026 9:00 AM", datetime(2026, 3, 28, 9, 0)),
    ("Apr 18, 2026 7:00 PM", datetime(2026, 4, 18, 19, 0)),
    ("Dec 31, 2026 12:00 AM", datetime(2026, 12, 31, 0, 0)),
    ("Jul 4, 2026 12:30 PM", datetime(2026, 7, 4, 12, 30)),
])
def test_T2_normalizer_accepts_maximo_localised_datetimes(raw, expected):
    from services.ingestion.normalizer import _coerce_datetime
    assert _coerce_datetime(raw) == expected


def test_T2_normalizer_still_accepts_iso8601():
    from services.ingestion.normalizer import _coerce_datetime
    assert _coerce_datetime("2026-01-15T08:30:00") == datetime(2026, 1, 15, 8, 30)
    # Trailing Z preserved
    parsed = _coerce_datetime("2026-01-15T08:30:00Z")
    assert parsed.year == 2026 and parsed.tzinfo is not None


def test_T2_preview_does_not_crash_on_maximo_dates(app_client):
    r = app_client.post(
        "/api/ingest/preview",
        files={"file": ("CCRSTFRCAS.csv", _fracas_csv(50), "text/csv")},
        data={"uploaded_by": "tester@x"},
    )
    assert r.status_code == 200, (
        f"expected 200, got {r.status_code}: {r.text[:300]}"
    )
    body = r.json()
    # Sample rows came back as strings (preview does NOT parse dates).
    assert len(body["sample_rows"]) > 0
    sample = body["sample_rows"][0]
    # report_date arrives as a raw Maximo string at preview, untouched.
    if "report_date" in sample:
        assert sample["report_date"].startswith(("Jan", "Feb", "Mar", "Apr",
                                                  "May", "Jun", "Jul", "Aug",
                                                  "Sep", "Oct", "Nov", "Dec"))


# ---------------------------------------------------------------------------
# T3 — Real-shape FRACAS preview
# ---------------------------------------------------------------------------


def test_T3_real_shape_fracas_preview_returns_fracas_family(app_client):
    r = app_client.post(
        "/api/ingest/preview",
        files={"file": ("CCRSTFRCAS.csv", _fracas_csv(100), "text/csv")},
        data={"uploaded_by": "tester@x"},
    )
    assert r.status_code == 200, r.text[:300]
    body = r.json()
    assert len(body["detected_columns"]) == 26
    assert body["detected_type"] == "fracas"
    # FRACAS-only columns must be in the auto-mapping
    assert body["detected_mapping"].get("ITEMNUM") == "item_num"
    assert body["detected_mapping"].get("failureproblem") == "failure_problem"
    assert body["detected_mapping"].get("failurecause") == "failure_cause"
    assert body["detected_mapping"].get("failureremedy") == "failure_remedy"
    # REPORTDATE/AFFECTEDDATE: per spec §1.4, FRACAS auto-ignores both —
    # they appear in unmapped (or absent from mapping), not in mapping.
    assert body["detected_mapping"].get("REPORTDATE") is None
    assert body["detected_mapping"].get("AFFECTEDDATE") is None


def test_T3_lowercase_headers_preserved_through_mapping(app_client):
    """Per §1.4: failureproblem/failurecause/failureremedy are lowercase
    intentionally. Headers must round-trip without case mutation."""

    r = app_client.post(
        "/api/ingest/preview",
        files={"file": ("CCRSTFRCAS.csv", _fracas_csv(5), "text/csv")},
        data={"uploaded_by": "tester@x"},
    )
    assert r.status_code == 200
    detected_columns = r.json()["detected_columns"]
    for lc in ("failureproblem", "failurecause", "failureremedy"):
        assert lc in detected_columns, (
            f"lowercase header {lc!r} not preserved; got {detected_columns}"
        )


# ---------------------------------------------------------------------------
# T4 — Specific error messages
# ---------------------------------------------------------------------------


_FORBIDDEN_BANNER = "File preview failed"


def _detail(resp) -> str:
    body = resp.json()
    detail = body.get("detail")
    if isinstance(detail, list):
        return " | ".join(str(e) for e in detail)
    return str(detail)


def test_T4_no_header_row(app_client):
    """Empty file → header-not-detected message, NOT generic banner."""

    r = app_client.post(
        "/api/ingest/preview",
        files={"file": ("empty.csv", b"", "text/csv")},
        data={"uploaded_by": "tester@x"},
    )
    assert r.status_code == 422
    detail = _detail(r).lower()
    assert _FORBIDDEN_BANNER.lower() not in detail
    assert "header" in detail


def test_T4_truncated_quoted_field_yields_specific_csv_parse_error(app_client):
    """Unterminated quote → 'Unable to parse CSV', NOT generic banner."""

    body = b'a,b,c\n"unterminated,2,3\n'
    r = app_client.post(
        "/api/ingest/preview",
        files={"file": ("bad.csv", body, "text/csv")},
        data={"uploaded_by": "tester@x"},
    )
    assert r.status_code == 422, r.text[:300]
    detail = _detail(r)
    assert _FORBIDDEN_BANNER not in detail
    assert "parse" in detail.lower() or "field" in detail.lower()


def test_T4_field_count_mismatch_message(app_client):
    """3 header columns + 5-field row → mismatch message, NOT generic banner."""

    body = b"a,b,c\n1,2,3,4,5\n"
    r = app_client.post(
        "/api/ingest/preview",
        files={"file": ("mismatched.csv", body, "text/csv")},
        data={"uploaded_by": "tester@x"},
    )
    assert r.status_code == 422
    detail = _detail(r).lower()
    assert _FORBIDDEN_BANNER.lower() not in detail
    assert "columns" in detail and "row" in detail


def test_T4_non_utf8_encoding_message(app_client):
    """Latin-1-encoded bytes that aren't valid UTF-8 → encoding-specific
    message, NOT generic banner."""

    # Bytes 0xa3 (£ in latin-1) is a continuation byte without valid lead in UTF-8.
    body = b"a,b,c\n1,price \xa3 5,3\n"
    r = app_client.post(
        "/api/ingest/preview",
        files={"file": ("latin1.csv", body, "text/csv")},
        data={"uploaded_by": "tester@x"},
    )
    assert r.status_code == 422
    detail = _detail(r).lower()
    assert _FORBIDDEN_BANNER.lower() not in detail
    assert "utf-8" in detail or "encoding" in detail


# ---------------------------------------------------------------------------
# T5 — Family-detection resilience to per-family ValueError
# ---------------------------------------------------------------------------


def test_T5_collision_in_one_family_does_not_crash_detection():
    """Architectural invariant per DEF-001:

    A single family's alias table colliding on a particular header set
    must NOT take down detection. The colliding family scores 0; another
    family that resolves cleanly is selected.

    Construct a header set where:
      - work_order has BOTH REPORTDATE and AFFECTEDDATE → both map to
        canonical 'report_date' → ValueError in WO's resolve_headers.
      - fracas auto-ignores both columns → no collision; ITEMNUM/ITEMDESC
        score for fracas.
    """

    from api.routes.ingest import _detect_entity
    from services.ingestion.adapter_mapper import AdapterMapper

    headers = [
        "WONUM", "DESCRIPTION", "STATUS", "WORKTYPE",  # ambiguous (in WO + auto-ignored by fracas)
        "REPORTDATE", "AFFECTEDDATE",                   # WO collision
        "ITEMNUM", "ITEMDESC", "failureproblem",        # FRACAS-only
    ]

    # Sanity: WO's mapper would actually raise ValueError on this.
    with pytest.raises(ValueError):
        AdapterMapper("work_order").resolve_headers(headers)

    # Detection still completes and returns FRACAS.
    family, mapping, unmapped = _detect_entity(headers)
    assert family == "fracas", (
        f"expected fracas (WO collides on REPORTDATE/AFFECTEDDATE), "
        f"got {family!r}"
    )
    # And the FRACAS mapping covers the FRACAS-only columns.
    assert "ITEMNUM" in mapping and mapping["ITEMNUM"] == "item_num"
    assert mapping.get("failureproblem") == "failure_problem"


def test_T5_when_all_families_collide_detection_still_returns(monkeypatch):
    """Defense in depth: even if every family's mapper raised ValueError,
    detection must return without crashing. Score=0 for all → first
    family wins by default ordering."""

    from api.routes.ingest import _detect_entity
    from services.ingestion import adapter_mapper as am

    def boom(self, headers):
        raise ValueError("synthetic collision for every family")

    monkeypatch.setattr(am.AdapterMapper, "resolve_headers", boom)

    family, mapping, unmapped = _detect_entity(["X", "Y", "Z"])
    assert family in {"work_order", "fracas", "asset"}
    assert mapping == {}
    assert unmapped == ["X", "Y", "Z"]
