# FleetNerve -- Operating Rules & Data Semantics

**Document version:** 1.4 (LOCKED)
**Last updated:** 2026-05-04
**Owned by:** Product Owner (rules) + PM (maintenance)
**Read by:** Every agent before any data-touching story
**Status:** All open items closed. Ready for repo commit at `/docs/OPERATING_RULES.md`.

---

## Purpose of This Document

This document captures the **operating rules and data semantics** that govern how FleetNerve interprets Maximo data. These rules are domain truth -- they come from the Product Owner's experience as a CBTC O&M practitioner. They are not negotiable architectural choices; they are the contract between Maximo's data and FleetNerve's calculations.

Any agent producing a metric, a transformation, or a calculation must consult this document. **Silence in the spec defers to these rules.**

---

## Rule Index

| ID | Rule | Affects |
|---|---|---|
| OR-001 | System Mapping is the canonical system-grouping rule | All metrics, all dashboards |
| OR-002 | WO extract is the master source of truth | Ingestion, ADR-005, every calculation |
| OR-003 | Station is derived from first 3 chars of LOCATION | Location-based metrics |
| OR-004 | ASSETDESC is the Equipment name for display | Asset profile, bad actors panel |
| OR-005 | Repair time = ACTFINISH - ACTSTART | MTTR, repair time metrics |
| OR-006 | CCLINE is the Line filter (L1 / L2) | Filter rail across all modules |
| OR-007 | CCTRDELAY + CCRELIABILITY are the delay pair | Train delay analytics |
| OR-008 | ITEMDESC + ITEMQTY are the spare consumption pair | Spare parts consumption |
| OR-009 | Number of WOs = Number of Failures | Failure counts in all metrics |
| OR-010 | Fault Attribution is the RAMS-include signal | RAMS engine, ADR-005 |
| OR-011 | Empty Attribution defaults to Under Investigation | Default attribution value |
| OR-012 | Two-lens model -- Failure Analysis includes all; RAMS only BACS + CAMCO | Every metric and module -- defines which lens applies |

---

## OR-001 -- System Mapping Is The Canonical System-Grouping Rule

**Rule:**
The `System Mapping` reference data file is the **canonical authority** for grouping work orders into "systems" in FleetNerve.

The mapping uses two Maximo fields together:
- `PERSONGROUP` (the crew assigned to do the work)
- `OWNERGROUP` (the team owning the work order)

The lookup yields a **System** name (e.g., `SIG`, `RST`, `MEP Hard`).

**Why this matters:**
Maximo carries multiple potential system signals (asset System Code, location codes, work group affiliations). FleetNerve uses ONE of them -- the (PERSONGROUP, OWNERGROUP) -> System lookup -- for all analytical rollups. This matches how the maintenance organization actually groups work.

**The mapping aligns across all three transactional files:**
- WO file (`CCWOCMANDACC`)
- FRACAS file (`CCRSTFRCAS`)
- WO Attribution file

All three carry PERSONGROUP and OWNERGROUP. Apply the System Mapping lookup uniformly.

**Implementation note:**
- System Mapping is **reference data** (versioned, infrequent updates) -- see EP-02-US-018.
- Apply at query time, not ingest time, so re-categorisations don't require re-ingest.
- Trace must record `system_mapping_version` at calculation time (per ADR-001 caching, ADR-005 source priority).

**Asset file `System Code` is metadata, not the canonical grouping.**
The asset file's `System Code` (e.g., `RST`, `FMH`, `PSD`) may differ in label or scope from the System Mapping result. When they conflict, **System Mapping wins for analytical rollups**; Asset System Code remains visible on asset profile pages as a Maximo-side reference.

**Out-of-mapping handling:**
A (PG, OG) pair not in the System Mapping table is logged as a diagnostic and assigned to a system bucket called `UNMAPPED`. Metrics filtered by system exclude `UNMAPPED` rows by default with a banner: "X work orders not categorised -- review System Mapping."

**Locked v0 mapping table:**

```
PERSONGROUP    OWNERGROUP    SYSTEM
-------------  ------------  ---------
BACSMC         MECIVIL       CIVIL
MECIVIL        MECIVIL       CIVIL
BACSMC         MEFMCSA       CIVIL A
ELECFMSC       MEFMCSA       CIVIL A
MEFMCSA        MEFMCSA       CIVIL A
BACSMC         MEFMHARD      MEP Hard
BACSREL        MEFMHARD      MEP Hard
ELECFMSC       MEFMHARD      MEP Hard
HVACFMSC       MEFMHARD      MEP Hard
MECHFMSC       MEFMHARD      MEP Hard
MEFMHARD       MEFMHARD      MEP Hard
MECHFMSC       MEFMSOFT      MEP Soft
SSFMSC         MEFMSOFT      MEP Soft
MEFMSOFT       MEFMSOFT      MEP Soft
BACSMC         MESMNS        Track
TRWCOOR        MESMNS        Track
BACSREL        MESMNS        REL
RELCOOR1       MESMNS        REL
RSTCOOR1       MESMNS        RST
SIGCOOR1       MESMNS        SIG
PSDCOOR1       MESMNS        PSD
DWECOOR1       MESMNS        DWE
COMCOOR1       MESMNS        COMM

Total: 24 mappings -> 11 systems
```

The `(MEFMSOFT, MEFMSOFT) -> MEP Soft` entry is included per PO confirmation 2026-05-04.

**Resolves:** RISK-013 (competing system definitions).

---

## OR-002 -- WO Extract Is The Master Source Of Truth

**Rule:**
The WO extract (`CCWOCMANDACC` family) is the **master reference file**. When the same field appears in multiple files for the same WONUM, the WO file's value is canonical regardless of upload order or recency.

**Specifically:**
- If `STATUS` differs between WO and FRACAS -> WO wins.
- If `ACTSTART` differs between WO and Attribution -> WO wins.
- If `LOCATION` differs between WO and FRACAS -> WO wins.
- And so on for every shared field.

**Why this matters:**
This rule formalises the architectural decision in **ADR-005 -- Multi-file Ingestion and Source Priority** (Option 3). Last-upload-wins is explicitly rejected. WO is canonical.

**FRACAS and Attribution contributions:**
- FRACAS contributes ONLY: spare-part consumption (`ITEMNUM`, `ITEMDESC`, `ITEMQTY`, `TOTAL_REGULARHRS`) and WO linkage.
- Attribution contributes ONLY: attribution category, FRB status, KPI inclusion flag, and supporting metadata not present in WO.

**Conflict diagnostics:**
When a shared field disagrees across files, the conflict is logged (not used as truth) and surfaced on the Data Quality dashboard. The WO value flows to all calculations; the diagnostic exists for data hygiene investigation.

**Resolves:** RISK-009 (silent field conflicts).

---

## OR-003 -- Station Is Derived From First 3 Chars Of LOCATION

**Rule:**
Every WO's `LOCATION` field begins with a 3-character station code. Example:

| LOCATION value | Station code |
|---|---|
| `2A3SS0-P01-PLAT` | `2A3` |
| `1C1XX0-G00-LOB02` | `1C1` |
| `1A1AS0-+UB16` | `1A1` |
| `2E1SS0-G00-ENT02` | `2E1` |

**Why this matters:**
Several v0 metrics are station-aware (Top Locations panel, Failure rate by location, station-level filtering). Without explicit derivation, the system would group by full LOCATION codes which fragments the analysis.

**Implementation note:**
- Apply at query time as a derived column (`station_code = SUBSTR(LOCATION, 1, 3)`).
- Do NOT mutate ingested data. The raw LOCATION is preserved verbatim.
- Surface `station_code` as a first-class filter in the UI alongside Line.
- A station name lookup table (station_code -> human-readable station name) may be added as reference data post-v0 if available.

**v0 scope (PO directive 2026-05-04):**
For v0, the **3-character LOCATION prefix IS the station**. There is no separate human-readable station name. The 3-character code is what gets displayed in:
- Top Locations chart (Failure Analysis dashboard panel 2)
- Failure rate by location (Reliability Monitor Metric 16)
- Asset profile location field
- Filter rail "Station" filter

**Display convention:**
- Station label = 3-character code (e.g., `2A3`, `1C1`, `1A1`)
- No translation, no lookup, no enrichment in v0
- A station-name lookup may be added post-v0 if a master station list emerges

**For sorting / grouping:**
Stations sort lexically (`1A1`, `1A2`, `1B1`, ..., `2A1`, `2A2`, ...) which produces a roughly Line-1-then-Line-2 ordering matching how Riyadh stations are numbered. This is acceptable for v0 dashboards.

---

## OR-004 -- ASSETDESC Is The Equipment Name For Display

**Rule:**
The `ASSETDESC` field in the WO file is the **human-readable equipment name** used for display in dashboards, panels, and traces. Combined with the System (from OR-001), it forms the canonical "what is this thing" label.

**Examples:**

| System (from OR-001) | ASSETDESC | Display |
|---|---|---|
| `SIG` | `Point Machine` | "SIG -- Point Machine" |
| `MEP Hard` | `FIRE SHUTTER T2500_120027` | "MEP Hard -- Fire Shutter T2500_120027" |
| `RST` | `Bogie - Suspension` | "RST -- Bogie - Suspension" |

**Why this matters:**
- `ASSETNUM` (e.g., `FSH0277`) is a system-internal ID -- useful for joins, useless for humans.
- `ASSETDESC` is what a maintainer says out loud: *"the point machine at 2A3."*

**Implementation note:**
- Use ASSETDESC for all display labels in:
  - Asset profile header
  - Bad actors panel rows
  - Asset deep-dive timeline header
  - Trace drawer references
- Use ASSETNUM for joins, IDs, and URLs.
- ASSETTAG is a third Maximo identifier -- kept for cross-reference but not used as primary display.

**Truncation:**
For dashboard tiles or compact panels, truncate ASSETDESC to ~40 characters with full text on hover/expand. Matches the existing UI/UX spec convention for asset tag truncation.

---

## OR-005 -- Repair Time = ACTFINISH - ACTSTART

**Rule:**
The repair time for any WO is computed as:
```
repair_duration_hrs = (ACTFINISH - ACTSTART) / 3600
```

**Where both fields are present.** Where either is null, the WO is excluded from repair-time calculations (NOT defaulted to zero).

**Why this matters:**
This is the source-of-truth definition for repair time across:
- MTTR calculations (RAMS engine)
- Avg repair time per asset class (Reliability Monitor Metric 3)
- Repair efficiency / wrench time analysis (Metric 24, with TOTAL_REGULARHRS providing the labour-only portion)
- Asset timeline duration display

**Edge cases:**
- `ACTSTART > ACTFINISH` -> log as data anomaly, exclude from calculation
- `ACTSTART = ACTFINISH` -> 0-hour repair, included (no special handling)
- Repair times > 7 days -> flagged as diagnostic but not excluded (long repairs are real)
- WOs with status != `COMP` / `CLOSE` -> exclude from repair-time aggregates (work not yet finished)

**Trace contribution:**
Every metric trace using repair time records:
- Total WO count considered
- WO count excluded due to null actstart/actfinish
- WO count excluded due to status filter
- WO count excluded due to data anomaly

**Distinguish from other time metrics:**
- `repair_duration` = ACTFINISH - ACTSTART (this rule)
- `wrench_time` = TOTAL_REGULARHRS from FRACAS (labour effort, not elapsed)
- `logistics_delay` = repair_duration - wrench_time (idle time waiting for parts/team)
- `response_time` = ACTSTART - AFFECTEDDATE (time-to-first-touch)

---

## OR-006 -- CCLINE Is The Line Filter (L1 / L2)

**Rule:**
`CCLINE` is the canonical Line identifier for filtering across all modules.

**Allowed values (v0):** `L1`, `L2`. Other values are logged as diagnostics and treated as `UNKNOWN`.

**Why this matters:**
Riyadh Metro v0 is dual-line. The Line filter appears on every dashboard's filter rail (Failure Analysis, Reliability Monitor, Leadership). Without consistent line semantics, cross-module filtering produces inconsistent results.

**Implementation note:**
- CCLINE present in WO file as a column -- use directly.
- Asset file has CCLINE too -- overlap, but per OR-002 the WO value wins.
- Filter UI: dual-toggle (L1 / L2) with default-all-selected behaviour.
- All metrics computed line-aware; trace records the line filter applied.

**Future-proofing:**
The system must accept additional line values without code change (e.g., `L3` if a third line is added). Add as a config-driven enum, not hardcoded.

---

## OR-007 -- CCTRDELAY + CCRELIABILITY Are The Delay Pair

**Rule:**
Train delay is captured by two related fields acting as a pair:

| Field | Meaning | Type |
|---|---|---|
| `CCTRDELAY` | Delay time in hours/minutes (numeric) | Quantitative |
| `CCRELIABILITY` | Delay type / classification | Categorical |

**Where CCRELIABILITY values are determined by data discovery, not pre-enumerated.**

**Enumeration policy (PO directive 2026-05-04):**
- Do NOT hardcode the allowed CCRELIABILITY enum at code level.
- On every upload, enumerate the distinct CCRELIABILITY values present in the data.
- Treat each distinct value as its own analytical category.
- Surface the discovered category list on the Data Quality dashboard so PO/RAMS can review additions over time.
- New categories appearing in subsequent uploads are auto-accepted (not blocked) but flagged on the upload validation preview: "X new delay categories detected: [list]. Review and confirm."

**Initial categories observed in real data sample (Apr 2026 export):**
- `NON-SERVICE AFFECTING UPON FURTHER REVIEW`
- `SERVICE AFFECTING - DELAY`
- `SERVICE AFFECTING - NO DELAY`
- (additional values emerge as more data is loaded)

The enumeration is **data-driven, not code-driven**. This is operationally honest -- Maximo's reliability classifications evolve, and FleetNerve must reflect what's actually there, not what was assumed at code-write time.

**Why this matters:**
Train delay analytics in v0 require both fields together:
- The duration alone is meaningless without context (was it service-affecting?)
- The category alone misses the magnitude

**Implementation note:**
- Both fields are nullable -- many WOs have neither (no train impact).
- Treat null `CCTRDELAY` as "no recorded delay" -- exclude from delay sum, do NOT default to zero.
- Use the pair to drive the criticality consequence score per functional-specs.md section 3.2.
- Surface both in the asset timeline detail panel.

**Naming alignment:**
The functional specs canonicalise:
- `CCTRDELAY` -> `delay_hours`
- `CCRELIABILITY` -> `delay_category` (or similar)

Both names are kept synchronised between docs and code.

---

## OR-008 -- ITEMDESC + ITEMQTY Are The Spare Consumption Pair

**Rule:**
Spare parts consumed during a failure are captured in the FRACAS file as:

| Field | Meaning |
|---|---|
| `ITEMNUM` | Spare part catalogue identifier |
| `ITEMDESC` | Human-readable spare description |
| `ITEMQTY` | Quantity consumed (number) |

**Why this matters:**
Spare parts consumption is a **MVP-mandatory metric** per the PO's earlier scope statement. The FRACAS file's 1:N model means a single WO can have multiple spare-part rows (one per consumed part).

**Implementation note:**
- A WO with no spare consumption produces zero FRACAS rows OR one row with null ITEMNUM (per functional-specs section 1.4).
- Aggregate ITEMQTY by ITEMNUM for "most-consumed spare" analytics.
- Display ITEMDESC for human-readable labels (matches OR-004 pattern).
- Spare Parts Consumption table (Failure Analysis dashboard panel 12) and Reliability Monitor Material Used metric both use this rule.
- Spares consumed per failure (Metric 10) = sum of ITEMQTY over WOs in scope.

**Edge cases:**
- `ITEMQTY = 0` -> row exists but no consumption (treat as zero)
- `ITEMQTY` null with non-null ITEMNUM -> log as data anomaly
- Same ITEMNUM appearing in multiple WO rows for same WONUM -> sum quantities

---

## OR-009 -- Number Of WOs = Number Of Failures

**Rule:**
For all v0 failure-counting metrics, **one WO equals one failure**. There is no further deduplication, no merging of related WOs into composite events.

**Why this matters:**
This is a **simplifying assumption** that defines the unit of analysis. It avoids ambiguity in:
- Failure Pareto charts (one bar per WO category)
- Bad actors metric (count of CM WOs in 90 days)
- Repeat failures (per OR -- counts WO occurrences)
- Monthly Failure Trend (WO count per month)

**Boundary cases:**
- A PARENT/CHILD WO relationship exists in Maximo (`PARENT` field). Per this rule, **both parent and child count as separate failures** in v0. Future post-v0 enhancement may roll up child WOs to parents.
- A WO with `WORKTYPE=CM` is a failure. A WO with `WORKTYPE=PM` is NOT a failure (it's preventive work).
- A WO that was opened and immediately cancelled (status `CAN`) is NOT counted as a failure (excluded from CM failure counts).

**Filtering rules for "failure" classification:**
```
A WO counts as a "failure" for v0 metrics when:
  - WORKTYPE = 'CM' (Corrective Maintenance), AND
  - The WO has not been cancelled (per cancellation rule below), AND
  - ATTRIBUTION (when loaded) does not exclude it from KPIs

Otherwise, it does not count toward failure counts.
```

**Cancellation rule (PO directive 2026-05-04):**
- Cancelled WOs are **ignored entirely** -- excluded from all v0 failure-count metrics, ALL counts (including total WO counts), and ALL aggregate calculations.
- Cancellation is determined by `STATUS` value falling into a configurable "cancelled" set.
- Initial seed values for the cancelled set: `CAN`, `CANCEL`, `CANCELLED`.
- The set is **data-driven** (similar to OR-007): if a previously-unseen status value semantically matches "cancelled" in production data, the PO/RAMS Specialist confirms once and the value is added to the configurable set. No code change required.
- Cancelled WOs ARE retained in storage (for audit / trace purposes) but are filtered out at query time before any aggregation runs.

**This rule applies uniformly:**
Every failure-count metric, every dashboard tile, every Pareto, every trace -- all exclude cancelled WOs. The trace records `excluded_cancelled_count` so the exclusion is transparent.

**Trace contribution:**
Every failure-count metric trace records:
- `total_wo_in_scope`
- `cm_wo_count`
- `excluded_cancelled_count`
- `excluded_by_attribution_count`
- `final_failure_count`

---

## OR-010 -- Fault Attribution Is The RAMS-Include Signal

**Rule:**
The `Fault Attribution` field in the WO Attribution file is the **single signal** that determines whether a WO contributes to RAMS calculations.

**Other FRB-process fields are explicitly NOT used for RAMS inclusion in v0:**
- `FRB Status` -- IGNORED in v0
- `KPI Affected (Y/N)` -- IGNORED in v0
- `KPI Name` -- IGNORED in v0
- `Warranty` (in Attribution file) -- IGNORED in v0
- `Fault Classification` -- IGNORED in v0
- `Asset Type` -- IGNORED in v0

**Used field beyond Fault Attribution:**
- `Attribution Status` -- RECORDED in trace as the workflow state, but does NOT change RAMS inclusion

**Why this matters:**
Per PO directive 2026-05-04, only `Fault Attribution` and `Attribution Status` are operationally meaningful in v0. The other FRB workflow fields are either consistently empty or not yet used in your CBTC O&M practice. ADR-005 must NOT build exclusion logic around fields that aren't populated in production data.

**Implementation note:**
- The Attribution ingestion pipeline (EP-02-US-015) reads ALL columns to preserve audit fidelity
- The RAMS engine reads ONLY `Fault Attribution` for inclusion logic
- Other Attribution fields are stored, retrievable, but unused in v0 calculations
- Trace records: `attribution_signal_used = "Fault Attribution"` and `attribution_signal_value = "<value>"` per WO

**Future-proofing:**
When CBTC operations evolve to use additional fields (e.g., `KPI Affected (Y/N)` becomes consistently populated), the rule can be extended without breaking existing traces -- `attribution_signal_used` becomes a list of fields applied.

**Resolves:** DECISION-B sub-question 1 (which fields drive RAMS inclusion).

---

## OR-011 -- Empty Attribution Defaults To Under Investigation

**Rule:**
When `Fault Attribution` is empty/null for a WO, the WO is treated **as if** `Fault Attribution = "3. Under Investigation"`.

**Whether the WO counts toward downstream calculations depends on the analytical lens applied -- see OR-012 (Two-Lens Model).**

**Why this rule exists separately from OR-012:**
This rule answers ONE question: *"What does empty Attribution mean?"*
OR-012 answers a different question: *"Which Attribution values are included in which lens?"*

Keeping them separate means future PO directives can change the default value (e.g., "treat empty as `0. Pending Categorisation` instead") without rewriting the inclusion rules.

**Implementation note:**
- The defaulting happens **at calculation time**, not at ingest time.
- The raw FRACAS / Attribution data is stored verbatim -- empty stays empty in storage.
- Defaulting is reversible: if a future Attribution upload populates the previously-empty value with a real attribution, calculations naturally update on next recompute.

**Trace contribution:**
- `attribution_empty_defaulted_count` (int -- WOs where empty Fault Attribution was treated as Under Investigation in this calculation)
- `default_attribution_value` (string -- currently always `"3. Under Investigation"`)

**Resolves:** DECISION-B sub-question 2 (default for empty Attribution).

---

## OR-012 -- Two-Lens Model: Failure Analysis Includes All; RAMS Only BACS + CAMCO

**Rule:**
FleetNerve operates with **two analytical lenses** over the same underlying data. Each metric, module, and dashboard declares which lens it uses, and traces record the lens explicitly.

**The two lenses:**

| Lens | Inclusion Criteria | Purpose |
|---|---|---|
| **Failure Analysis (Operational)** | All non-cancelled CM WOs, regardless of `Fault Attribution` value | Maintainers' operational reality -- every failure they actually dealt with |
| **RAMS (Contractual)** | Non-cancelled CM WOs where `Fault Attribution in {"1. BACS", "2. CAMCO"}` ONLY | Contractually defensible -- only attributed failures count |

**RAMS lens: explicit allow-list (not exclusion-list):**
- Default-deny semantics. Only values explicitly on the allow-list count toward RAMS.
- Initial v0 allow-list: `{"1. BACS", "2. CAMCO"}` -- locked.
- Future allow-list additions follow PO-explicit-add protocol (per OR-012 future policy below). New attribution values discovered in production data **do NOT auto-include** -- they default to excluded until PO adds them.

**Why allow-list, not exclusion-list:**
The allow-list is conservative-by-default. If a new attribution value (`7. NewCo`, `8. ThirdParty`) appears in data without PO action, it does NOT silently start counting toward RAMS. This protects ISA defensibility -- auditor sees only PO-confirmed categories in the numbers.

**Mandatory transparency requirement:**
Every RAMS view (dashboard, metric tile, report, trace drawer) MUST surface the excluded count prominently:

> *"X work orders excluded from RAMS because they lack BACS or CAMCO attribution."*

The exact wording is up to the UI/UX spec, but the substance is non-negotiable. RAMS must NEVER show numbers without showing what was excluded.

**Lens-by-module matrix (v0):**

| Module / Calculation | Lens | Notes |
|---|---|---|
| Failure Analysis (entire module) | Operational | Every panel, every chart |
| Reliability Monitor (all 22 metrics) | Operational | Maintainers' view of fleet reality |
| Train Delays | Operational | Operational impact of every delay |
| FRACAS | Operational | Investigation tool -- needs every WO |
| CMMS Upload / Data Quality | Raw (no lens) | Data hygiene, not analytics |
| **RAMS Engine -- MTBF** | **RAMS** | Allow-list applied |
| **RAMS Engine -- MTTR** | **RAMS** | Allow-list applied |
| **RAMS Engine -- Availability** | **RAMS** | Allow-list applied |
| **RAMS Engine -- Failure Rate (lambda)** | **RAMS** | Allow-list applied |
| **Future RAMS Reporting (Phase 7 PDFs)** | **RAMS** | Contractual reports |

**System Health Score (Reliability Monitor handover section 3.2):**
Uses **Operational lens**. Health score reflects what maintainers should act on -- every failure their team experienced, regardless of FRB attribution status. Architect to confirm in ADR-005.

**Lens declaration in trace:**
Every metric trace MUST record:
- `analytical_lens` (string -- `"operational"` or `"rams"`)
- `lens_inclusion_rule` (string -- human-readable, e.g., `"All non-cancelled CM WOs"` or `"CM WOs with Fault Attribution in {1. BACS, 2. CAMCO}"`)
- For RAMS lens specifically:
  - `rams_allow_list` (list -- e.g., `["1. BACS", "2. CAMCO"]`)
  - `rams_allow_list_version` (string -- versioned identifier)
  - `pre_lens_wonum_count` (int -- total WOs before lens applied)
  - `post_lens_wonum_count` (int -- WOs after lens applied)
  - `excluded_wonum_count` (int -- `pre_lens - post_lens`)
  - `excluded_attribution_breakdown` (dict -- count by attribution value, e.g., `{"3. Under Investigation": 47, "empty/null": 12}`)

**Future allow-list policy (Q2 directive 2026-05-04):**
- New attribution values appearing in production data are **NOT auto-added** to the RAMS allow-list.
- Default behaviour: new values are **excluded from RAMS** until PO explicitly adds them.
- Architect to specify the configuration mechanism in ADR-005 (likely an admin UI panel or a config table similar to `rm_thresholds`).
- Each addition to the allow-list bumps `rams_allow_list_version` so historical traces remain reproducible.
- New unrecognised values surface as diagnostics on the Data Quality dashboard for PO review.

**Architectural consequence flagged by PM:**
The Operational lens is the "include everything" default. The RAMS lens is the strict, audit-defensible filter. **In v0, every RAMS view will show a non-zero excluded count** because Under Investigation and empty-attribution WOs both fall outside `{BACS, CAMCO}`. This is **correct, expected, and a feature** -- it makes the FRB process bottleneck visible to leadership.

**Resolves:** DECISION-B refined (PO directive 2026-05-04). Supersedes the v1.2 interpretation of OR-011 that conflated default value with RAMS inclusion.

---

### OR-012 Clarification -- Reliability Monitor System Health Score

(Added v1.4 per Architect SHS-001 decision, 2026-05-04.)

The Reliability Monitor System Health Score is calculated under the **Operational lens**.

**UI label:**
- Operational Health Score

**Required UI badge:**
- `Lens: Operational`

**Interpretation:**
- This score is a maintenance action indicator.
- It is NOT a contractual RAMS KPI.
- It may move differently from RAMS Availability, MTBF, MTTR, or Failure Rate because those RAMS KPIs use the RAMS lens.

**Fault Attribution treatment:**
- Fault Attribution shall NOT exclude records from the Operational Health Score.
- All non-cancelled corrective maintenance work orders are included.

**Trace requirement:**
- Every Health Score trace must explicitly declare the calculation lens and population rule.
- Specifically, the trace must record:
  - `lens` = `Operational`
  - `included_population_rule` (human-readable)
  - `excluded_population_rule` (human-readable, e.g., cancellation criteria)
  - `fault_attribution_treatment` = `not used for inclusion`
  - `formula_version`
  - `component_input_values` (trend_pct_change, repeat_failure_rate, cm_pm_ratio_value, pm_escape_rate)
  - `component_deductions` (each formula term)
  - `final_score` and `health_status` (healthy/warning/critical)
  - `dataset_version`
  - `schema_version`
  - `calculated_at`

**Future extension (post-v0):**
If a future release introduces a RAMS-lens health score, the formula shall NOT be changed. The same formula may be run against a RAMS-lens input population and must be displayed as a SEPARATE metric with distinct labelling (e.g., "RAMS Health Score" with `Lens: RAMS` badge).

No other Reliability Monitor metric lens revisions are recommended at this time.

---

## How Rules Apply To Existing Metrics

The following table maps the 22 in-scope Reliability Monitor metrics to which Operating Rules govern their calculation:

| Metric # | Name | Lens | Rules Applied |
|---|---|---|---|
| 1 | Chronic bad actors | Operational | OR-001, OR-009, OR-012 |
| 2 | Repeat failures (redefined) | Operational | OR-001, OR-002, OR-009, OR-012 |
| 3 | Avg repair time per asset class | Operational | OR-001, OR-005, OR-009, OR-012 |
| 4 | CM/PM ratio per system | Operational | OR-001, OR-009, OR-012 |
| 5 | PM escape rate | Operational | OR-001, OR-002 |
| 7 | Failures by shift/time | Operational | OR-001, OR-009, OR-012 |
| 8 | PM overdue rate | Operational | OR-002 |
| 9 | Response time per priority | Operational | OR-002, OR-005, OR-012 |
| 10 | Spares consumed per failure | Operational | OR-008, OR-009, OR-012 |
| 11 | Labour hours per asset class | Operational | OR-001, OR-008 |
| 13 | PM-generated follow-on CMs | Operational | OR-002 |
| 14 | Backlog age | Operational | OR-002 |
| 15 | Spares stockout events | Operational | OR-008 |
| 16 | Failure rate by location | Operational | OR-003, OR-009, OR-012 |
| 17 | PM task duration accuracy | Operational | OR-005 |
| 18 | First-time fix rate | Operational | OR-002, OR-009 |
| 19 | PM compliance by crew | Operational | OR-001, OR-002 |
| 21 | Rotable turnaround time | Operational | OR-005, OR-008 |
| 22 | Infant mortality detection | Operational | (asset INSTALLATION DATE), OR-009, OR-012 |
| 23 | Ageing/wear-out trend | Operational | (asset INSTALLATION DATE), OR-009, OR-012 |
| 24 | Wrench time vs logistics delay | Operational | OR-005, OR-008 |
| 25 | Contractor vs in-house | Operational | OR-001 |
| **System Health Score** (RM section 3.2) | **Operational** | OR-001, OR-005, OR-009, OR-012 -- Architect to confirm in ADR-005 |
| **RAMS engine -- MTBF** | **RAMS** | OR-005, OR-009, OR-010, OR-011, **OR-012 (allow-list)** |
| **RAMS engine -- MTTR** | **RAMS** | OR-005, OR-009, OR-010, OR-011, **OR-012 (allow-list)** |
| **RAMS engine -- Availability** | **RAMS** | OR-005, OR-009, OR-010, OR-011, **OR-012 (allow-list)** |
| **RAMS engine -- Failure Rate (lambda)** | **RAMS** | OR-009, OR-010, OR-011, **OR-012 (allow-list)** |

(Metrics 6, 12, 20 cut from v0 per earlier scope decisions; metrics 11/15 partially supported pending further data.)

**Lens application principle:**
- Reliability Monitor metrics use **Operational** lens -- maintainers see all failures.
- RAMS engine metrics use **RAMS** lens -- strict allow-list (BACS + CAMCO only).
- Every trace declares its lens explicitly.
- Mandatory transparency: RAMS views always show "X WOs excluded -- no BACS/CAMCO attribution."

---

## Open Items -- All Closed

The four open items from v1.0 plus DECISION-B sub-questions, refinement, and SHS-001 have been resolved per PO and Architect directives on 2026-05-04:

| Item | Resolution | Recorded in |
|---|---|---|
| OR-001 -- `(MEFMSOFT, MEFMSOFT)` mapping | [OK] **ADD** to System Mapping -> MEP Soft | OR-001 locked table |
| OR-007 -- CCRELIABILITY enumeration | [OK] **Data-driven**, no hardcoded enum, review at each upload | OR-007 enumeration policy |
| OR-009 -- Cancelled WO handling | [OK] **Ignore entirely** (excluded from ALL counts, configurable cancellation set) | OR-009 cancellation rule |
| OR-003 -- Station-name lookup | [OK] **Not needed in v0** -- 3-char LOCATION prefix IS the station | OR-003 v0 scope |
| DECISION-B-1 -- which Attribution fields drive RAMS | [OK] **Only Fault Attribution + Attribution Status** -- others ignored in v0 | OR-010 |
| DECISION-B-2 -- empty Attribution default | [OK] **Default to Under Investigation** (separate from inclusion logic) | OR-011 |
| DECISION-B refined -- two-lens model | [OK] **Failure Analysis includes all; RAMS only BACS + CAMCO with mandatory excluded-count surfacing** | OR-012 |
| Q1 -- RM metrics lens | [OK] **All RM metrics use Operational lens** | OR-012 lens-by-module matrix |
| Q2 -- Future allow-list policy | [OK] **PO-explicit-add (default-deny)** | OR-012 future allow-list policy |
| SHS-001 -- Health Score lens | [OK] **Operational lens confirmed by Architect** | OR-012 clarification subsection |

**Document is locked at v1.4 and ready for repo commit.**

---

## Document Maintenance

**This document is a living artefact.** Rules added here:
- Take effect immediately for any new story
- Override silent assumptions in older specs
- Are audited weekly by the Documentation Steward (R8) for drift against actual code behaviour

**To add a rule:** PO drafts in plain English, PM formalises in the OR-### format above, Architect reviews for consistency with ADRs, document version bumps.

**To change a rule:** Same process. Old rules are not deleted -- they are marked `SUPERSEDED` with a pointer to the replacement, preserving the audit trail.

---

## Document Control

| Version | Date | Author | Changes |
|---|---|---|---|
| 1.0 | 2026-05-04 | PM (with PO source rules) | Initial creation. 9 rules captured from PO operating-knowledge brief. |
| 1.1 | 2026-05-04 | PM (with PO confirmations) | All four v1.0 open items closed: OR-001 mapping locked (24 rows, 11 systems), OR-007 enumeration set to data-driven, OR-009 cancelled WOs ignored entirely, OR-003 station = 3-char LOCATION prefix. Document LOCKED. |
| 1.2 | 2026-05-04 | PM (with PO confirmations on DECISION-B) | DECISION-B partially closed. Two new rules added: OR-010 (Fault Attribution as RAMS-include signal; FRB Status / KPI Affected ignored in v0), OR-011 (empty Attribution defaults to Under Investigation; Under Investigation COUNTS toward RAMS; configurable exclusion list initially empty). Document LOCKED. |
| 1.3 | 2026-05-04 | PM (with PO refinement on DECISION-B) | **Two-lens model introduced.** OR-012 added: Failure Analysis lens (include all) for operational modules; RAMS lens (BACS + CAMCO allow-list ONLY) for RAMS engine. Mandatory excluded-count surfacing on every RAMS view. Future allow-list policy: PO-explicit-add (default-deny). OR-011 simplified to default-value rule only (inclusion logic moved to OR-012). Reliability Monitor metrics confirmed Operational lens. RAMS engine metrics confirmed RAMS lens. Metrics-to-rules table updated with explicit lens column. **Supersedes v1.2 RAMS inclusion behaviour.** Document LOCKED. |
| 1.4 | 2026-05-04 | PM (with Architect SHS-001 ratification) | **OR-012 clarification subsection added** for Reliability Monitor System Health Score. Architect confirmed Operational lens. UI labelling locked: "Operational Health Score" with `Lens: Operational` badge. Trace requirements expanded with 11 explicit fields. Future-extension clause added (RAMS-lens health score, if added post-v0, must be a separate metric with distinct labelling, not a formula change). UI/UX Module C amendment text staged for next spec amendment pass. Document LOCKED. |

