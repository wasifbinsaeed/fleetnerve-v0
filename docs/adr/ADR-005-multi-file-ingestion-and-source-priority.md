# ADR-005 -- Multi-file Ingestion and Source Priority

**Status:** Proposed
**Date:** 2026-05-04
**Authors:** Architect (R1) with PM coordination
**Approval:** Engineering Lead (PO) approved 2026-05-04 per TD-001 ratification
**Supersedes:** None
**Superseded by:** None

---

## Status

Proposed

## Context

FleetNerve ingests Maximo data from multiple transactional file families that overlap in content but serve different operational purposes.

The three transactional file families in scope are:

1. **WO** -- base work order data.
2. **FRACAS** -- spare parts and FRACAS-related records, including one-to-many spare-part rows per WO.
3. **WO Attribution** -- Fault Attribution and FRB process metadata mapped to WOs.

Real PO data shows material overlap between these sources:

- 18 of 26 FRACAS columns duplicate WO columns.
- WO Attribution overlaps WO on approximately 10 columns.
- WO, FRACAS, and WO Attribution all carry `PERSONGROUP` and `OWNERGROUP`.

Without a formal source-priority rule, FleetNerve risks inconsistent calculations, hidden last-upload-wins behaviour, and conflicting values across modules.

This ADR records the approved architecture from TD-001:

> Option 3 -- Unified WO Record on Read.

Under this architecture, transactional files are stored separately and joined at analytical query time into a governed per-WO analytical view.

This ADR is governed by `/docs/OPERATING_RULES.md` v1.4, especially:

- OR-001 -- System Mapping is canonical for system grouping.
- OR-002 -- WO file is the master source of truth.
- OR-009 -- One WO equals one failure; cancelled WOs are ignored.
- OR-010 -- Only Fault Attribution drives RAMS inclusion.
- OR-011 -- Empty Fault Attribution defaults to Under Investigation at calculation time.
- OR-012 -- Two-lens model: Operational and RAMS.

## Decision

### D-1 -- Three transactional file families, one analytical view

FleetNerve shall ingest WO, FRACAS, and WO Attribution as separate transactional file families.

Each file family shall be stored independently according to ADR-002.

No uploaded file shall rewrite another uploaded file.

There shall be no "merged on commit" step.

The analytical layer shall join the transactional families by `WONUM` at query time to produce a unified analytical view per WO.

The join model is:

- WO is the base record.
- FRACAS joins to WO by FRACAS linkage fields such as `ORIGRECORDID`, resolved to `WONUM`.
- WO Attribution joins to WO by `WONUM`.

FRACAS may contain one-to-many rows per WO. Spare-part-level fields remain FRACAS-owned and must not overwrite WO-level fields.

### D-2 -- WO is canonical for shared fields

For fields appearing in more than one transactional file family, WO is the canonical calculation source unless the field is explicitly owned by another family.

The source-priority matrix is:

| Field group | Canonical source |
|---|---|
| Identity (`WONUM`) | WO |
| Asset linkage | WO |
| Location | WO |
| Classification | WO |
| Status and work type | WO |
| Priority | WO |
| Planned dates | WO |
| Actual dates, including start and finish | WO |
| Crew (`PERSONGROUP`, `OWNERGROUP`) | WO |
| Operational impact (`CCOPSAFFECTED`, `CCAVAILABILITY`, `CCRELIABILITY`, `CCTRDELAY`) | WO |
| Warranty flag (`CCWORKUNDERWARRANTY`) | WO |
| Spare parts (`ITEMNUM`, `ITEMDESC`, `ITEMQTY`) | FRACAS |
| Labour hours (`TOTAL_REGULARHRS`) | FRACAS |
| Linkage WO-to-FRACAS (`ORIGRECORDID`) | FRACAS |
| Fault Attribution | WO Attribution |
| Attribution Status | WO Attribution |
| FRB metadata | WO Attribution, stored but not used for v0 RAMS inclusion |

When the same field appears in two or more file families for the same `WONUM` with different values:

1. The canonical value shall be used for all calculations.
2. The non-canonical value shall be preserved in its source file storage.
3. A conflict diagnostic shall be recorded.
4. Last-upload-wins behaviour is explicitly rejected.

### D-3 -- Two-lens calculation routing

Per OR-012, every aggregation function shall declare its analytical lens.

Supported lenses are:

- `operational`
- `rams`

The lens shall be an explicit parameter on analytics function signatures.

The Operational lens includes all non-cancelled CM WOs.

The Operational lens is used by:

- Failure Analysis
- Reliability Monitor
- Reliability Monitor Operational Health Score
- Train Delays
- FRACAS module

The RAMS lens applies a strict Fault Attribution allow-list.

The initial RAMS allow-list is:

- `1. BACS`
- `2. CAMCO`

The RAMS lens is used by:

- MTBF
- MTTR
- Availability
- Failure Rate lambda

New Fault Attribution values are default-denied. They do not enter RAMS-lens calculations unless explicitly added to the active RAMS allow-list.

Every RAMS-lens output shall surface the excluded count in plain English.

### D-4 -- Configuration tables, not hardcoded sets

RAMS allow-list values and cancellation statuses shall be stored in configuration tables, not hardcoded in calculation logic.

The RAMS allow-list table shall include:

- `rule_id`
- `attribution_value`
- `allow_list_version`
- `added_by`
- `added_at`
- `active`

Seed active values:

- `1. BACS`
- `2. CAMCO`

`rams_allow_list_version` shall be a monotonic version identifier that changes whenever a value is added, removed, activated, or deactivated.

The cancellation set table shall include:

- `rule_id`
- `status_value`
- `cancellation_set_version`
- `added_by`
- `added_at`
- `active`

Seed active values:

- `CAN`
- `CANCEL`
- `CANCELLED`

`cancellation_set_version` shall be a monotonic version identifier that changes whenever a status value is added, removed, activated, or deactivated.

For the initial implementation, these values may be seeded by migration or deployment script. Admin UI editing is deferred to a later admin story.

This pattern should mirror the Reliability Monitor `rm_thresholds` configuration approach described in the Reliability Monitor handover section 6.6.

### D-5 -- System Mapping is versioned reference data

Per OR-001, System Mapping is the canonical system-grouping mechanism.

System Mapping maps:

> `PERSONGROUP` + `OWNERGROUP` -> System

System Mapping shall be implemented as a versioned reference data type.

It joins the reference-data family alongside:

- Asset Hierarchy
- PM Schedule
- Job Plans
- Person Groups
- System Mapping

Failure Codes are not part of active v0 scope unless a separate accepted story reintroduces them.

System Mapping shall be applied at query time, not ingest time.

If a `(PERSONGROUP, OWNERGROUP)` pair cannot be resolved, the WO shall be assigned to the system bucket:

> `UNMAPPED`

Unmapped pairs shall be surfaced as diagnostics.

Every metric trace shall record the `system_mapping_version` used in the calculation.

### D-6 -- WO Attribution upload scope

WO Attribution files may be either:

- fleet-wide, or
- system-scoped.

FleetNerve shall detect upload scope during ingestion.

The system shall track Attribution coverage by system and period.

If a WO Attribution file covers only one system, the upload shall not be treated as fleet-wide.

If Attribution coverage is incomplete, the UI and Data Quality surfaces shall not imply that the full dataset has Attribution coverage.

Dataset readiness shall be able to show which systems and periods have Attribution coverage.

The purpose of this decision is to support real FRB working practice, where per-system attribution exports may be produced from per-system FRB meetings, while still allowing a fleet-wide file when available.

### D-7 -- Trace contract additions

ADR-005 extends the trace contract for source priority, System Mapping, cancellation configuration, and analytical lens routing.

Existing trace fields are not removed:

- `trace_id`
- `schema_version`
- `formula_version`
- `dataset_version`
- `ingestion_timestamp`
- `upload_id`
- `calc_id`
- `metric_name`
- `calc_timestamp`
- `scope_filter_state`
- `calc_inputs_hash`
- `calc_outputs_hash`
- `audit_chain_id`
- `source_priority_policy_version`

New mandatory trace fields for every metric are:

- `analytical_lens`
- `lens_inclusion_rule`
- `filter_state`
- `input_wonum_count`
- `filtered_wonum_count`
- `system_mapping_version`
- `cancellation_set_version`

For RAMS-lens metrics only, the trace shall also include:

- `rams_allow_list`
- `rams_allow_list_version`
- `excluded_wonum_count`
- `excluded_attribution_breakdown`

For the Operational lens, `filtered_wonum_count` equals `input_wonum_count` after cancellation and normal filters are applied, because Fault Attribution does not exclude records under the Operational lens.

For the RAMS lens, `excluded_wonum_count` equals the number of WOs excluded by the active Fault Attribution allow-list after normal filters and cancellation rules are applied.

The first formula version that emits these fields shall be:

> `formula-v2`

Older traces using `formula-v1` remain reproducible under ADR-001.

### D-8 -- Schema version impact

Adding WO Attribution as a canonical entity is a schema change under ADR-004.

ADR-005 therefore requires a `schema_version` bump when WO Attribution support lands.

Existing v1 datasets remain readable.

Attribution is additive:

- Existing datasets without WO Attribution remain valid.
- Calculations requiring Attribution shall show a clear "Attribution not loaded" state until Attribution data is available.
- Old traces with `formula_version = formula-v1` remain reproducible under ADR-001 replay-by-version behaviour.

### D-9 -- Conflict diagnostic surfacing

FleetNerve shall record source conflicts in an ingestion conflict store.

The proposed store is:

> `ingestion_conflicts`

Conflict records shall include enough information to support audit and data-quality review, including:

- dataset or upload identifier
- file family
- `WONUM`
- field name
- canonical source
- canonical value
- conflicting source
- conflicting value
- conflict timestamp
- materiality flag

A conflict is material if it affects a field used by a v0 calculation, filter, lens decision, grouping, or trace.

Material field groups include:

- `WONUM`
- asset linkage
- location
- status
- work type
- priority
- planned dates
- actual dates
- `PERSONGROUP`
- `OWNERGROUP`
- `CCOPSAFFECTED`
- `CCAVAILABILITY`
- `CCRELIABILITY`
- `CCTRDELAY`
- `CCWORKUNDERWARRANTY`
- Fault Attribution
- Attribution Status where used for display or readiness

Material conflicts shall be surfaced during upload validation or preview.

All conflicts shall be visible through the Data Quality dashboard or equivalent data-quality surface.

Conflict records shall be retained unless a future retention ADR defines a deletion policy.

## Consequences

### Positive consequences

- WO remains the stable master record for shared operational fields.
- FRACAS and WO Attribution can be added without corrupting or rewriting WO data.
- Calculations become more defensible because source priority is explicit.
- Operational and RAMS metrics are separated cleanly by lens.
- RAMS exclusions are visible and auditable.
- Fault Attribution values are preserved exactly as uploaded.
- Empty Attribution is handled at calculation time, not by mutating raw data.
- System Mapping becomes a governed reference entity instead of scattered logic.
- Per-system WO Attribution uploads are supported without forcing manual fleet-wide merges.
- Formula replay remains possible through versioned traces.

### Negative consequences

- Query-time joins are more complex than a pre-merged table.
- Analytics functions must carry explicit lens handling.
- Trace payloads become larger.
- Data Quality must handle and display conflict diagnostics.
- Attribution coverage tracking adds implementation work.
- Configuration tables add governance responsibilities even before admin UI editing exists.

### Neutral consequences

- ADR-001 remains responsible for recompute and caching.
- ADR-002 remains responsible for Parquet partitioning.
- ADR-003 remains responsible for governed query access.
- ADR-004 remains responsible for schema versioning.
- This ADR does not define story-level implementation tasks; those belong to EP-RAMS-001 and related backlog items.

## Alternatives Considered

### Option 1 -- WO-only canonical model

Only the WO file would drive analytics, and overlapping FRACAS or Attribution data would be ignored or handled manually.

Rejected because FleetNerve needs FRACAS spare-part data and WO Attribution for RAMS-lens inclusion.

### Option 2 -- Last-upload-wins merged record

Each new upload would overwrite shared fields in a merged table.

Rejected because it is not auditable. It hides which file supplied the final value and makes results dependent on upload order.

### Option 3 -- Unified WO Record on Read

Transactional file families are stored separately and joined at query time using strict source-priority rules.

Accepted because it preserves raw evidence, supports traceability, avoids silent overwrites, and keeps future file families extensible.

### Option 4 -- Physical merged canonical record on commit

Uploads would create a physical merged canonical WO table at commit time.

Rejected for now because it introduces merge-time complexity and risks prematurely freezing interpretation decisions that should remain traceable and query-governed.

### Option 5 -- Separate module-specific pipelines

Each module would interpret WO, FRACAS, and Attribution independently.

Rejected because it would create inconsistent business rules across modules and make OR-### compliance difficult to test.

## Related ADRs

- ADR-001 -- Recompute and Caching Strategy
  ADR-005 relies on ADR-001 for dataset-version-based recompute and replay-by-version trace behaviour.

- ADR-002 -- Parquet Partitioning Strategy
  ADR-005 relies on ADR-002 for physical storage of transactional file families.

- ADR-003 -- Query Governance
  ADR-005 relies on ADR-003 for governed query access and the rule that analytical SQL is centralised.

- ADR-004 -- Schema Versioning Mechanism
  ADR-005 relies on ADR-004 for schema version bump behaviour when WO Attribution lands.

## Related Operating Rules

ADR-005 implements or depends on:

- OR-001 -- System Mapping is canonical for system grouping.
- OR-002 -- WO file is the master source of truth.
- OR-009 -- One WO equals one failure; cancelled WOs are ignored.
- OR-010 -- Only Fault Attribution drives RAMS inclusion.
- OR-011 -- Empty Fault Attribution defaults to Under Investigation at calculation time.
- OR-012 -- Two-lens model: Operational and RAMS.

ADR-005 does not override any Operating Rule. If a future implementation issue appears to conflict with an Operating Rule, it must be escalated to the PO as a spec-gap issue.

## Implementation Notes

Implementation detail is deferred to EP-RAMS-001 stories and related backlog items.

Expected implementation areas include:

- WO Attribution canonical entity and ingestion path.
- RAMS allow-list configuration table.
- Cancellation-set configuration table.
- Query-time empty Attribution defaulting.
- Lens parameter on analytics functions.
- Operational and RAMS lens query paths.
- Trace contract migration to `formula-v2`.
- UI excluded-count display for RAMS-lens metrics.
- System Mapping reference-data entity.
- Attribution coverage tracking by system and period.
- Conflict diagnostics store and Data Quality surfacing.

Feature delivery should be sequenced through sub-PRs behind a disabled feature flag, followed by a final activation PR after integrated QA.

The feature flag shall be turned on only when stories S1 through S5 of EP-RAMS-001 pass QA together. This gives the practical safety of staged review while preserving the product-level contract change as a controlled activation.

## Open Questions

### OQ-1 -- WO Attribution file format integrity

Resolved.

ADR-005 designs for a conformant WO Attribution file, not for the broken sample previously observed.

A conformant WO Attribution file shall have:

- UTF-8 CSV encoding.
- One header row.
- No embedded newlines in headers.
- Stable `WONUM` column.
- One logical row per WO attribution record.
- Dates in `YYYY-MM-DD` format where dates are provided.
- No column-data misalignment.
- Fault Attribution values preserved verbatim at ingest.

The PO-owned FRB export template must be corrected to meet this contract.

### OQ-2 -- Failure Codes reference data scope

Resolved.

Failure Codes ingestion is deferred from active v0 scope.

The reference-data framework may support Failure Codes later, but no v0 effort should be spent ingesting Failure Codes unless a separate accepted story reintroduces it.

### OQ-3 -- Allow-list edit UI in v0 vs post-v0

Resolved.

The allow-list and cancellation-set tables ship now with seeded values.

Admin UI editing is deferred to post-v0 or a later admin story.

### OQ-4 -- OR-006 line filter fix in DEF-002

Resolved.

DEF-002 may patch the existing Operational query path.

This does not conflict with the eventual lens-aware refactor in EP-RAMS-001.

EP-RAMS-001 must preserve OR-006 line-filter behaviour in both lens paths where line filtering applies.

---

## Document Control

| Version | Date | Author | Changes |
|---|---|---|---|
| 0.1 (proposed) | 2026-05-04 | Architect (R1) | Initial draft per TD-001 ratification and ADR-005 main brief. Approved by Engineering Lead 2026-05-04. Activation PR pattern (sub-PRs behind disabled feature flag + final activation PR after S1-S5 pass QA together) ratified by Architect, accepted by PM. |
