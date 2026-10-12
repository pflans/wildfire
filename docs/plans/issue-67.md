# Regenerate 3/4: bulk regenerate and re-sync option
status: draft
audit: not-required (frontend only; no change to report generation, rendering, grounding, or the validation layer. The existing `resync` path in `generation.py` is used as is)
issue: #67 (epic #18)

## Open questions (defaults taken; confirm on the PR)
- **Q1. Default state of "Sync source data from ArcGIS first".** The UX README says it is ticked by default when the report is stale, but the API has no stale flag yet (README "Gaps" 1), and question 2 of the stakeholder list is still open. **Default:** unticked, except on the detail page when `source_synced_at` is null (the property was never synced, so a regeneration without re-sync fails with "No synced ArcGIS feature ... regenerate with resync=true"). Bulk: always unticked.
- **Q2. List row actions ("Retry", "Generate").** The README flow 4 shows the dialog opening from a list row too. **Default:** out of scope. Row actions stay one-click with the server default (`resync: false`); a user who wants re-sync opens the report or selects the row and uses bulk regenerate. This keeps the PR small and avoids overlapping #66 (retry).

## Goal
Task 1 of the issue (bulk regenerate from the list selection) is already on main: `SelectionBar` has Regenerate with a confirm step and `ReportsListPage.regenerateSelected()` posts `POST /api/v1/reports/regenerate`. This change adds the missing part: an option to re-sync the property's source data from ArcGIS before regenerating, for a single report (detail page) and for a selection (list). The backend already accepts `resync` on both endpoints and reports unsupported cases, so only the frontend changes.

## Out of scope
- Any backend change. Verified not needed:
  - `POST /api/v1/reports/{id}/regenerate` takes `{resync}` (`RegenerateSchema`); a re-sync request for an Eagle Cove report (objectid < 0) or a non-default profile is a 409 with a readable message (`db._enqueue_regeneration` raises `_SkipReport`, a `ConflictError`, handled by `_conflict`).
  - `POST /api/v1/reports/regenerate` takes `{report_ids, resync}` and lists those reports under `skipped` with `reason: "resync_unsupported"`; other reports in the same call are still queued.
  - The worker adds a `resync` progress stage and makes the job 4 steps instead of 3 (`generation.regenerate_report`), which `JobBanner` already shows from the job's progress.
- List row actions (Q2), the failed-banner "Retry" on the detail page and retry semantics (#66), and "Save and regenerate" in the editor: they keep `resync: false`.
- Stale flag and "Recommended because N reports are stale" text (no API field yet).
- The paid-services cost line from wireframe 04.
- Batch-level regenerate (`/batches/{id}/regenerate`) and the batch progress page.
- Disabling the bulk checkbox per profile: the selection holds only ids, so the list cannot know profiles for off-page rows. The server's `resync_unsupported` skip covers it.

## Design

### Detail page: regenerate dialog (wireframe 04, single-report subset)
- The header "Regenerate" button no longer posts at once. It opens a modal with the same markup as the existing archive dialog (`scrim` > `modal` with `role="dialog"`, `aria-modal`, `aria-labelledby`, Escape and scrim click close it, `modal-foot` with Cancel and a primary Regenerate).
- Title: "Regenerate this report?". Body:
  - `<label className="check">` with a checkbox "Sync source data from ArcGIS first" and a `field-help` line "Fetches the latest attributes for this property before generating." Initial state from Q1.
  - Re-sync availability: shown and enabled only when `report.profile === "default"` and `report.objectid >= 0` (the same rule as `db._enqueue_regeneration`). Otherwise the checkbox is not rendered and a `field-help` line says "Re-sync is not available for this report's profile." No request can then carry `resync: true` for an unsupported report from this page.
  - When `report.override_count > 0`: "N edit(s) are kept and applied on top of the new data." (wording from the wireframe, using the existing `tag override`).
- Confirm closes the dialog and calls the existing `regenerate` path with `{ resync }`. Errors (409 etc.) keep showing in the existing notice banner, so the server message for an unsupported re-sync is shown as is.
- The failed banner's "Retry" keeps calling the regenerate path directly with `resync: false` (unchanged behaviour, #66 owns retry). Implementation: `regenerate(resync = false)`.
- Rejected: a reusable `RegenerateDialog` component shared with the list. The list uses the inline confirm bar, not a modal, and a shared component would cost more lines than it saves at this size. Revisit if row actions get the dialog (Q2).

### List: re-sync in the bulk confirm step
- `SelectionBar`: while `confirming`, render a `<label className="check">` checkbox "Sync source data first" between the question and Confirm. Its state lives in `SelectionBar`, resets to unticked each time the confirm step opens, and is passed out: `onRegenerate: (resync: boolean) => void`.
- `ReportsListPage.regenerateSelected(resync)` posts `{ report_ids, resync }`. The rest (removing enqueued ids from the selection, keeping skipped ones, reload) is unchanged.
- Result message: keep the current format (`Queued N reports. Skipped M (reason: n, ...).`, existing tests depend on it). When any skip has `reason === "resync_unsupported"`, append: " Re-sync works only for default-profile reports; regenerate those without re-sync." Because skipped ids stay selected, the user can untick and confirm again for just those.
- No new skip labels for other reasons; `batch_sync_active` already renders as "batch sync active: n" via the generic `replaceAll("_", " ")`.

### Line budget
Roughly: detail page +60, `SelectionBar` +15, list page +10, tests +130, plan file. Well under 500. No CSS changes expected (`check`, `field-help`, `modal`, `scrim` exist in `design-system.css`).

## Steps
1. Bulk re-sync option — files: frontend/src/pages/reports/SelectionBar.tsx, frontend/src/pages/reports/ReportsListPage.tsx, frontend/src/pages/reports/ReportsListPage.test.tsx
2. Detail page regenerate dialog — files: frontend/src/pages/report/ReportDetailPage.tsx, frontend/src/pages/report/ReportDetailPage.test.tsx

Steps 1 and 2 touch disjoint files and can run in parallel.

3. Screenshots for the PR (after both steps): before and after of (a) the list selection bar in its confirm state, (b) the detail page with the regenerate dialog open (after only; before is the header with the Regenerate button), (c) the dialog for a non-default-profile report. Upload to `pr-screenshots` under `pr-<number>/` and embed under `## Screenshots`, following CLAUDE.md.

## Done criteria
List (`ReportsListPage.test.tsx`):
- [ ] Selecting rows, clicking Regenerate shows "Regenerate N reports?" and an unticked checkbox named "Sync source data first"; Confirm posts `{report_ids: [...], resync: false}` (existing test still passes unchanged or with only the checkbox assertion added).
- [ ] Ticking the checkbox and confirming posts `{report_ids: [...], resync: true}`.
- [ ] Cancelling and reopening the confirm step shows the checkbox unticked again.
- [ ] A response with a `resync_unsupported` skip shows "Skipped 1 (resync unsupported: 1)." followed by "Re-sync works only for default-profile reports; regenerate those without re-sync.", and the skipped id stays selected.
- [ ] A response without `resync_unsupported` skips does not show that hint.

Detail page (`ReportDetailPage.test.tsx`):
- [ ] Clicking the header "Regenerate" opens a dialog titled "Regenerate this report?" and makes no POST.
- [ ] Cancel and Escape close the dialog without a POST.
- [ ] For a default-profile report with `source_synced_at` set, the checkbox "Sync source data from ArcGIS first" is unticked; confirming posts `{resync: false}`; ticking it and confirming posts `{resync: true}`; the job banner then shows as today.
- [ ] For a default-profile report with `source_synced_at: null`, the checkbox starts ticked.
- [ ] For `profile: "eagle_cove"` (or `objectid < 0`), no checkbox is rendered, the "not available" text is shown, and confirming posts `{resync: false}`.
- [ ] With `override_count: 3` the dialog says 3 edits are kept; with 0 it does not mention edits.
- [ ] A 409 from the regenerate POST shows the API message in the notice banner (existing test adapted to go through the dialog).
- [ ] The failed banner's "Retry" posts `{resync: false}` directly, without the dialog.

General:
- [ ] `ReportEditPage` and `BatchProgressPage` regenerate calls are unchanged (their tests pass untouched).
- [ ] `npm test`, `npm run lint`, `npm run format:check`, `npm run typecheck`, `npm run check:api` pass; Python test suite passes (no backend change, so no new Python tests).
- [ ] No grounding thresholds loosened (none touched).
- [ ] PR is at most 500 changed lines and has before/after screenshots under `## Screenshots`.

## Risks
- Existing detail tests click "Regenerate" and expect an immediate POST; they must go through the dialog now. Two buttons named "Regenerate" (header and dialog) can confuse queries: tests should scope with `within(screen.getByRole("dialog"))`.
- The client-side re-sync rule (default profile, objectid >= 0) duplicates `db._enqueue_regeneration`. If the server rule changes, the dialog can hide a valid option or offer an invalid one; the server still returns a 409 with a message, so the failure is visible, not silent.
- Re-sync calls ArcGIS per report. A large bulk selection with re-sync makes many single-feature requests; this is existing backend behaviour, but the option makes it easy to trigger. The worker processes jobs one at a time, so load is bounded.
- Q1 default (ticked when never synced) changes nothing for synced reports; if stakeholders choose "always ticked", only the initial state changes.
