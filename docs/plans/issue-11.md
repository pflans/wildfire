# Report export and download API
status: approved
audit: required
issue: #11 (epic #22, milestone "Report Management App")

Supersedes PR #45, which was built on a base from before #6-#10 and conflicts with main. That PR added its own version table and PDF code; main now has both (#6, #38), so this plan starts again on top of them.

## Open questions (defaults taken; confirm on the PR)
- **Q1. Where PDFs are rendered.** The architecture doc (D5, "#11 Export") puts the PDF renderer in the worker. Since then #38 merged `/report.pdf`, which prints one report in the web request with headless Chromium in a few seconds. **Default: render single-report and summary PDFs in the request**, the same way `/report.pdf` does, and do not cache them. Bulk batch PDF (one Chromium render per report, 55 for Eagle Cove) is out of scope; it is the case that needs a worker job. A follow-up can add `export_batch` as a batch-level job that writes `STORAGE_DIR/batches/<id>/exports/<job_id>/batch.zip`.
- **Q2. Overrides in exports.** **Default: source values, no overrides.** This matches #10 Q3 and the README ("Overrides are stored but not yet applied to the rendered report, summary sheet, or export (that is #17)"). #17 switches all three together.
- **Q3. Versions without files.** Versions written by the legacy `/generate-report` page have `storage_path = NULL`, and their images in `static/generated/` are overwritten by the next run. **Default: 409** with a message to regenerate the report through the API. The legacy `/export-report` and `/report.pdf` routes keep exporting the legacy page.

## Goal
Download generated reports and summary sheets through `/api/v1`:

| Operation | Endpoint | Returns |
|---|---|---|
| `exportReport` | `GET /api/v1/reports/{id}/export?format=html\|pdf` | Current version as a zipped HTML bundle (default) or a PDF |
| `exportReportVersion` | `GET /api/v1/reports/{id}/versions/{version}/export?format=html\|pdf` | A specific version |
| `exportBatch` | `GET /api/v1/batches/{id}/export` | Zip of every non-archived report's current version plus the latest summary sheet and a `manifest.json` |
| `downloadBatchSummary` | `GET /api/v1/batches/{id}/summary?format=html\|pdf` | The latest generated summary sheet |

Acceptance: exports match the on-screen report styling. They use `templates/index.html` with `is_export=True` (the same template and stylesheet as the page; the export branch only drops the toolbar), and the PDF is that HTML printed by `pdf_export.html_file_to_pdf`, as `/report.pdf` does.

## Out of scope
- Bulk batch PDF and export jobs (Q1).
- Applying overrides (Q2, #17).
- Switching `app.py`'s legacy page and `scripts/generate_eagle_cove_reports.py` to the new render module. Both stay unchanged, as #9 and #10 did; parity tests pin the new module to their output instead. A follow-up retires the script and the legacy routes.
- Writing into version directories. They stay immutable (D5); every export is built in memory or in a temp directory.
- Schema changes. No migration.

## Design

### `report_render.py` (D6, Flask-free)
- `PROFILES`: the keyword arguments each `report_builder` builder takes for `default` (none) and `eagle_cove` (the `EAGLE_COVE_*` settings, copied from `scripts/generate_eagle_cove_reports.render_report_html`).
- `build_context(attrs, report, profile, lat)`: the template context. The logic follows `app._build_page_context` (header, identification rows with WUI, fire station and slope rows, assessment groups, score breakdown, historical fires, locations of concern, assessor notes, map scale). Empty `attrs` gives the same empty page `app` shows with no synced record.
- `version_report_view(version_row)`: the `report` dict from a version row, with image URLs relative to the bundle (`images/map.png`), as in the export branch today.
- `pdf_link`: the exported page's toolbar has a **Download PDF** link to `report.pdf`, which only `/export-report` writes next to `index.html`. The template takes an optional `pdf_link`, which defaults to `report.pdf`, so the legacy output stays byte-identical. The API bundles pass `None`, which leaves the toolbar out, so no dead link ships in the zip. This is the only template change.
- `render_html(context)`: renders `index.html` with a plain Jinja environment (the same autoescape rule as Flask, as `summary_sheet` does). With `is_export=True` the template uses no Flask globals.
- `version_bundle(db_path, storage_root, report_id, version)`: loads the version, its source snapshot (falling back to the synced feature, as `api.reports` does), the effective profile and the feature's latitude. Returns `Bundle(html, files)`, where `files` lists `(arcname, absolute source path)` for every file in the version's `images/` plus the report assets (logos, diagrams, fonts). Raises `NotFound` or `NoFiles`.
- `write_dir(bundle, dest)` and `write_zip(bundle, zipfile, prefix)`.

### `report_export.py` (Flask-free)
- `report_zip(...)`, `report_pdf(...)`: a single report as zip bytes or PDF bytes. The PDF writes the bundle to a temp directory and prints its `index.html`.
- `summary_pdf(html_path)`.
- `batch_zip(db_path, storage_root, batch_id, fileobj)`: writes `batch-<id>/<folder>/index.html` and `images/` for each non-archived report, in report id order. `folder` is the BuildingID for Eagle Cove (as the script names them), else `report-<id>`. It is sanitized to `[A-Za-z0-9._-]`, and a duplicate name gets `-<report_id>` appended. It adds `batch-<id>/summary.html` if a summary exists, and `batch-<id>/manifest.json` with `{batch, reports: [{report_id, objectid, address, building_id, version, folder}], skipped: [{report_id, objectid, reason}]}`. `reason` is `no_version` or `no_files`. The zip goes to an anonymous temp file, not to memory, because a batch is about 55 reports of a few MB each.
- `PdfError` wraps any renderer failure.

### `db.py`
- `latest_batch_summary(db_path, batch_id)`: the `storage_path` and `file` of the latest succeeded `batch_summary` job, or None. `_batch_view` already runs this query for `summary_url`; both share one helper.
- `list_batch_export_rows(db_path, batch_id)`: non-archived reports with objectid, current version, its storage path, and the BuildingID/address from the snapshot or feature. Raises `NotFoundError`.

### API
- `ExportArgsSchema`: `format` in `html`, `pdf` (default `html`); anything else is 422 under the usual conventions.
- Responses are `send_file` attachments: `report-<id>-v<n>.zip` / `.pdf`, `batch-<id>.zip`, `batch-<id>-summary.html` / `.pdf`. OpenAPI documents them as `application/zip`, `application/pdf` and `text/html`.
- Errors: 404 for an unknown report, version or batch, or a batch with no summary yet; 409 for a report with no version, or a version with no stored files (Q3); 503 `service_unavailable` when Chromium fails.

### Why `audit: required`
D6 says any plan that touches the render path sets it. This adds a second caller of `templates/index.html`. Parity tests check that its output is byte-identical to the two existing callers for the same data:
- default profile: `app._write_export` (what `/export-report` and `/report.pdf` print);
- Eagle Cove: `scripts/generate_eagle_cove_reports.render_report_html`.

### Visible output and screenshots
The stylesheet is unchanged, and the only template change (`pdf_link`) leaves the legacy page and export byte-identical. The new output is the downloaded files. Screenshots show the exported HTML in a browser, the PDF pages, and the summary PDF, all produced through the new endpoints.

## Steps
1. `report_render.py` with parity tests.
2. `db.py` helpers; `report_export.py`.
3. Endpoints in `api/reports.py` and `api/batches.py`; README.
4. API tests (Chromium mocked), plus one real-Chromium PDF test that skips when Chromium is missing.
5. Screenshots; PR.

## Done criteria
- `pytest` is green and existing tests are unchanged.
- The parity tests pass for both profiles.
- Each endpoint has tests for success, format, and its 404/409/422/503 paths. The zip contents are checked: `index.html` references only files present in the zip.
- The batch zip skips reports without a version or files and lists them in `manifest.json`.
- `/export-report`, `/report.pdf` and the Eagle Cove scripts behave as before.

## Risks
- **PDF in the web process** ties up a request thread for a few seconds (Q1). That is acceptable for single downloads; bulk PDF waits for a job.
- **Batch zip time** grows with the batch: about 55 renders plus a copy of each version's images. That is seconds, not minutes. If batches grow much larger, move it into a job.
- **Drift between the render module and the legacy copies.** The parity tests pin them until the legacy copies are retired.
