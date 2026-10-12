# Report detail and preview
status: approved
audit: not required (serves the existing export bundle unchanged; no change to report generation, the template, or grounding)
issue: #16 (epic #22, milestone "Report Management App")

## Open questions (defaults taken; confirm on the PR)
- **Q1. Where the preview is served.** The architecture overview draws the preview at `/reports/.../preview`, but the SPA owns `/reports/*` (spa.py). **Default:** `GET /api/v1/reports/{id}/versions/{n}/preview/` returns the version's export bundle `index.html`, and `.../preview/images/<name>` returns the bundle's files. The bundle's relative `images/...` URLs then resolve with no rewriting, so the preview is byte-for-byte the HTML that the zip and PDF exports contain. It sits under `/api/v1`, so #12 protects it with the API, and the Vite proxy already forwards it.
- **Q2. Source data sync date.** The API has no such field. **Default:** add `source_synced_at` (the `features.synced_at` of the report's property) to the report detail. It is the time the property's ArcGIS record was last synced, not the time a version's snapshot was taken (that time is not stored).
- **Q3. Edit action before #17.** **Default:** the Edit button goes to `/reports/:id/edit`, a placeholder that says the editor arrives with #17. #17 replaces it.
- **Q4. Regenerate before #18.** **Default:** Regenerate queues a job with `resync: false` and shows a progress banner that polls the job until it ends; on success the page reloads and shows the new version. The dialog (re-sync first, etc.) is #18.

## Goal
Replace the placeholder with a report detail page at `/reports/:id` per wireframe `docs/ux/wireframes/02-report-detail.html`: a preview of the report as it is delivered, its metadata, the actions edit, regenerate, export, archive (and restore), and a version selector (`?version=n`).

## Out of scope
- Reports list (#15), editor (#17), regenerate dialog and job list (#18), history and recent activity (#19).
- "Stale" status and banner, scores card, generation notes card, previous/next arrows: they need API data that does not exist yet (docs/ux/README.md, "Gaps") or the list filter from #15.
- Overrides in the preview: the preview shows what the export contains, which is source values until #17 switches render and export together.
- Permissions (#12): every action is shown.

## Design

### Backend
- `report_render.version_files(storage_root, version_row)`: the `(arcname, path)` list, split out of `version_bundle` so a single file can be found without rendering the HTML.
- `api/reports.py`:
  - `GET /<id>/versions/<n>/preview/` (`operationId: previewReportVersion`): `text/html`, `report_render.version_bundle(...).html`, `Cache-Control: no-cache`. 404 for an unknown report or version; 409 when the version has no stored files (legacy), as in export.
  - `GET /<id>/versions/<n>/preview/images/<name>`: send the file from `version_files`, 404 otherwise. Not in the OpenAPI spec (an implementation detail of the page).
  - `ReportDetailSchema.source_synced_at` (nullable string): `features.synced_at` for the report's objectid.
- Regenerate `frontend/openapi.json` and `src/api/schema.d.ts` (the committed spec is already stale on main: the #11 export endpoints are missing, which fails `test_dump_openapi`).

### Frontend
- Routes: `reports/:id` (detail) and `reports/:id/edit` (placeholder).
- `pages/report/ReportDetailPage.tsx`: loads `getReport` and `listReportVersions` (per_page 100, newest first). The shown version is `?version=n`, else `current_version`.
  - Header: address (else `Report {id}`), status badge, "N edits" tag, Edit, Export menu (PDF, HTML zip; links to `exportReportVersion` for the shown version), Regenerate (primary), More menu (Archive). Archived: badge "Archived", banner, and Restore as the only action.
  - Banners: generating (job progress), failed (status `failed`), errors from actions.
  - Preview card: version `<select>` ("Version 3 (current) · Oct 10, 9:03 AM"), "Open in new tab", and an iframe of the preview URL inside `.preview-desk`. No version: an empty state that says to regenerate. Legacy version (no `storage_path`): a message that it has no stored files and must be regenerated.
  - Details card (`dl.meta`): status, version "n of m (current)", generated (date and by), source synced, batch, profile, ParcelID, BuildingID.
  - Archive asks for confirmation in a modal (design-system `.modal`).
  - Loading: skeleton header and grey preview desk. Error: inline alert with "Try again".
- `pages/report/format.ts`: date formatting (`Oct 10, 9:03 AM`, local time).
- `vite.config.ts`: nothing to add (`/api` is proxied).

## Steps
1. Backend: `version_files`, preview routes, `source_synced_at`; tests — files: report_render.py, api/reports.py, tests/test_preview_api.py, tests/test_reports_api.py
2. Regenerate the OpenAPI spec and types — files: frontend/openapi.json, frontend/src/api/schema.d.ts
3. Frontend page, routes, styles, tests — files: frontend/src/routes.tsx, frontend/src/pages/report/*, frontend/src/styles/app.css
4. README: mention the preview route and the detail page.

## Done criteria
- [ ] `GET /api/v1/reports/{id}/versions/{n}/preview/` returns exactly `report_render.version_bundle(...).html` (the HTML in the export zip); every `images/...` it references is served under `.../preview/images/`; unknown file, report, or version is 404; a legacy version is 409.
- [ ] `GET /api/v1/reports/{id}` includes `source_synced_at`.
- [ ] `/reports/:id` shows the address, status, metadata, and an iframe whose `src` is the preview URL of the current version; `?version=n` and the selector switch versions.
- [ ] Export links point at `exportReportVersion` for the shown version (PDF and HTML zip).
- [ ] Regenerate posts to `regenerateReport`, shows progress, and reloads on success; a 409 (active job) shows its message.
- [ ] Archive asks for confirmation, calls `archiveReport`, and the page then shows Archived with Restore; Restore calls `restoreReport`.
- [ ] Edit goes to `/reports/:id/edit`.
- [ ] Loading, not-found, and error states render.
- [ ] Python tests, `npm test`, `lint`, `format:check`, `typecheck`, `check:api` pass.

## Risks
- The iframe preview needs the page to scroll inside a fixed-height frame; the report's print CSS is not used on screen, so pages look as in the browser export, not the PDF.
- `source_synced_at` is per property, so it can be later than a version's generation time. The label says "Source synced", as in the wireframe.
