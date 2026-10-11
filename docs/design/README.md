# Report management app: user flows and wireframes

Status: draft, waiting for stakeholder review. Issue #13 (epic #22). When approved, link this doc from #14 to #19.

This doc covers the user flows and screens for the report management app. The wireframes are static HTML pages in [`wireframes/`](wireframes/). Open [`wireframes/index.html`](wireframes/index.html) in a browser; the pages need no server. The tokens and components are described in [`design-system.md`](design-system.md).

The design follows the architecture decisions in [`docs/architecture/report-management-app.md`](../architecture/report-management-app.md). Two of them shape the UI most:

- **The report preview is the server-rendered report in an iframe** (D1). The app never redraws the report in React, so the preview is the export. The design system covers the app around the report, not the report.
- **Regeneration runs as background jobs** (D4). Every screen must handle a report that is `queued` or `generating`, and users must never have to stay on a page for a job to finish.

## Users and goals

| Who | Goal | Screens they use most |
|---|---|---|
| Assessor or project lead (main user) | Check that a community's reports are correct, fix wrong values, regenerate, and deliver PDFs | List, detail, editor, batch progress |
| Reviewer (stakeholder, homeowner association contact) | Read a report and confirm it is ready to deliver | Detail (preview), export |
| Admin | Run batches, find failures, see who changed what | Batch progress, history |

Roles and permissions are #12. Until then, everyone can do everything, and the wireframes show every action.

## Screens

| Screen | Wireframe | Issue | Route (proposal for #14) |
|---|---|---|---|
| Reports list and dashboard | [reports-list.html](wireframes/reports-list.html) | #15 | `/reports?batch=&status=&q=...` |
| Report detail and preview | [report-detail.html](wireframes/report-detail.html) | #16 | `/reports/:id` and `/reports/:id/v/:version` |
| Report editor | [report-editor.html](wireframes/report-editor.html) | #17 | `/reports/:id/edit` |
| Regeneration and job progress | [batch-progress.html](wireframes/batch-progress.html) | #18 | `/batches/:id` (single jobs show inline on the detail page) |
| Report history | [report-history.html](wireframes/report-history.html) | #19 | `/reports/:id/history?compare=1..2` |
| Design system | [components.html](wireframes/components.html) | #14 | not a route |

Detail, editor, and history are tabs of one report page, so the header (address, status, risk, actions) stays in place while users move between them.

Out of scope for these wireframes: the login page (#12, a plain username and password form), mobile layouts (the app is for desktop use; the list must still work at 1024 px wide), and settings.

## User flows

Each flow lists the screens in order. "List" is the reports list, and "detail" is the report page.

### 1. Find a report

1. The user opens the app and lands on the **list**, filtered to the last batch they used.
2. They type part of an address, parcel ID, or building ID in search. Results update as they type (debounced, about 300 ms).
3. Optional: they click a summary count (for example "Failed") or add a filter chip (status, risk rating, score range, generated date).
4. They click the address and go to the **detail** page.

Filters, sort, and page live in the URL, so the back button returns to the same filtered list and a link to a view can be shared.

Empty states: "No reports match these filters. Clear filters" for no results, and "No reports in this batch yet" for an empty batch.

### 2. Review a report

1. On the **detail** page, the preview shows the latest ready version, exactly as it will be exported.
2. The side panel shows status, version, generated date, source sync date, assessment date, scores with risk labels, and recent activity.
3. Banners tell the user when the preview is out of date: edits saved after this version, or source data changed after this version (stale). Each banner has a "Regenerate now" button.
4. The user can switch to an older version. Older versions are read-only and say so.

### 3. Edit a report

1. From **detail**, the user clicks **Edit** or the "Edit fields" tab.
2. The **editor** lists every editable field from `report_fields.py`, grouped into Scores, Property, and Text. Each field shows its current value and its source value.
3. The user changes values. Changed fields are marked, and validation runs as they type.
4. They click **Save changes**. One `PATCH` saves all changes or none.
5. A dialog asks "Regenerate the report?" with an option to re-sync from ArcGIS first. "Later" leaves a banner on the detail page.
6. To undo an edit, the user clicks **Reset to source** on that field and saves.

Leaving the editor with unsaved changes asks for confirmation.

### 4. Regenerate one report

1. From **detail** (or the row menu on the **list**), the user picks **Regenerate** or **Re-sync from ArcGIS, then regenerate**.
2. The detail page shows a progress strip with the job stages (re-sync, locate, compute, save) and the attempt number. The preview keeps showing the last ready version.
3. Outcomes:
   - **Succeeded:** the preview switches to the new version. A banner lists any lookups that used a fallback and offers "Compare with previous".
   - **Retry scheduled:** a warning banner says which call failed and when the next attempt starts. The user does nothing.
   - **Failed:** an error banner shows the error, says the previous version is still current, and offers **Retry** and **Copy error**. If the error is about data (for example no building on the parcel), it links to the editor.

The user can leave the page at any time. The job keeps running, and the list shows its status.

### 5. Export

1. From **detail**, the user opens **Export** and picks PDF, HTML (zip), or "Open in new tab".
2. The export is always of the version being viewed. If the report has unapplied edits or is stale, the menu warns: "This version does not include 3 edits."
3. Bulk export from the **list** (selected reports) or the batch page produces one zip (#11).

### 6. Run a batch

1. On the **list**, the user filters to a batch and clicks **Regenerate batch**, or selects some rows and clicks **Regenerate** in the bulk bar.
2. A confirm dialog names the count and the option to re-sync first: "Regenerate 55 reports? This calls paid map APIs for each one."
3. The app goes to the **batch progress** page: a bar with ready, generating, queued, and failed counts, and a table of reports in the run, filtered to failures first.
4. Failures do not stop the batch. When it finishes, the user clicks **Retry N failed**, or opens a failed report to fix it.
5. A small toast shows batch progress while the user works on other pages.
6. When the batch is done, the user builds the **summary sheet** and **exports all**.

### 7. Check history

1. On the report page, the **History** tab shows a timeline of everything that happened to the report: created, synced, edited, generated, failed, exported, archived, with who and when.
2. The user ticks two versions and clicks **Compare**. The diff shows changed scores, property values, locations of concern, and images side by side, and says whether each change came from an edit or from new source data.

## Status model in the UI

| API status | Badge | Shown where | Actions allowed |
|---|---|---|---|
| `draft` | grey "Draft" | list, detail | Edit, Regenerate, Archive |
| `queued` | slate "Queued" | list, detail, batch | View only. Regenerate is disabled with the tooltip "Already queued". |
| `generating` | blue "Generating" with a pulsing dot and the current stage | list, detail, batch | View only |
| `ready` | green "Ready" | list, detail | All |
| `failed` | red "Failed" plus the error text | list (inline error), detail (banner), batch | Retry, Edit, Archive. The previous version stays viewable. |
| `archived` | grey "Archived" | list only with "Show archived" | Restore |
| stale (flag, not a status) | dashed amber "Stale" next to the status | list, detail | Regenerate |

Status is always shown as text and color, never color alone.

## Open questions for review

These need an answer from stakeholders or a backend change. The wireframes show the proposed answer.

1. **Stale flag.** #15 and #19 need "source data changed since the last generation". The API has no such field yet. Proposal: the reports API adds `is_stale` and a `stale` list filter. A report is stale when the synced feature's attributes differ from the latest version's `source_attributes` snapshot. Comparing `synced_at` with `generated_at` is not enough, because every sync updates `synced_at` even when nothing changed. The same compare gives the list of changed fields for the history banner.
2. **Overrides in older versions.** Overrides belong to the report, not to a version. A diff of two versions can then only show source changes, not the edits that were active when each version was made. Proposal: when #17 applies overrides to the rendered report, store the effective overrides on each new version.
3. **Batch landing.** Is the list filtered to the last-used batch on open (proposed), or does it show all reports?
4. **Batch list page.** The wireframes show one batch page. With more communities, do we need a "Batches" index with one row per batch? Proposed: yes, a simple table (name, report count, ready / failed counts, last run) at `/batches`.
5. **Who can regenerate a batch.** Batch regeneration calls paid APIs about 55 times. Should it be limited to admins (#12)?
6. **Editable risk rating.** `risk_rate` is a free string in the API. Should the editor offer a fixed list (Low, Moderate, High) instead?
7. **Brand.** The app uses the report's orange (`#c75d20`) and fonts. Confirm this is the right identity for an internal tool, and the product name ("Wildfire Reports").

## Review checklist

- [ ] Flows 1 to 7 match how the team works today.
- [ ] Each screen has the information and actions its issue lists (#15 to #19).
- [ ] Open questions 1 to 7 have answers.
- [ ] Design system approved (colors, type, components).
- [ ] After approval: link this doc from #14 to #19, and set Status above to "approved".
