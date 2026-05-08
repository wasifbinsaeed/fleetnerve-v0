"""Reproducible synthetic Work Order generator for the perf harness.

A perf NFR is only meaningful against representative-shape data. This
module produces ``WorkOrder`` instances with realistic distributions of
status, worktype, priority, system grouping, and timestamps — seeded
so two runs on the same machine produce identical Parquet bytes.

Scale targets (per FOUND-005 brief):
    - Harness foundation: ~50k WO (target for CI)
    - Production target:  ~360k WO (full Maximo export)

The generator deliberately avoids importing heavy fixtures from
``tests/conftest.py`` so a perf run can stand on its own.
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone
from typing import Iterable, List

from schemas.canonical_v1 import (
    Asset,
    AssetClass,
    CCReliability,
    WOPriority,
    WorkOrder,
    WorkOrderStatus,
    WorkType,
)


_ASSET_TAG_COUNT = 5_000  # WO synth picks asset_tag in [1, 5000]


_STATUS_DISTRIBUTION = (
    (WorkOrderStatus.COMP, 0.55),
    (WorkOrderStatus.CLOSE, 0.20),
    (WorkOrderStatus.INPRG, 0.10),
    (WorkOrderStatus.OPEN, 0.10),
    (WorkOrderStatus.CAN, 0.05),
)

_WORKTYPE_DISTRIBUTION = (
    (WorkType.CM, 0.65),
    (WorkType.PM, 0.35),
)

_RELIABILITY_DISTRIBUTION = (
    (CCReliability.NOT_SERVICE_AFFECTING, 0.60),
    (CCReliability.SERVICE_AFFECTING_NO_DELAY, 0.25),
    (CCReliability.SERVICE_AFFECTING_WITH_DELAY, 0.10),
    (CCReliability.TRAIN_WITHDRAWN, 0.05),
)

_LINES = ("L1", "L2", "L3", "L4")
_PERSON_GROUPS = ("PG-SIG", "PG-RST", "PG-MEP", "PG-CIVIL", "PG-COMMS")
_OWNER_GROUPS = ("OG-SIG", "OG-RST", "OG-MEP", "OG-OPS")
_STATIONS = tuple(f"L{ln}-S{idx:02d}" for ln in (1, 2, 3, 4) for idx in range(1, 16))


def _weighted_pick(rng: random.Random, dist):
    r = rng.random()
    cum = 0.0
    for value, weight in dist:
        cum += weight
        if r <= cum:
            return value
    return dist[-1][0]


def generate_work_orders(
    n: int,
    *,
    seed: int = 4_2,
    period_start: datetime = datetime(2025, 1, 1, tzinfo=timezone.utc),
    period_end: datetime = datetime(2025, 12, 31, tzinfo=timezone.utc),
) -> List[WorkOrder]:
    """Produce ``n`` synthetic WorkOrder instances with realistic shape.

    Deterministic for a given ``seed``. The default span (one calendar
    year) keeps the year/month partition fan-out at twelve directories,
    which is enough to exercise pruning without exploding file count.
    """

    rng = random.Random(seed)
    span_seconds = int((period_end - period_start).total_seconds())

    out: List[WorkOrder] = []
    for i in range(n):
        report_date = period_start + timedelta(
            seconds=rng.randint(0, span_seconds)
        )
        status = _weighted_pick(rng, _STATUS_DISTRIBUTION)
        worktype = _weighted_pick(rng, _WORKTYPE_DISTRIBUTION)

        # Repair window: 80% of completed/closed WOs have act_start +
        # act_finish (so MTTR queries have something to chew on).
        act_start = None
        act_finish = None
        if status in (WorkOrderStatus.COMP, WorkOrderStatus.CLOSE):
            if rng.random() < 0.8:
                act_start = report_date + timedelta(
                    minutes=rng.randint(5, 240)
                )
                act_finish = act_start + timedelta(
                    minutes=rng.randint(15, 480)
                )

        priority = WOPriority(rng.choice((1, 2, 3)))
        line = rng.choice(_LINES)
        station = rng.choice(_STATIONS)
        person_group = rng.choice(_PERSON_GROUPS)
        owner_group = rng.choice(_OWNER_GROUPS)

        out.append(
            WorkOrder(
                wonum=f"WO-{i:08d}",
                worktype=worktype,
                status=status,
                description=f"synthetic perf WO #{i}",
                asset_tag=f"AST-{rng.randint(1, 5000):05d}",
                report_date=report_date,
                act_start=act_start,
                act_finish=act_finish,
                wo_priority=priority,
                cc_line=line,
                cc_reliability=_weighted_pick(rng, _RELIABILITY_DISTRIBUTION),
                location=station,
                person_group=person_group,
                owner_group=owner_group,
            )
        )
    return out


def generate_assets(seed: int = 17) -> List[Asset]:
    """Produce the Asset snapshot that WorkOrder.asset_tag values join
    against. One row per asset tag the WO generator can produce."""

    rng = random.Random(seed)
    systems = ("SIG", "RST", "MEP", "CIV", "COMMS")
    subsystems = ("S1", "S2", "S3", "S4")
    out: List[Asset] = []
    for i in range(1, _ASSET_TAG_COUNT + 1):
        out.append(
            Asset(
                asset_tag=f"AST-{i:05d}",
                asset_description=f"synthetic asset {i}",
                system=rng.choice(systems),
                subsystem=rng.choice(subsystems),
                equipment_parent="ROOT",
                line=rng.choice(_LINES),
                asset_class=rng.choice(list(AssetClass)),
                is_rotatable=rng.random() < 0.30,
            )
        )
    return out


def chunked(records, size: int):
    """Yield ``records`` in chunks of ``size`` for batched writes."""

    buf: list = []
    for r in records:
        buf.append(r)
        if len(buf) >= size:
            yield buf
            buf = []
    if buf:
        yield buf
