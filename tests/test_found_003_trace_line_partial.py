"""EP-02-FOUND-003 — Trace fields for Line + partial-period.

Covers AC1-AC5. AC6 (forward-only schema_version) is delegated to
EP-02-FOUND-001 once that PR merges; this story does not bump the
schema since adding fields with defaults is additive per ADR-004.

Authoritative inputs:
    - ARCH-DEC-002 §3.2 (line_filter trace field)
    - ARCH-DEC-001 Decision 3 (Hybrid Option C — window_partial +
      window_coverage_pct)
    - PM clarifications Q-FOUND-003a (flat fields, no nested struct,
      Contract v0.1 frozen with R3) and Q-FOUND-003b (boolean +
      integer pair, no enum, no reason field).
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from services.analytics_query_service import (
    AnalyticsQueryService,
    ConfidenceState,
    KPIFilters,
    Period,
    Scope,
    Trace,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _trace_kwargs(**overrides) -> dict:
    """Minimal valid Trace kwargs; overrides supplied by each test."""

    base = dict(
        trace_id="t1",
        metric="mtbf",
        value=None,
        unit=None,
        confidence=ConfidenceState.UNAVAILABLE,
        period=Period(
            start=datetime(2026, 1, 1, tzinfo=timezone.utc),
            end=datetime(2026, 1, 31, tzinfo=timezone.utc),
        ),
        scope=Scope(),
        variables={},
        included_records=0,
        excluded_records=0,
        excluded_by_reason=[],
        formula_reference="formulas/mtbf.py#v1",
        schema_version="v1",
        formula_version="formula-v1",
        wo_dataset_version="20260101000000_aaaaaaaa",
        asset_dataset_version="20260101000000_bbbbbbbb",
        cancellation_set_version="cs-12345678",
        computed_at=datetime.now(timezone.utc),
    )
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# AC1 — Three new fields on the Trace model
# ---------------------------------------------------------------------------


def test_AC1_trace_has_line_filter_window_partial_coverage_pct():
    """The Trace model exposes the three FOUND-003 fields with the
    documented types: dict, bool, int."""

    fields = Trace.model_fields
    assert "line_filter" in fields
    assert "window_partial" in fields
    assert "window_coverage_pct" in fields


def test_AC1_line_filter_shape_is_dict_str_bool():
    """A constructed Trace round-trips line_filter as ``dict[str, bool]``
    — the key set carries both lines, values are booleans."""

    t = Trace(**_trace_kwargs(
        line_filter={"L1": True, "L2": False},
        window_partial=False,
        window_coverage_pct=100,
    ))
    assert t.line_filter == {"L1": True, "L2": False}
    assert isinstance(t.window_partial, bool)
    assert isinstance(t.window_coverage_pct, int)


# ---------------------------------------------------------------------------
# AC2 — Defaults: network-wide, full-coverage
# ---------------------------------------------------------------------------


def test_AC2_defaults_when_omitted():
    """Per AC2, line_filter defaults to network-wide and partial-period
    defaults to full coverage. Existing call sites that don't yet
    supply these get the right behaviour automatically."""

    t = Trace(**_trace_kwargs())
    assert t.line_filter == {"L1": True, "L2": True}
    assert t.window_partial is False
    assert t.window_coverage_pct == 100


def test_AC2_window_coverage_pct_bounds_enforced():
    """``window_coverage_pct`` is bounded 0-100 (a percentage)."""

    Trace(**_trace_kwargs(window_coverage_pct=0))   # boundary low
    Trace(**_trace_kwargs(window_coverage_pct=100)) # boundary high
    with pytest.raises(ValidationError):
        Trace(**_trace_kwargs(window_coverage_pct=-1))
    with pytest.raises(ValidationError):
        Trace(**_trace_kwargs(window_coverage_pct=101))


# ---------------------------------------------------------------------------
# AC3 — Existing call sites populate these fields via _build_trace
# ---------------------------------------------------------------------------


def test_AC3_build_trace_default_path_populates_all_three(tmp_path):
    """Calling ``_build_trace`` without partial-period overrides yields
    a Trace with the AC2 defaults applied — proving every existing
    call site (which doesn't supply window_partial/window_coverage_pct)
    still produces a valid contract-conformant Trace."""

    svc = AnalyticsQueryService(parquet_root=tmp_path)
    filters = KPIFilters(
        period=Period(
            start=datetime(2026, 1, 1, tzinfo=timezone.utc),
            end=datetime(2026, 1, 31, tzinfo=timezone.utc),
        ),
        scope=Scope(),
        formula_version="formula-v1",
        asset_dataset_version="20260101000000_bbbbbbbb",
    )

    trace = svc._build_trace(
        trace_id="auto",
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

    assert trace.line_filter == {"L1": True, "L2": True}
    assert trace.window_partial is False
    assert trace.window_coverage_pct == 100


def test_AC3_build_trace_translates_scope_line(tmp_path):
    """Scope.line drives the line_filter dict.

    - None  -> network-wide
    - "L1"  -> only L1 enabled
    - "L2"  -> only L2 enabled
    """

    svc = AnalyticsQueryService(parquet_root=tmp_path)
    base = dict(
        period=Period(
            start=datetime(2026, 1, 1, tzinfo=timezone.utc),
            end=datetime(2026, 1, 31, tzinfo=timezone.utc),
        ),
        formula_version="formula-v1",
        asset_dataset_version="20260101000000_bbbbbbbb",
    )

    def trace_for(scope_line):
        filters = KPIFilters(scope=Scope(line=scope_line), **base)
        return svc._build_trace(
            trace_id="t",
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
            formula_reference="f",
            null_reason=None,
        )

    assert trace_for(None).line_filter == {"L1": True, "L2": True}
    assert trace_for("L1").line_filter == {"L1": True, "L2": False}
    assert trace_for("L2").line_filter == {"L1": False, "L2": True}


def test_AC3_build_trace_accepts_partial_period_overrides(tmp_path):
    """When the caller has computed partial-period state (FOUND-004
    territory), they pass it through. AC3 says defaults stand for now
    but the contract must accept overrides today so FOUND-004 is a
    drop-in next."""

    svc = AnalyticsQueryService(parquet_root=tmp_path)
    filters = KPIFilters(
        period=Period(
            start=datetime(2026, 1, 1, tzinfo=timezone.utc),
            end=datetime(2026, 1, 31, tzinfo=timezone.utc),
        ),
        scope=Scope(),
        formula_version="formula-v1",
        asset_dataset_version="20260101000000_bbbbbbbb",
    )

    trace = svc._build_trace(
        trace_id="partial",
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
        formula_reference="f",
        null_reason="partial_window",
        window_partial=True,
        window_coverage_pct=58,
    )
    assert trace.window_partial is True
    assert trace.window_coverage_pct == 58


# ---------------------------------------------------------------------------
# AC4 — Trace serialisation preserves the fields
# ---------------------------------------------------------------------------


def test_AC4_trace_json_serialisation_preserves_found003_fields():
    """JSON serialisation preserves every FOUND-003 field exactly.

    Strict-mode means a fully-symmetrical roundtrip would require
    re-typing every datetime/enum on the way back in. The contract
    assertion that matters here is the *output* shape — that's what
    R3's adapter and the audit storage consume.
    """

    t = Trace(**_trace_kwargs(
        line_filter={"L1": False, "L2": True},
        window_partial=True,
        window_coverage_pct=42,
    ))
    payload = t.model_dump(mode="json")
    assert payload["line_filter"] == {"L1": False, "L2": True}
    assert payload["window_partial"] is True
    assert payload["window_coverage_pct"] == 42

    # Python-native dump (not JSON-mode) must also carry them — this is
    # what the analytics service hands back to the FastAPI route layer.
    py = t.model_dump()
    assert py["line_filter"] == {"L1": False, "L2": True}
    assert py["window_partial"] is True
    assert py["window_coverage_pct"] == 42


# ---------------------------------------------------------------------------
# AC5 — Field-combination matrix
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "line_filter, window_partial, window_coverage_pct",
    [
        ({"L1": True, "L2": True}, False, 100),  # default
        ({"L1": True, "L2": False}, False, 100), # L1 only, full window
        ({"L1": False, "L2": True}, True, 25),   # L2 only, leading edge
        ({"L1": True, "L2": True}, True, 92),    # both lines, mostly covered
        ({"L1": False, "L2": False}, True, 0),   # degenerate filter +
                                                 # zero coverage (caller's
                                                 # responsibility, but the
                                                 # contract accepts it)
    ],
)
def test_AC5_combinations_serialise_correctly(
    line_filter, window_partial, window_coverage_pct
):
    t = Trace(**_trace_kwargs(
        line_filter=line_filter,
        window_partial=window_partial,
        window_coverage_pct=window_coverage_pct,
    ))
    out = t.model_dump(mode="json")
    assert out["line_filter"] == line_filter
    assert out["window_partial"] is window_partial
    assert out["window_coverage_pct"] == window_coverage_pct


# ---------------------------------------------------------------------------
# Contract-shape guard: flat fields, not a nested struct
# ---------------------------------------------------------------------------


def test_no_nested_partial_period_struct():
    """Q-FOUND-003a/b: Contract v0.1 (frozen 2026-05-07 with R3)
    requires flat fields. A nested ``window`` or ``partial_period``
    field would break R3's mock adapter — guard against it."""

    fields = Trace.model_fields
    assert "window" not in fields, (
        "Adding a nested 'window' field would break Contract v0.1. "
        "Re-coordinate with R3 before introducing nesting."
    )
    assert "partial_period" not in fields, (
        "Same: nested 'partial_period' breaks Contract v0.1."
    )
