# Report management app: user flows and wireframes

Status: draft for stakeholder review. Issue #13 (epic #22).

This doc covers the user experience of the report management app: who uses it, the main flows, and one wireframe per screen. The design system is in [design-system.md](design-system.md). The frontend issues (#15 to #19) build against these wireframes once they are approved.

Context from the [architecture doc](../architecture/report-management-app.md) that shapes the design:

- The report preview is the server-rendered report in an iframe (D1, D6). The app never restyles the report, so the preview matches the export.
- Regeneration is a background job. The UI polls `GET /api/v1/jobs/{id}` (D4). One report can have only one active job.
- Each version is frozen in its own directory (D5), so older versions can be previewed and exported as they were.

## Wireframes

The wireframes are static HTML in [`wireframes/`](wireframes/). Open them in a browser straight from the checkout; they need no server. They use the real tokens and fonts from the design system, so they double as the visual reference.

| # | Screen | File | Frontend issue |
|---|---|---|---|
| 0 | Design system sheet | [`00-design-system.html`](wireframes/00-design-system.html) | #14 |
| 1 | Reports list and dashboard | [`01-reports-list.html`](wireframes/01-reports-list.html) | #15 |
| 2 | Report detail and preview | [`02-report-detail.html`](wireframes/02-report-detail.html) | #16 |
| 3 | Report editor | [`03-report-editor.html`](wireframes/03-report-editor.html) | #17 |
| 4 | Regenerate dialog and job states | [`04-regenerate-dialog.html`](wireframes/04-regenerate-dialog.html) | #18 |
| 5 | Batch progress and jobs | [`05-batch-progress.html`](wireframes/05-batch-progress.html) | #18, #10 |
| 6 | History and version diff | [`06-history.html`](wireframes/06-history.html) | #19 |

Grey dashed boxes in the wireframes are annotations, not part of the product.

## Users

- **Assessor / report author.** Reviews generated reports, fixes values that are wrong in the source data or the automatic lookups, and regenerates. Works one report at a time, often down a list of failures or stale reports.
- **Program lead.** Runs a batch for a community (about 55 properties), checks that it finished, retries failures, and delivers the batch zip and summary sheet.
- **Reviewer (read-only).** Opens a report, reads it, and exports a PDF. Permissions are defined in #12.

## Navigation

```
Top bar:  product name | batch picker (scopes every page; "All batches" option) | search
Nav rail: Reports | Batches | Jobs (count: active jobs)

Reports list ──> Report detail ──┬─ Preview (default tab)
                                 ├─ Edit fields
                                 └─ History
Batches ──> Batch progress
Jobs    ──> global job list
```

URLs (client routes, so they can be shared and bookmarked):

| Route | Screen |
|---|---|
| `/reports?status=failed&batch=3&sort=-generated_at&page=2` | Reports list; every filter and sort is in the query string |
| `/reports/:id` | Detail, Preview tab |
| `/reports/:id?version=2` | Detail, showing version 2 |
| `/reports/:id/edit` | Detail, Edit fields tab |
| `/reports/:id/history?compare=1..3` | Detail, History tab with a diff |
| `/batches/:id` | Batch progress |
| `/jobs` | Jobs |

## Flows

### 1. Find a report

```mermaid
flowchart LR
  A[Reports list] -->|type address, ParcelID or BuildingID| B[Filtered list]
  A -->|click a scorecard: Failed / Stale / ...| B
  A -->|pick a batch in the top-bar batch picker| B
  B -->|click address| C[Report detail]
  C -->|prev / next arrows in breadcrumb| C2[Next report in the same filter]
```

- Search matches address, ParcelID, and BuildingID. Press `/` to focus it.
- The scorecards at the top (all, ready, failed, stale, in progress) are also filters, as in Google Analytics. Below them, a chart of generations per day and a risk-rating breakdown; clicking a bar filters the table.
- The detail page keeps the list filter, so the user can step through "all failed" or "all stale" with the previous and next arrows and never return to the list.

### 2. Review a report

```mermaid
flowchart LR
  A[Report detail] --> B{Banner?}
  B -->|Stale| C[Regenerate]
  B -->|Failed| D[Read error, Retry]
  B -->|None| E[Read preview + scores + generation notes]
  E -->|looks right| F[Export PDF]
  E -->|value wrong| G[Edit fields]
```

- The page opens on the Preview tab with the current version.
- A banner appears at the top only when action is needed: stale (source data changed), failed (last job failed), or generating (progress).
- The side panel shows status, version, dates, scores, and "generation notes" (lookups that failed softly, such as a missing Street View image).

### 3. Edit a report

```mermaid
flowchart LR
  A[Edit fields tab] --> B[Change values]
  B --> C{Valid?}
  C -->|no| B
  C -->|yes| D{Save or Save and regenerate}
  D -->|Save| E[Snackbar: Saved. Regenerate?]
  D -->|Save and regenerate| F[Job starts, back to Preview with progress]
  A -->|leave with unsaved changes| G[Confirm discard]
```

- The form is generated from the editable field registry in the API (`report_fields.FIELDS`): label, kind, and validation come from there.
- Each edited field shows a purple "Edited" marker, the source value struck through, who edited it, and "Reset to source".
- Edits are stored as overrides apart from the source data, so they survive regeneration. The preview changes only after regeneration; the editor says so.

### 4. Regenerate one report

```mermaid
flowchart LR
  A[Regenerate… on detail, list row, or after save] --> B[Dialog: sync from ArcGIS first?]
  B --> C[Queued]
  C --> D[Generating: step N of M]
  D -->|succeeded| E[Ready, new version, preview reloads]
  D -->|transient error| F[Retrying, attempt 2 of 3]
  F --> D
  D -->|failed| G[Error banner + Retry. Previous version unchanged]
```

- "Sync source data first" is ticked by default when the report is stale.
- The user can leave the page. The Jobs count in the nav rail shows active jobs, and a snackbar reports completion.
- A failed generation never replaces the last good version (architecture D5).

### 5. Run a batch

```mermaid
flowchart LR
  A[Reports list, batch filter] -->|Regenerate batch…, or select rows + Regenerate…| B[Dialog]
  B --> C[Batch progress page]
  C -->|failures appear| D[Retry failed, while running or after]
  C -->|done| E[Generate summary sheet]
  E --> F[Download batch zip]
```

- One progress bar split by status, plus counts. Failed reports are listed first, with the error and attempt count.
- One failure never stops the batch.
- From the list, bulk select works across pages, and "Select all N matching" acts on the whole filter.

### 6. Export

- From detail: Export ▾ → PDF (default) or HTML zip. It exports the version shown in the version selector.
- From the list: select rows → Export zip.
- From a batch: Download batch zip, and Download summary sheet.
- The single-report export from the epic stays: any report, any version, one click.

### 7. Check history

- The History tab has a filterable timeline (versions, edits, jobs, exports, archive and restore) with who and when.
- Tick two versions to see a field-by-field diff of effective values. Each change is labelled with its reason: source data, edit, derived, or lookup failed softly.

## States every screen handles

| State | Treatment |
|---|---|
| Loading | Skeleton rows in tables and cards; the preview desk shows a grey page. No spinners over the whole page. |
| Empty | Reports list with no reports: one card, "Sync from ArcGIS" as the primary action. Filter with no results: "No reports match" and "Clear filters". |
| Error loading | Inline alert in place of the content, with "Try again". The rest of the page stays usable. |
| Archived report | "Archived" status with a grey icon, read-only, "Restore" as the only primary action. Hidden from the list unless "Show archived" is on. |
| No permission (#12) | Action buttons are hidden, not disabled. |

## Gaps to raise with the API work

These wireframes show data the API does not provide yet. Each needs a decision or a follow-up issue:

1. **Stale flag.** No field says that the ArcGIS record changed after the last generation. Needed for the "Stale" status, scorecard, filter, and banner (#15, #16, #19). Suggest a `source_changed_at` on the report, set by sync, and `stale = source_changed_at > generated_at`.
2. **Status counts.** The scorecards need counts per status (and stale) for the current filter. Suggest a `GET /api/v1/reports/counts` that takes the same filters as the list. The same endpoint can return counts per risk rating for the breakdown chart.
3. **Export audit events.** The audit log has no `export.*` event yet; #19 wants exports in the timeline. #11 should add one.
4. **Batches list and progress.** No batch list or batch progress endpoint yet; #10 is in progress.
5. **Active job on a report.** The list and detail need the report's current job (id, status, stage) to show progress and the error without a second request per row. Suggest embedding `active_job` and `last_failed_job` in the report summary.
6. **"Has overrides" filter.** The list returns `override_count` but cannot filter on it. Suggest a `has_overrides` boolean argument. (Search is covered: the list already takes `q`.)
7. **Generations per day.** The dashboard chart needs generated and failed counts per day for a date range. Suggest `GET /api/v1/reports/activity?from=&to=&batch_id=`, built from versions and failed jobs.

## Questions for stakeholder review

1. Is "Stale" (source data changed since last generation) the right concept and name? Alternative: "Out of date".
2. Should "Sync source data from ArcGIS first" be ticked by default for every regeneration, or only for stale reports (current design)?
3. Do reviewers need to comment on a report (for example, "check Zone 2 score"), or are internal notes enough for now?
4. Is the risk rating scale Low, Moderate, High, Extreme? The tags assume these four values from the source data.
5. Is an HTML zip export still needed, or only PDF?
6. Is a lower total score always lower risk? The version comparison colours score drops green on that assumption.

## Approval

Review happens on the PR for this issue. When the wireframes are approved, link this doc from #14 to #19.
