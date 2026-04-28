# EP-02 / EP-03 Admin Upload UI

## Summary

Builds the V0 Admin upload experience in SvelteKit:

- Admin navigation routes for Upload Data, Reference Data, Users, Audit, and Settings.
- Upload Data wizard with file selection, backend preview, column mapping, validation preview, commit, and multi-phase progress.
- Reference Data upload flow for Asset Hierarchy and Failure Codes with the same 3-step mapping wizard.
- Recent activity strip wired to the Admin activity endpoint.
- Role guard, View-As write disablement, route-transition skeletons, async error states, and success toasts.

## Architect Plan

### Decisions Honoured

- SvelteKit is the confirmed V0 frontend stack per reconciliation log v1.6, ratified by Product Owner on 2026-04-27.
- `upload_id` is used as the canonical polling key for `GET /api/ingest/status/{upload_id}`.
- `raw_id` remains scoped to the file lifecycle only: it is returned by `/api/ingest/preview`, carried through transient wizard state, and sent to `/api/ingest/commit`.
- Upload wizard state is local component state because it is transient and session-scoped to one upload run.
- No frontend business calculations were added; backend preview, mapping, commit, status, and activity responses drive the UI.
- Commit progress uses the Module N.6 phases: uploading, validating, ingesting, recomputing analytics.
- View-As mode disables upload/write actions and shows the required tooltip text.

### Deviations

- None on the upload logic.
- Stack note: SvelteKit confirmed as the V0 stack per reconciliation log v1.6 (2026-04-27). No deviation from build intent.

## ACs Passing

- Story 1 / AC1: `/upload` routes to Upload Data as the primary Admin landing.
- Story 1 / AC2: `/admin/reference-data`, `/admin/users`, `/admin/audit`, and `/admin/settings` are routable.
- Story 1 / AC3: unbuilt Admin modules render skeleton placeholders instead of broken routes.
- Story 1 / AC4: `/admin/*` routes are guarded for Admin role and render permission denied for non-Admin.

- Story 2 / AC1: Upload Data Step 1 supports drag-drop and click-to-browse CSV selection.
- Story 2 / AC2: file requirements show CSV only and max 100 MB.
- Story 2 / AC3: selected file displays filename, size, and detected type guess.
- Story 2 / AC4: dataset type can be overridden by dropdown.
- Story 2 / AC5: WO and FRACAS behaviour notices render from selected type.
- Story 2 / AC6: “Next - review mapping” is enabled only after file and type confirmation.

- Story 3 / AC1: validation preview shows accepted, rejected, and warning counts.
- Story 3 / AC2: WO replace uploads show previous/new/net comparison panel.
- Story 3 / AC3: FRACAS append uploads show new/updated/unchanged copy.
- Story 3 / AC4: rejected rows table is expandable.
- Story 3 / AC5: warning rows table is expandable.
- Story 3 / AC6: backend 400 rejection-rate block hides Commit upload and leaves Cancel available.
- Story 3 / AC7: commit uses multi-phase progress: uploading, validating, ingesting, recomputing analytics.
- Story 3 / AC8: success toast reports committed row count and analytics update duration.
- Story 3 / AC9: HTTP 415, 400, 422, 429, and 404 status polling errors surface user-facing messages.

- Story 4 / AC1: column mapping uses detected columns from `/api/ingest/preview`.
- Story 4 / AC2: mapping dropdowns target canonical FleetNerve fields or Ignore.
- Story 4 / AC3: backend `detected_mapping` pre-populates mapping suggestions.
- Story 4 / AC4: confidence indicators render green, amber, or red based on mapping state.
- Story 4 / AC5: “Next - validate” is disabled while required fields remain unmapped.
- Story 4 / AC6: Back returns to Step 1 without losing file selection, preview, mapping, or `raw_id`.

- Story 5 / AC1: `/admin/reference-data` supports Asset Hierarchy and Failure Codes uploads only.
- Story 5 / AC2: reference uploads use the full 3-step wizard, including the reused column mapping step.
- Story 5 / AC3: reference uploads use the same validation preview pattern as Upload Data.
- Story 5 / AC4: current reference data status cards show last uploaded date, row count, and version when available.
- Story 5 / AC5: reference validation preview shows versioned replace copy: “This will create version X. Previous version retained. Last 5 versions kept.”

- Story 6 / AC1: recent activity strip loads from `GET /api/admin/recent-activity?limit=6`.
- Story 6 / AC2: strip renders no more than 6 newest-first events.
- Story 6 / AC3: rows render coloured dot, description, actor role, and relative timestamp.
- Story 6 / AC4: dot colours are limited to green, blue, and red.
- Story 6 / AC5: each row links to audit filtered to that event.
- Story 6 / AC6: “Full audit log ->” links to `/admin/audit`.
- Story 6 / AC7: empty response renders “No recent activity.”

## Verification

- `npm run check` passes.
