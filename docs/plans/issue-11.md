# Issue #11: Report export and download API

## Goal

Let a client download generated reports and batch summary sheets over HTTP,
instead of only writing an HTML bundle to `export/` on disk.

## Design

### Report versions

Today `property_reports` holds one row per property and `static/generated/`
holds one set of images, so each generation overwrites the last.

- New table `report_versions (objectid, version, generated_at, attributes, lat, lon, report_json)`.
  `report_json` holds the same fields as a `property_reports` row.
  `attributes`/`lat`/`lon` snapshot the synced record so an old version renders
  with the assessment data it was generated from.
- `/generate-report` copies the generated images to
  `static/generated/versions/<objectid>/<version>/` and inserts a version row.
  `property_reports` keeps holding the latest report, as before.
- Reports generated before this change have no version rows. Their latest
  report still exports; the version list is empty.

### Shared bundle writer

`_write_report_bundle(source, dest_dir)` renders `index.html` with
`is_export=True` and copies report images and static assets into
`dest_dir/images/`. `/export-report` uses it with `EXPORT_DIR`, so its output
does not change. The API endpoints use it with a temp dir.

### PDF

`pdf_export.render_pdf(html_path)` opens the bundle's `index.html` in headless
Chromium (Playwright) and prints it with backgrounds on. This is the same
renderer and stylesheet as the on-screen report; the existing `@media print`
rule hides only the toolbar. If Chromium cannot start, the endpoint returns 503.

### Endpoints

| Method | Path | Result |
| --- | --- | --- |
| GET | `/api/reports/<objectid>/export?format=html\|pdf[&version=N]` | HTML bundle as `.zip`, or `.pdf` |
| GET | `/api/reports/<objectid>/versions` | JSON list of versions with download URLs |
| GET | `/api/batches` | JSON list of batches under `export/` |
| GET | `/api/batches/<name>/export` | `.zip` of every report folder in the batch, plus the summary sheet if present |
| GET | `/api/batches/<name>/summary?format=html\|pdf` | Summary sheet (`export/<name>_summary.html`) |

A batch is a directory under `export/` that holds per-building folders with an
`index.html`, as written by `scripts/generate_eagle_cove_reports.py`.
Batch names must match `[A-Za-z0-9_-]+`. Errors return JSON `{"error": ...}`
with 400 (bad format/version), 404 (missing report, version, or batch), or 503
(PDF renderer unavailable).

### UI

When a report exists, the toolbar gets **Download HTML** and **Download PDF**
links to the export endpoint. The standalone exported HTML is unchanged.

## Done criteria

- Each endpoint above has tests for success and error paths; PDF rendering is
  mocked in unit tests.
- `/export-report` output is unchanged (existing tests pass).
- A real PDF of the report renders with the on-screen styling.
