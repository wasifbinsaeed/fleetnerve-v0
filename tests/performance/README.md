# FleetNerve performance test harness

Backs the locked NFRs in AGENT_RULES §9.5. One opt-in pytest run
exercises each NFR against a synthetic dataset shaped like production
Maximo output, asserts the timing budget, and prints a baseline table.

## Running

Default `pytest` runs skip this directory (see `pytest.ini` →
`addopts = -m "not performance"`). To run the perf suite:

```bash
pytest -m performance
```

For a deeper sample (target production scale):

```bash
PERF_WO_COUNT=360000 pytest -m performance
```

## Locked NFRs covered

| NFR (AGENT_RULES §9.5)                | Test file                            | Budget |
|---------------------------------------|---------------------------------------|--------|
| Analytics query response, single KPI  | `test_perf_query_response.py`         | 500 ms |
| Cold recompute, full snapshot         | `test_perf_cold_recompute.py`         | 60 s   |
| Dashboard composite (backend slice)   | `test_perf_dashboard_composite.py`    | 3 s    |

Each test FAILS if its budget is exceeded. They are not advisory.

## Initial baseline (50k WO, single seeded run)

Captured 2026-05-08 on the developer reference machine
(macOS 25.4 / Apple Silicon / Python 3.14.3 / DuckDB 1.5.x).

| Metric                            | Median     | NFR budget | Headroom |
|-----------------------------------|------------|------------|----------|
| MTBF query (steady state, n=5)    |   21 ms    |   500 ms   |  ~24x    |
| Cold recompute (single shot)      |   42 ms    |    60 s    | ~1400x   |
| Dashboard composite (5 KPI calls) |   84 ms    |     3 s    |   ~36x   |

These numbers will not be representative of CI hardware or full-scale
data. They establish that the harness exercises the relevant code
paths and that today's implementation has comfortable headroom; CI
should record its own baseline once the perf job is wired up.

## How the fixture works

`tests/performance/conftest.py` builds **once per pytest session**:

1. A 50k-row synthetic Work Order Parquet dataset, time-partitioned
   by `report_date`'s year/month, written by the real `ParquetWriter`.
2. A 5,000-row Asset reference dataset under a separate
   `dataset_version=`. Asset tags align with the WO generator so JOINs
   on `asset_tag` find real rows (otherwise perf measurements would
   under-report — empty-join queries are unrealistically fast).

Both datasets land under `tmp_path_factory` and are cleaned up by
pytest's session teardown.

The `PERF_WO_COUNT` env var overrides the default (with a 1,000 floor
to keep results meaningful).

## How to add a new perf test

1. Pick or create a file under `tests/performance/`. Module names must
   start with `test_perf_` for clarity.
2. Mark the module:

   ```python
   import pytest
   pytestmark = pytest.mark.performance
   ```

3. Use the `perf_dataset` and `perf_baseline_period` fixtures from
   `conftest.py`. They give you a real Parquet root, dataset versions
   for both WO and Asset, and a sensible default period.
4. Time with `time.perf_counter()`. For steady-state metrics (queries),
   take a small warmup followed by 3-5 measured runs and assert the
   **median**, not the min — median reflects what users see.
5. Record observations via `record_property(...)` (pytest builtin).
   The conftest's `pytest_terminal_summary` hook will surface every
   `perf_*` property in the run summary for baseline capture.
6. Hard-assert the NFR: `assert metric < budget, "<diagnostic>"`.

## How to update the baseline

Run the suite, copy the printed `perf baseline` block into the table
above. Keep the date, hardware, and Python version in the heading so
future readers can interpret regressions correctly. Don't lower a
budget without an architect note in the PR description — the budgets
are NFR contracts.

## What this harness is *not*

- Not a benchmark suite for absolute throughput claims.
- Not a hardware acceptance test — CI must record its own numbers.
- Not a substitute for full-scale (~360k WO) production validation;
  it's a regression gate at representative-shape scale that catches
  algorithmic regressions early.
