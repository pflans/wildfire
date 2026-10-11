# Frontend: reports list and dashboard
status: draft
audit: not-required (no report generation, numeric grounding, template, or diff-validation change; the list only reads summaries and enqueues existing regeneration jobs)
issue: #15 (epic #22, milestone "Report Management App")

## Open questions (defaults taken)
- **Q1. Stale.** The wireframe has a Stale scorecard, badge, and sub-line. The API has no stale flag (docs/ux/README.md, gap 1). `features.synced_at` cannot be used instead: every sync rewrites it, even when nothing changed, so every report would show as stale after a sync. **Default:** no Stale scorecard, badge, or filter in this issue. Follow-up: add a `source_changed_at` column that sync sets only when the attributes change, then derive `stale`. The scorecard row has four cards (All, Ready, Failed, In progress) and the layout leaves room for a fifth.
- **Q2. Failed-row error.** The list summary has no error field (gap 5). **Default:** add one nullable field, `last_error`, to the report summary. It is the `error` of the report's latest failed job, and is filled only when `status = 'failed'`. We do not embed `active_job` or `last_failed_job`, so the "Step 3 of 4" sub-line for generating rows is out of scope.
- **Q3. Summary counts.** No counts endpoint exists (gap 2). **Default:** add `GET /api/v1/reports/counts`. It takes the same filters as the list and returns counts per status, counts per risk rating, the total, and the average score (see Design). Each breakdown ignores its own dimension's filter, as in Google Analytics: clicking "Failed" does not set the other scorecards to 0.
- **Q4. Generations-per-day chart.** This needs an activity endpoint (gap 7). **Default:** out of scope. The overview card shows only the scorecards and the risk-rating breakdown, which the counts endpoint supports.
- **Q5. Bulk actions.** The backend has bulk regenerate (`POST /api/v1/reports/regenerate`, max 1000 ids). It has no bulk export by report ids, no "move to batch", and no bulk archive. **Default:** the selection bar shows only **Regenerate**. Export zip, Move to batch, and Archive are not rendered (hidden, not disabled), and the plan names them as follow-ups. The header buttons "Sync from ArcGIS" and "Regenerate batch" belong to #18 (regenerate dialog, batch progress) and are not rendered here.
- **Q6. Regenerate confirmation.** #18 owns the full regenerate dialog. **Default:** an inline confirm step in the selection bar ("Regenerate N reports?" with Confirm and Cancel, `resync: false`). #18 replaces it with its dialog.
- **Q7. "Select all N matching".** The list allows at most 100 items per page. **Default:** the frontend collects the ids by paging the list (`per_page=100`, `sort=id`), at most 10 requests, and only when `total <= 1000` (the bulk limit). Above 1000 the action is disabled, with the hint "Narrow the filter to 1,000 reports or fewer". No backend ids endpoint.
- **Q8. Selection lifetime.** **Default:** the selection survives page, sort, and page-size changes. Changing any filter (q, status, batch, risk, score, archived) clears it, so the user never acts on rows they cannot see under the current filter.
- **Q9. Batch picker scope.** The wireframe puts the batch picker in the top bar and has it scope every page. Only the reports list exists now. **Default:** the picker lives in `AppShell`. It reads `batch` from the URL on `/reports`. Choosing a batch navigates to `/reports?batch=<id>`, keeps the other list params when already on `/reports`, and resets `page`. It lists the first 100 batches (`GET /batches?per_page=100&sort=-created_at`); paging beyond that is out of scope.
- **Q10. "Has edits" filter and sort on ParcelID/BuildingID.** **Default:** "Has edits" is out of scope (gap 6; needs `has_overrides`). The "N edits" tag on the address cell is shown, because `override_count` already exists. Add `parcel_id` and `building_id` to the sortable fields (two dict entries). Risk rating stays unsortable, since alphabetical order is meaningless for it.

## Goal
Replace the Reports placeholder with the reports list and dashboard from wireframe `docs/ux/wireframes/01-reports-list.html`:
- scorecards that double as status filters, and a risk-rating breakdown;
- a filter toolbar and a server-paged, sortable table (address, ParcelID, BuildingID, risk rating, score, status with the failure error, last generated);
- bulk selection that works across pages and wires to bulk regenerate;
- every filter, sort, and page stored in the query string (`/reports?status=failed&batch=3&sort=-generated_at&page=2`).

The backend gets two small additions: `last_error` on report summaries, and `GET /api/v1/reports/counts`. A seed script provides a few hundred realistic reports for development and the PR screenshots.

## Out of scope
- Stale status, scorecard, filter, and banner (Q1). Generations-per-day chart and its date range (Q4).
- "Has edits" filter (Q10). Filtering by "Not rated" (the API's `risk_rate` filter cannot match null; that bar is not clickable).
- Bulk export zip, move to batch, bulk archive. The header's Sync from ArcGIS and Regenerate batch (Q5, #18). Per-row overflow menu (wireframe's "more" button on ready rows).
- Generating-row progress sub-line ("Step 3 of 4"), active-job embedding (Q2).
- The report detail page (#16, PR #48). Address links go to `/reports/:id`, which shows Not Found until #48 merges.
- Auth and permission-based hiding of actions (#12).
- Batch picker paging beyond 100 batches (Q9).

## Design

### Backend (small, additive)

**1. `last_error` on report summaries.** This is `db.py`, `_REPORTS_QUERY`. Add this column:
```
CASE WHEN a.status = 'failed' THEN
  (SELECT error FROM jobs j WHERE j.report_id = a.id AND j.status = 'failed' ORDER BY j.id DESC LIMIT 1)
END AS last_error
```
Add `last_error = ma.fields.String(allow_none=True, ...)` to `ReportSummarySchema` in `api/reports.py`. Because `ReportDetailSchema` subclasses it, the detail response gains the field too, which is harmless. The subquery runs only for failed rows. We add no index or migration: there are tens of failed rows and the jobs tables are small. A Risk below covers this.

**2. Sort fields.** Add `"parcel_id"` and `"building_id"` to `db.REPORT_SORT_COLUMNS`.

**3. Shared filter builder.** Extract the WHERE-building in `db.list_reports_page` into `_report_filters(q, statuses, batch_id, risk_rate, total_score_min, total_score_max, generated_from, generated_to) -> (clause, params)`. This is a pure refactor, and the existing list tests guard it.

**4. `db.count_reports(db_path, **same filters)`.** Three aggregate queries run over `_REPORTS_QUERY` in one connection, inside one `BEGIN` snapshot (like `get_batch_progress`):
- `statuses`: `GROUP BY status` with the `status` filter left out (all statuses, archived included). Every status key is present, with 0 if there are none.
- `risk_rates`: `GROUP BY risk_rate`, with every filter applied except `risk_rate`. Values are grouped case-insensitively (`lower()`) and returned with the most common original casing, plus one `null` bucket for "Not rated". If grouping by raw value is simpler and the data is consistent, that is fine; the test asserts the case-insensitive merge.
- `total` and `avg_total_score`: `COUNT(*)` and `AVG(total_score)` with every filter applied. This is the table's own aggregate for the totals row.

**5. `GET /api/v1/reports/counts`** (`operationId: countReports`) in `api/reports.py`, placed directly after `list_reports`.
- Args: `ReportCountsArgsSchema`, which is `ReportListArgsSchema` without page, per_page, and sort. Build it as a plain `ma.Schema` with the same filter fields and validators. Factor the shared fields and validators into a mixin so the two schemas cannot drift.
- Response `ReportCountsSchema`: `{total: int, avg_total_score: float|null, statuses: {status: int}, risk_rates: [{risk_rate: str|null, count: int}]}`.
- `Cache-Control: no-store`, like `getJob`, because the page polls it.
- Route ordering: `/counts` cannot clash with `/<int:report_id>` (int converter), but a test pins this.

Run `npm run gen:api` to regenerate `frontend/openapi.json` and `frontend/src/api/schema.d.ts`.

### Frontend

New files (no overlap with PR #48):
```
src/lib/format.ts                    statusLabel, formatDateTime, addressOf, riskClass, formatScore
src/pages/reports/listParams.ts      URL <-> state <-> API query (pure)
src/pages/reports/ReportsListPage.tsx  container: reads URL, fetches list + counts, polling, selection
src/pages/reports/Scorecards.tsx
src/pages/reports/RiskBreakdown.tsx
src/pages/reports/FilterBar.tsx      chips: Status, Risk rating menu, Score popover, Show archived, Clear
src/pages/reports/ReportsTable.tsx   header checkbox, sortable headers, rows, totals row, skeleton
src/pages/reports/SelectionBar.tsx   count, Select all N matching, Regenerate (inline confirm), clear
src/pages/reports/Pager.tsx
src/pages/reports/useSelection.ts
src/layout/BatchPicker.tsx
src/pages/reports/*.test.tsx, src/pages/reports/listParams.test.ts, src/lib/format.test.ts
```
Edits to existing files:
- `src/routes.tsx` changes one import and the `reports` route element to `<ReportsListPage />`.
- `src/layout/AppShell.tsx` swaps the static `.scope` for `<BatchPicker />` and adds search sync and debounce.
- `src/styles/app.css`: append a `/* Reports list (wireframe 01) */` block at the end of the file (`.hbar`, `.overview-body`, the score popover, and the `.err` line clamp).
- `src/App.test.tsx`: the "API status" tests render `<ApiStatus />` directly instead of through `/reports`.
- Leave `src/pages/pages.tsx` untouched. PR #48 edits the lines right after `ReportsPage`. The old placeholder `ReportsPage` becomes unused. Delete it, and `ApiStatus` if it is no longer used anywhere, in whichever of #15 and #48 merges second.

`format.ts`: PR #48 has the same helpers in `src/pages/report/format.ts`. We do not import unmerged code. `src/lib/format.ts` keeps the same signatures (`statusLabel`, `formatDateTime`, `addressOf`) so the PR that merges second can point its imports at `src/lib/format.ts` and delete the duplicate. `addressOf` strips the `"COUNTY|"` prefix of `UTAddPtID`. The list's `address` is the raw `UTAddPtID`.

**URL state (`listParams.ts`).** These are the query params, with their API mapping:

| URL | API | Notes |
|---|---|---|
| `q` | `q` | trimmed; empty means absent |
| `status` | `status` | comma list of known statuses; unknown values dropped |
| `archived=1` | adds `archived` to `status`; when `status` is absent, sends all six statuses | "Show archived" chip |
| `batch` | `batch_id` | positive int |
| `risk` | `risk_rate` | |
| `score_min`, `score_max` | `total_score_min`, `total_score_max` | numbers; swapped if min > max |
| `sort` | `sort` | one field, `-` prefix; default `-generated_at`; unknown field means default |
| `page` | `page` | default 1 |
| `per_page` | `per_page` | 25, 50, or 100; default 50 |

Default values are omitted from the URL. Any filter change resets `page` and clears the selection. Filter and sort changes push a history entry. Debounced search typing uses `replace`. Counts get the same filters without `status`, `archived`, sort, or paging. The server applies the "ignore own dimension" rule.

**Data flow.** `ReportsListPage` fetches the list and counts in parallel through the typed client whenever the API query changes. An `AbortController` cancels stale requests, so fast typing never shows out-of-order results. The previous page's rows stay visible while the next page loads, with a thin progress bar, so paging does not flash skeletons. Skeleton rows (`.ph-line`) appear only on first load. While `counts.statuses.queued + generating > 0`, the page refetches both every 5 s and pauses while `document.hidden`.

**Scorecards.** All reports (`total` when no status filter, else the sum over non-archived statuses), Ready, Failed, and In progress (queued + generating). Each card is a button with `aria-pressed`. Clicking a card sets `status` to its statuses. Clicking the active card, or All, clears `status`. The sub-lines are "N% of reports" for Ready, "last job failed" for Failed, and "queued or generating" for In progress. The all-card sub-line is "in <batch name>" when a batch is picked.

**Risk breakdown.** Known ratings come first in the order Low, Moderate, High, Extreme, then any other values alphabetically, then "Not rated". Bar width is the count relative to the largest count. Rated bars are buttons that set or clear `risk`. "Not rated" is plain text.

**Filter bar.**
- The Status chip shows the active statuses with a clear (x) button. When there is no status filter, it is a menu of statuses.
- The Risk rating chip is a menu.
- The Score chip opens a popover with min and max number inputs and Apply/Clear buttons.
- "Show archived" is a toggle chip.
- "Clear filters" appears when any filter is set.
- Menus and popovers close on Escape and on outside click, and return focus to the chip.

**Table.** The columns follow the wireframe:
- checkbox;
- Address: a `Link` to `/reports/:id` (`addressOf`, falling back to `Report #id`), plus an "N edits" `.tag.override` when `override_count > 0`;
- ParcelID and BuildingID (`.mono`, "–" when null);
- Risk rating: `.risk low|mod|high|extreme`, other values as plain text, null as muted "Not rated";
- Score (`.num`, one decimal at most, "–" when null);
- Status: `.badge <status>`, plus `.err` with `last_error` for failed rows, clamped to 2 lines with the full text in `title`;
- Last generated: `formatDateTime` with a `.sub` of `v<n>`, or muted "Never";
- actions: Retry for failed and Generate for draft. Each calls `POST /reports/{id}/regenerate` and shows a snackbar; 409 shows the API message.

Address, ParcelID, BuildingID, Score, Status, and Last generated headers are sortable buttons. They carry `aria-sort` and the `.sorted` class and toggle asc/desc. The totals row reads "N reports" and "avg X" from counts.

**Selection.** `useSelection` holds a `Set<number>`. The header checkbox selects or deselects the current page and is indeterminate when the page is partly selected. The selection bar shows "N selected", plus "Select all T matching" when the whole set is not yet selected and `T <= 1000` (Q7), and "Regenerate", which opens the inline confirm.
- Confirm calls `POST /reports/regenerate {report_ids, resync: false}`.
- The snackbar reads "Queued X reports. Skipped Y (reason: count, ...)".
- Ids that were enqueued are removed from the selection. Skipped ids stay selected.
- The list and counts are refetched.

**Pager.** Rows per page (25/50/100), "a–b of T", prev and next buttons (disabled at the ends). If the page is greater than total_pages, the page jumps to the last page with `replace`.

**States** (docs/ux/README.md, "States every screen handles").
- Loading: skeleton rows and cards.
- Error: an inline `.banner` with the `errorMessage` text and "Try again". The top bar still works.
- No reports at all (counts total 0 with no filters and archived off): one card, "No reports yet", with a link to Batches. The Sync from ArcGIS action is #18 or later.
- Filter matches nothing: "No reports match" and "Clear filters".

**AppShell.**
- `BatchPicker` is a native `<select aria-label="Batch">` styled as `.scope`, with "All batches" plus the batch names. This is accessible and the smallest option. We rejected a custom menu as more code with no gain here.
- Search: the input value follows `q` when the URL changes. On `/reports`, typing updates `q` after 300 ms with `replace`, keeping the other params and resetting `page`. Enter still navigates immediately. Elsewhere, Enter navigates to `/reports?q=` as now.

**Large lists.** Paging is server-side (at most 100 rows render), and counts are aggregates, so the DOM stays small with hundreds or thousands of reports. Bulk selection holds only ids.

**Alternatives rejected.**
- Client-side filtering after fetching everything: breaks at scale, and the API already filters.
- A separate `/reports/ids` endpoint for select-all: paging the list covers the 1000-id bulk limit.
- Computing scorecard counts with one list request per status (`per_page=1`, read `meta.total`): this needs 4+ requests per filter change, and the risk breakdown would need one request per rating.
- A data-fetching library (TanStack Query): not in the stack from #14. Two fetches with abort and polling do not justify it.

### Seed data for development and screenshots
Add `scripts/seed_demo_reports.py --db PATH [--count 300] [--seed 15]`. It is deterministic (`random.Random(seed)`), uses no network, and refuses to write to an existing DB unless `--force` is given. Using public `db` helpers (`init_db`, `create_batch`, `upsert_features`, `create_report`, `save_report`, `set_report_status`, `set_override`), it creates:
- 3 batches ("Eagle Cove 2026", "Summit Park", "Pinebrook");
- features with `UTAddPtID` (`"SUMMIT CO|<n> <street>"`), `ParcelID`, `BuildingID` (a few null), `risk_rate` (Low/Moderate/High/Extreme, with a few null), and `score_z1..score_acc`;
- one report per feature with versions 1 to 3 at spread `generated_at` times over 30 days (some drafts with no version);
- a status mix of about 80% ready, 6% failed, 2% queued or generating, 8% draft, and 4% archived;
- for failed reports, a `jobs` row with `status='failed'` and a realistic `error` ("Street View: quota exceeded. 3 of 3 attempts used.", "ArcGIS: feature 1187 not found. ...", "No building footprint found for parcel."), inserted with direct SQL inside the script because no public helper writes a failed job without a worker;
- overrides on a few reports.

The README "Frontend" section gets a "Demo data" paragraph:
```
python scripts/seed_demo_reports.py --db /tmp/demo.db --count 300
DATABASE=/tmp/demo.db ARCGIS_CLIENT_ID=x ARCGIS_CLIENT_SECRET=x ARCGIS_FEATURE_LAYER_URL=http://localhost/x python app.py
cd frontend && npm run dev   # or npm run build and use :5050
```
For the PR screenshots, a throwaway Playwright snippet (Playwright is already in requirements.txt) loads these pages at 1440x900 and takes a `full_page` screenshot of each:
- `/reports`;
- `/reports?status=failed`;
- `/reports?batch=1&sort=-total_score&page=2` with two rows selected;
- the empty-filter state (`/reports?q=zzzz`).

Before screenshots come from `main` (the placeholder). Upload them per CLAUDE.md. Do not commit them, and do not commit the snippet.

## Steps
1. **Backend: filters refactor, `last_error`, sort fields, `count_reports`** (files: `db.py`, `tests/test_db.py` or a new `tests/test_reports_counts_db.py`).
2. **Backend: `/reports/counts` endpoint and schema field** (files: `api/reports.py`, `tests/test_reports_api.py`). Depends on 1.
3. **Regenerate the client** (files: `frontend/openapi.json`, `frontend/src/api/schema.d.ts`) with `npm run gen:api`. Depends on 2.
4. **Seed script and test** (files: `scripts/seed_demo_reports.py`, `tests/test_seed_demo_reports.py`, `README.md`). Can run in parallel with steps 5 to 7 after step 1.
5. **Frontend pure modules** (files: `frontend/src/lib/format.ts`, `frontend/src/pages/reports/listParams.ts` and their tests). Can run in parallel with step 4.
6. **Frontend page and components** (files: `frontend/src/pages/reports/*`, `frontend/src/routes.tsx`, `frontend/src/styles/app.css`). Depends on 3 and 5.
7. **AppShell batch picker and search sync** (files: `frontend/src/layout/AppShell.tsx`, `frontend/src/layout/BatchPicker.tsx`, `frontend/src/App.test.tsx`). Depends on 3. Can run in parallel with step 6, since they touch different files.
8. **Screenshots and PR** per CLAUDE.md, using the seed data.

## Done criteria
Backend (pytest):
- [ ] `GET /api/v1/reports` items include `last_error`. It is the latest failed job's error for a failed report, null for a ready report that has an older failed job, and null for a failed report with no job row.
- [ ] `sort=parcel_id` and `sort=-building_id` order correctly. An unknown sort field still returns 422.
- [ ] `GET /api/v1/reports/counts` with no args returns every status key (archived included), `total` = non-archived count, `avg_total_score` = mean of non-null effective scores (an override changes it), and `risk_rates` including a `null` bucket.
- [ ] Counts with `status=failed` return the same `statuses` as without it (own dimension ignored), but `total`, `avg_total_score`, and `risk_rates` reflect only failed reports.
- [ ] Counts with `risk_rate=high` return the same `risk_rates` as without it, while `statuses` and `total` are restricted to high. Ratings that differ only in case are merged.
- [ ] Counts honour `q`, `batch_id`, `total_score_min`/`max`, and `generated_from`/`to`, and apply the same 422 validation as the list (bad status, min > max). The response has `Cache-Control: no-store`.
- [ ] `/api/v1/reports/counts` is not routed to the report detail, and `/api/v1/reports/1` still is.
- [ ] Existing list tests pass unchanged after the filter refactor.
- [ ] `scripts/seed_demo_reports.py --count 300` into a temp DB yields 300 reports across 3 batches, at least one of each of ready, failed (with `last_error` set via the API), draft, queued or generating, and archived. Two runs with the same seed produce identical list output. Running it on an existing DB without `--force` exits non-zero.

Frontend (Vitest + Testing Library, fetch mocked):
- [ ] `listParams` round-trips URL to API query. Defaults are omitted. Unknown statuses and sort fields are dropped. `archived=1` with no status sends all six statuses. A filter change resets `page`.
- [ ] `/reports` renders the table columns in wireframe order, with the address from `UTAddPtID` (prefix stripped), "–" for null IDs and score, "Not rated" for null risk, "Never" plus no version for drafts, and an "N edits" tag.
- [ ] A failed row shows the Failed badge and its `last_error` text.
- [ ] Clicking the Failed scorecard sets `?status=failed` and requests the list with `status=failed`. The other scorecards keep their counts. Clicking it again clears the filter.
- [ ] Clicking a risk bar sets `?risk=`. The "Not rated" bar is not clickable.
- [ ] The score popover sets `score_min`/`score_max`. "Clear filters" removes every filter param.
- [ ] Clicking a sortable header sets `sort`, toggles direction on a second click, and sets `aria-sort`.
- [ ] Pager next/prev changes `page`. Rows-per-page sets `per_page` and resets `page`. Opening `/reports?status=failed&batch=3&sort=-generated_at&page=2` requests exactly those API params.
- [ ] Selection persists across pages and clears on a filter change. The header checkbox is indeterminate on a partial page.
- [ ] "Select all T matching" fetches ids in pages of 100 and selects T. It is disabled when T > 1000.
- [ ] Regenerate shows a confirm. Confirm posts `report_ids` with `resync: false`, the snackbar reports queued and skipped counts, and skipped ids stay selected.
- [ ] A row's Retry posts to `/reports/{id}/regenerate`. A 409 shows the API message.
- [ ] Loading shows skeleton rows. An API error shows an inline banner with "Try again" that refetches. With no reports, the empty card shows. A filter with no results shows "No reports match" and "Clear filters".
- [ ] While counts show queued or generating reports, the list refetches every 5 s (fake timers). It stops when none remain.
- [ ] Typing in the top-bar search on `/reports` updates `q` after the debounce and keeps the other params. The batch picker lists batches and sets `?batch=`, keeping other params and resetting `page`.
- [ ] A 300-row fixture paged at 100 renders exactly 100 rows (no full-list render).
- [ ] `npm run lint`, `format:check`, `typecheck`, `test`, `check:api`, and `build` pass.

General:
- [ ] Full Python test suite passes (`pytest`).
- [ ] No grounding thresholds loosened (none are touched).
- [ ] The PR has before and after screenshots of `/reports` with the seeded 300-report DB, per CLAUDE.md.

## Risks
- **Merge with PR #48.** Both PRs touch `routes.tsx` (adjacent import lines), `styles/app.css` (both append), `api/reports.py` (#48 edits `ReportDetailSchema`, `_detail`, and the file end; we edit `ReportSummarySchema` and add code after `list_reports`), and the generated `openapi.json`/`schema.d.ts`. Expect trivial text conflicts. Resolve the generated files by re-running `npm run gen:api` after the merge, never by hand. `check:api` catches a bad resolution. Duplicate format helpers are consolidated by whichever PR lands second.
- **Counts and list drifting apart.** Both use `_report_filters`, and the tests compare counts' `total` with the list's `meta.total` for the same filters.
- **`last_error` subquery cost.** There is no `jobs(report_id)` index. It runs only for failed rows, so it is fine at hundreds of reports. If the list slows at scale, add an index migration as a follow-up. This shows up as list latency in the seeded DB, which should stay well under 100 ms at 300 reports.
- **Polling load.** With no worker running (as in the seeded DB), queued rows never finish, so the page polls every 5 s indefinitely. It pauses when the tab is hidden. That is acceptable but worth knowing during screenshots.
- **`ReportDetailSchema` gains `last_error`** through inheritance. This is harmless, and #48's detail page can use it for its failed banner.
- **Address links 404 client-side until #48 merges.** This is visible in the screenshots only if a link is clicked.
