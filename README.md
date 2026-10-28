# Wildfire Field Data Sync

A basic Flask app that syncs records from an ArcGIS Online Feature Layer (populated via the Field Maps app) into a local SQLite database.

## Setup

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
playwright install --with-deps chromium
cp .env.example .env
```

Headless Chromium (via Playwright) prints the report to PDF on the server, using the same template and print CSS as the report preview (see "Export" under the JSON API). `--with-deps` installs Chromium's system libraries and fonts; it needs root (or run `playwright install chromium` and install those libraries yourself).

Fill in `.env`:

- `ARCGIS_API_KEY` — an API key credential of the WildwoodRisk ArcGIS Online org, with access to the org's items. Every ArcGIS layer the app reads (project source layers, the locations of concern, the Eagle Cove related layers, `ARCGIS_FEATURE_LAYER_URL`) is in that org and is read with this one token.
- `ARCGIS_CLIENT_ID` / `ARCGIS_CLIENT_SECRET` (instead of the API key) — from an ArcGIS Online **Application** item in the same org (Content → New Item → Application, then Settings → Credentials). Its client credentials token only sees public content, so private layers need the API key.
- `ARCGIS_FEATURE_LAYER_URL` (optional) — the REST URL of a single layer, ending in `/FeatureServer/<layer index>`. Only the legacy resync of a default-source report reads it; projects sync from their own source layers.
- `FLASK_SECRET_KEY` — any random string, used to sign Flask sessions.
- `AZURE_MAPS_KEY` — subscription key from an Azure Maps account (Azure Portal → create a "Maps" resource → Settings → Authentication). Used for the outlined parcel/building map image.
- `GOOGLE_MAPS_KEY` — API key from a Google Cloud project with the **Street View Static API** enabled and billing set up. Used for the front-of-house photo.
- `STORAGE_DIR` (optional, default `storage`) — directory for per-version report files, served at `/files/<path>`. Git-ignored; not created until report generation writes to it.

**Sharing note:** with the client id/secret, this app authenticates as the Application item itself (OAuth client-credentials / "app login"), not as the ArcGIS user who owns the layer. If the layer is only privately shared with that user, syncing may fail with a permissions error — use `ARCGIS_API_KEY`, or share the layer appropriately in ArcGIS Online.

### Parcel data

`data/Parcels_Summit_County-1708208589039504075.geojson` is Summit County, UT parcel polygon data (visible via the `CoParcel_URL` field in the file: `maps.summitcounty.org`). This file is large and gitignored — not committed. Download it with:

```bash
curl -fL -o data/Parcels_Summit_County-1708208589039504075.geojson \
  https://wildfire-report-393584246683-us-east-2-an.s3.us-east-2.amazonaws.com/Parcels_Summit_County-1708208589039504075.geojson
```

`data/Parcels_Wasatch_-497765299433314507.geojson` is the Wasatch County, UT parcel file (same UGRC schema), needed for Deer Crest properties. Download it with:

```bash
curl -fL -o data/Parcels_Wasatch_-497765299433314507.geojson \
  https://wildfire-report-393584246683-us-east-2-an.s3.us-east-2.amazonaws.com/Parcels_Wasatch_-497765299433314507.geojson
```

Parcel lookups search both files: the `ParcelID` match first, then the parcel containing the point, then the nearest parcel within 25 m (noted on the report). A missing file is skipped with a warning, so a local setup with only the Summit file still works. Override the paths with `PARCELS_GEOJSON_PATH` and `WASATCH_PARCELS_GEOJSON_PATH`.

The Docker image downloads both files at build time. To update one, upload a newer copy from the county GIS / Utah AGRC open data to its S3 object.

### Building footprint data

Generating a report fetches the building footprints around the property's parcel from UGRC's public [Utah Buildings](https://services1.arcgis.com/99lidPhWCzftIe9K/arcgis/rest/services/Buildings/FeatureServer/0) feature service (derived from Microsoft's [US Building Footprints](https://github.com/microsoft/USBuildingFootprints), no API key needed). The building is the largest footprint that intersects the parcel. Override the layer with `BUILDING_FOOTPRINTS_LAYER_URL`.

If the service call fails or has no building on the parcel, the report falls back to the local extract at `data/building_footprints_extract.geojson` (a small pre-filtered slice of the Microsoft data around 205 Lower Evergreen Dr) and says so in the regeneration job's notes. The local extract also supplies the neighboring buildings drawn on the elevation map. To regenerate it (e.g. after moving to a different property):

```bash
curl -L -o data/Utah.geojson.zip https://minedbuildings.z5.web.core.windows.net/legacy/usbuildings-v2/Utah.geojson.zip
unzip data/Utah.geojson.zip -d data/
pip install -r requirements-dev.txt   # for ijson
python3 scripts/filter_building_footprints.py data/Utah.geojson data/building_footprints_extract.geojson --lat <LAT> --lon <LON>
```

The raw `Utah.geojson` (~300MB) and its zip are gitignored — safe to delete after generating the extract.

### Locations of concern (polygons and markers)

The reference map shows the treatment polygons and hazard markers that assessors draw in Field Maps, numbered polygons first, then markers. Their findings, recommendations and photo attachments are listed in the report's "Findings and Recommendations" section. Only features that intersect the property's parcel are included. By default they come from the `Recommended_Treatment` (polygons) and `Observations` (markers) layers of the WildwoodRisk org, read with the `ARCGIS_*` credentials. Override them with `CONCERN_POLYGONS_LAYER_URL` / `CONCERN_MARKERS_LAYER_URL`.

## Run

```bash
python app.py
# or
flask --app app run
```

Both start the server with debug mode and hot reload on (`.flaskenv` sets `FLASK_DEBUG=1`, so it applies regardless of which command you use) — the server restarts automatically when you edit a `.py` file, and templates reload on every request with no restart needed. `http://127.0.0.1:5050/` redirects to the report management app at `/reports` (see "Frontend" below). Reports are generated by the job worker (`python -m worker`, see "Jobs"), which computes the outlined map image, Street View photo, parcel acreage, and building footprint size.

The dev server listens on all interfaces (`FLASK_RUN_HOST=0.0.0.0` in `.flaskenv`), so when it runs inside a Docker container you can reach it from other machines at `http://<docker-host-ip>:5050/`, provided the container publishes port 5050 (e.g. `-p 5050:5050`). Debug mode exposes the Werkzeug debugger, so keep this port on a trusted LAN only — never forward it to the internet.

Staging does not use the dev server: it runs gunicorn plus a separate job worker container, with the database and report files on a host volume. See [docs/staging.md](docs/staging.md).

## JSON API

The report management app's API is mounted at `/api/v1` (package `api/`, registered by `create_app()` in `app.py`). With the server running:

- Interactive docs (Swagger UI): `http://127.0.0.1:5050/api/v1/docs`
- OpenAPI document: `http://127.0.0.1:5050/api/v1/openapi.json`
- Health check: `GET /api/v1/health` returns 200 with `{"status": "ok", ...}`, or 503 with `"status": "error"` when the database is unusable.
- Deployment info: `GET /api/v1/info` returns `{"commit": ..., "deployed_at": ...}` from `GIT_SHA` and `DEPLOY_TIME`, `null` when unset. `/info` has the same as plain text.

Conventions every endpoint follows (`/api/v1/properties` is the reference example):

- **Errors** are always JSON: `{"error": {"code": "not_found", "message": "...", "details": {...}}}`. `code` is stable (`bad_request`, `not_found`, `method_not_allowed`, `conflict`, `validation_error`, `internal_error`, ...); `details` is optional. Raise them with `api.errors.abort(status, message, code=None, details=None)`.
- **Validation:** query strings and bodies are marshmallow schemas declared with `@blp.arguments(...)` on an `api.blueprint.Blueprint`. Unknown query parameters are rejected. Failures are 422 `validation_error` with `details` keyed by location, then field.
- **Lists** take `page` (default 1), `per_page` (default 25, max 100), `sort` (comma-separated, `-` for descending, e.g. `sort=-synced_at,address`), and per-endpoint filters such as `q`. They return `{"data": [...], "meta": {"page", "per_page", "total", "total_pages"}}`. Helpers are in `api/pagination.py`.
- **OpenAPI:** give every operation an explicit camelCase `operationId` with `@blp.doc(operationId=...)`; the frontend's typed client is generated from the spec.
- **CORS:** none. The frontend is served from the same origin as the API.

### Reports (`/api/v1/reports`)

| Operation | Endpoint |
|---|---|
| `listReports` | `GET /api/v1/reports` |
| `getReport` | `GET /api/v1/reports/{id}` |
| `updateReport` | `PATCH /api/v1/reports/{id}` |
| `uploadReportCover` | `PUT /api/v1/reports/{id}/cover/image` |
| `selectReportCover` | `PUT /api/v1/reports/{id}/cover` |
| `getReportMapSettings` | `GET /api/v1/reports/{id}/map` |
| `updateReportMapSettings` | `PUT /api/v1/reports/{id}/map` |
| `archiveReport` | `DELETE /api/v1/reports/{id}` |
| `restoreReport` | `POST /api/v1/reports/{id}/restore` |
| `regenerateReport` | `POST /api/v1/reports/{id}/regenerate` |
| `regenerateReports` | `POST /api/v1/reports/regenerate` |
| `listReportVersions` | `GET /api/v1/reports/{id}/versions` |
| `getReportVersion` | `GET /api/v1/reports/{id}/versions/{version}` |
| `listReportAuditEvents` | `GET /api/v1/reports/{id}/audit-events` |
| `exportReport` | `GET /api/v1/reports/{id}/export?format=html\|pdf` |
| `exportReportVersion` | `GET /api/v1/reports/{id}/versions/{version}/export?format=html\|pdf` |
| `previewReportVersion` | `GET /api/v1/reports/{id}/versions/{version}/preview/` |

- **List filters:** `q` (case-insensitive substring of address, parcel ID, or building ID; `%` and `_` are literal), `status` (comma-separated; archived reports are hidden unless listed), `project_id`, `risk_rate` (case-insensitive), `total_score_min` / `total_score_max` (inclusive), `generated_from` / `generated_to` (inclusive ISO dates, UTC, latest version). Filters combine with AND. Unknown parameters and `min > max` / `from > to` are 422.
- **List sort:** `id`, `address`, `status`, `updated_at`, `generated_at`, `total_score`; default `-updated_at`, with `id` as the final tiebreaker. NULLs sort first ascending and last descending. Versions sort on `version` only (default `-version`); audit events on `id` only (default `-id`, newest first).
- **Effective values:** `risk_rate`, `total_score`, and each entry in the detail's `fields` use the override when one exists. In `fields`, `source` is the value without the override, `override` is the stored override, and `value` is what wins. `total_score` is recomputed from the effective score components. Overrides are stored but **not yet applied to the rendered report, summary sheet, or export** (that is #17), so an edited report shows its source values there.
- **Editing:** `PATCH` takes `{"overrides": {"<field>": <value> | null}}`. The editable fields are the registry in `report_fields.py` (listed in the `updateReport` schema and in each report's `fields`). A `null` clears the override. The request is all-or-nothing: if any field is unknown or invalid, the response is 422 (`details.json.overrides.<field>`) and nothing is written. Each changed field writes one `override.set` / `override.cleared` audit event; sending a value identical to the stored override, or clearing a field with no override, writes nothing. Archived reports return 409. Last write wins (no ETag). Overrides belong to the report, so they survive regeneration of new versions. The report output (preview, exports, project zip, summary sheet) shows them from the next regeneration: each version snapshots the overrides saved when it was generated, so a version always renders the same way. The total score, score breakdown and assessment recommendations are recomputed from the edited values; `notes` is internal and never shown in the report.
- **Archive and restore:** `DELETE` archives instead of deleting (idempotent; 409 while the report is `queued` or `generating`). `POST .../restore` returns it to `ready` if it has a version, else `draft` (409 if not archived).
- **Cover image:** the report's cover photo is its Street View image unless an image is uploaded. `PUT .../cover/image` takes a multipart `image` field (JPEG or PNG, at most 10 MB; anything else is 422 `details.files.image`), stores it under `STORAGE_DIR/reports/<id>/cover/`, replaces an earlier upload and selects it. `PUT .../cover` with `{"source": "streetview" | "upload"}` switches between the two; switching to Street View keeps the upload, and selecting `upload` without one is 409. Archived reports return 409. The detail's `cover` shows `{source, upload_url}`. Like overrides, the choice belongs to the report and shows from the next regeneration: each version copies the selected upload to its own `images/cover.<ext>`, which the preview, exports and project zip render in place of the Street View photo (`version.assets.cover_image`). Events: `cover.uploaded` (`filename`, `content_type`, `bytes`, `before`, `after`) and `cover.selected` (`before`, `after`).
- **Map layers:** `PUT .../map` with `show_parcels` and/or `show_footprints` (`true`, `false`, or `null` to clear the override) picks whether the reference map draws the subject and surrounding parcel outlines and the building footprint; both are shown by default and the map center does not change. `GET .../map` and the detail's `map` show the overrides plus the `effective` values. Archived reports return 409. Like the cover, the settings apply from the next regeneration; each version records the layers its map drew, and its legend lists only those. `zoom` (an integer from 15 to 19, or `null`) sets the satellite map's zoom level; the default is 18, and each step up halves the area shown. Azure imagery stops at 19. Each version records the zoom it used, and its scale bar follows it. Event: `map.updated` (`before`, `after`, changed settings only).
- **Regeneration:** `POST .../regenerate` (optional body `{"resync": true}`, default false) queues a background job and returns 202 with the job and a `Location` header. The report moves `queued` -> `generating` -> `ready` (or `failed`, keeping its earlier versions). Errors: 404 unknown report; 409 if the report is archived, already has a queued or running job (`details.job_id`), or `resync` is requested for a non-default profile; 422 for an invalid body. `resync` first re-fetches the property's attributes from ArcGIS (default profile only). Saved overrides are never changed; the new version snapshots them and its report shows them on top of the new data, and the job result lists which fields have overrides. A regeneration needs a synced feature for the property (`resync` fetches it if missing).
- **Bulk regeneration:** `POST /api/v1/reports/regenerate` with `{"report_ids": [..up to 1000], "resync": false}` queues one job per report in a single transaction and returns 202 `{enqueued: [{report_id, job_id}], skipped: [{report_id, reason, job_id?}]}`. Reports that cannot be queued are skipped, never an error, so repeating the call is safe. Reasons: `not_found`, `archived`, `active_job`, `resync_unsupported`, `project_sync_active`.
- **Export:** `exportReport` downloads the current version and `exportReportVersion` a given one. `format=html` (default) returns `report-<id>-v<n>.zip`, which holds `report-<id>-v<n>/index.html` plus `images/` (maps, photos, logos, fonts). `format=pdf` returns `report-<id>-v<n>.pdf`, which headless Chromium prints from that same page. Both use `templates/index.html` and its stylesheet, as the on-screen report does; the export leaves out the toolbar. Exports are built per request from the stored version (the profile comes from the report or its project), and nothing is written to `STORAGE_DIR`. They show the version's source values with its override snapshot applied. Each successful download writes a `report.exported` audit event (`details: {version, format}`, format `zip` or `pdf`). Errors: 404 for an unknown report or version; 409 if the report has no version yet, or if the version has no stored files (made by the retired single-property page; regenerate it through the API); 422 for another `format`; 503 when Chromium fails. The PDF needs Chromium installed (see Setup).
- **Preview:** `previewReportVersion` returns the version's report page as `text/html`: the same `index.html` as in the HTML export, so the preview matches the export. Its relative `images/...` URLs load from `.../preview/images/<name>` (`previewReportVersionFile`). The trailing slash matters; without it Flask redirects. Errors as for export: 404 for an unknown report, version, or file; 409 for a version without stored files. The report detail page shows it in an iframe.
- **Detail extras:** `getReport` also returns `source_synced_at`, when the property's ArcGIS record was last synced (`null` if never).
- **Files:** version assets are served from `STORAGE_DIR` at `/files/<storage_path>/<file>` (no authentication yet). The `assets` and `photo_urls` in a version are `null` when the version has no `storage_path`, which is the case for versions made by the retired single-property page.

### Projects (`/api/v1/projects`)

| Operation | Endpoint |
|---|---|
| `createProject` | `POST /api/v1/projects` |
| `listProjects` | `GET /api/v1/projects` |
| `getProject` | `GET /api/v1/projects/{id}` |
| `updateProject` | `PATCH /api/v1/projects/{id}` |
| `syncProject` | `POST /api/v1/projects/{id}/sync` |
| `regenerateProject` | `POST /api/v1/projects/{id}/regenerate` |
| `retryFailedProjectReports` | `POST /api/v1/projects/{id}/retry-failed` |
| `getProjectProgress` | `GET /api/v1/projects/{id}/progress` |
| `generateProjectSummary` | `POST /api/v1/projects/{id}/summary` |
| `downloadProjectSummary` | `GET /api/v1/projects/{id}/summary?format=html\|pdf` |
| `exportProject` | `GET /api/v1/projects/{id}/export` |

- **Create:** the body has `name` (unique, 1 to 200 characters), optional `profile` (`default` or `eagle_cove`), optional `template` (`home`, the default, or `vacant_land`) and `prepared_for` (up to 200 characters, shown on the vacant land cover), and exactly one of `objectids` (1 to 1000 properties with a synced feature; reports are created as `draft` or attached), `filter` (the `/reports` list filters `q`, `status`, `risk_rate`, `total_score_min/max`, `generated_from/to`; at most 1000 matches) or `source` (the URL of an ArcGIS point feature layer with the Eagle Cove HA schema, or `"eagle_cove_ha"` for `EAGLE_COVE_HA_LAYER_URL`; the project starts empty and a `sync_project_source` job imports the layer; `profile` defaults to `eagle_cove`). A layer URL must be reachable with the `ARCGIS_*` org credentials and have the fields `BuildingID`, `ParcelID` and `UTAddPtID`, else 422 (missing fields in `details.fields`); 503 if the credentials are not configured. Returns 201 with a `Location` header. Creation from objectids or a filter is all-or-nothing: a report that is archived or already in another project gives 409 with `details.report_ids` and nothing is changed; unknown objectids, an empty or oversized filter, or more than one selector give 422. A report belongs to at most one project.
- **Project fields:** `source_url` (the layer an `eagle_cove` project imports from), `report_count` (non-archived), `counts` (reports per status, every status present), `active_job` (the queued or running project-level job, if any), `summary_url` (latest generated summary sheet).
- **Update:** `PATCH /api/v1/projects/{id}` with `template` and/or `prepared_for` (trimmed; blank or null clears it) returns the project. Reports render on read, so previews, exports and existing versions follow the change at once. Changed fields are recorded in a `project.updated` audit event (`details: {field: {from, to}}`). 422 for an empty body, an unknown template or a longer text; 404 for an unknown project.
- **Regenerate:** `POST .../regenerate` with an optional body `{report_ids?, statuses?, resync?}` queues a job per report (default: every non-archived report; `statuses: ["draft"]` limits it to new ones) and returns 202 with `{project_id, enqueued, skipped}` as for `regenerateReports`. 422 if `report_ids` are not in the project or nothing is selected.
- **Progress:** `GET .../progress` (`Cache-Control: no-store`) returns `counts`, `total`, `done` (true when nothing is queued or generating), `failures` (per failed report: `report_id`, `objectid`, `building_id`, `address`, `job_id`, `error`, `finished_at`), `active_jobs` and `project_jobs` (the latest `sync_project_source` and `project_summary` jobs).
- **Retry:** `POST .../retry-failed` regenerates the failed reports only, each with the `resync` flag of its last job; 409 when nothing failed.
- **Sync:** `POST .../sync` re-imports the project's source layer (`eagle_cove` projects only). 409 while any report job in the project is active or another project-level job is queued or running (`details.job_id`); conversely, regeneration of the project's reports is refused or skipped (`project_sync_active`) while a sync is active. Features of reports that belong to another project are not touched and are listed under `result.conflicts`.
- **Summary sheet:** `POST .../summary` (`eagle_cove` projects only) queues a `project_summary` job that writes an immutable `STORAGE_DIR/projects/<id>/summary/<job_id>/summary.html`; `result.url` downloads it from `/files`. It shows each report's values (latest version's attribute snapshot with that version's overrides applied, else the synced feature) and is byte-identical to the sheet `scripts/generate_eagle_cove_summary.py` builds from the live layer for the same inputs (both use `summary_sheet.py`). Reports without a version yet are counted in `result.pending`.
- **Download the summary:** `GET .../summary` returns the latest generated sheet as `project-<id>-summary.html`, or with `format=pdf` as `project-<id>-summary.pdf`. It returns 404 until a summary job has succeeded, and 503 when Chromium fails.
- **Export:** `GET .../export` returns `project-<id>.zip`. The zip holds `project-<id>/<folder>/index.html` plus `images/` for the current version of every non-archived report. `<folder>` is the BuildingID in `eagle_cove` projects and `report-<id>` otherwise; a duplicate name gets `-<report id>` appended. The zip also holds `project-<id>/summary.html` when a summary exists, and `project-<id>/manifest.json`. The manifest lists the included reports (`report_id`, `objectid`, `building_id`, `address`, `version`, `folder`) and the skipped ones, with `reason` `no_version` or `no_files`. Bulk export is HTML only; download PDFs per report.
- **Job results by type:** `regenerate_report`: `version`, `storage_path`, `notes`, `overrides`. `sync_project_source`: `created`, `updated`, `conflicts` (report ids), `missing` (objectids of project reports no longer in the layer; nothing is archived automatically), `skipped`, `duplicate_building_ids`. `project_summary`: `storage_path`, `file`, `url`, `rows`, `pending`, `thumbnails_missing`. Stages: `sync_project_source` `fetch`, `import`; `project_summary` `related`, `rows`, `render`; all end with `done`.
- **Eagle Cove objectids are negative.** Each source layer has a key in the `source_layers` table (the Eagle Cove HA layer is key 0). A feature with layer OBJECTID `n` in the layer with key `k` is stored as `features.objectid = -(k * 2^32 + n)` and its report has the same `objectid`, so it can never collide with a default-layer property (ArcGIS OBJECTIDs are positive) or with another layer's feature. Eagle Cove HA features keep `-n`. Features with an OBJECTID of 2^32 or more are skipped. API clients see negative `objectid`s for these reports, and `/api/v1/properties` lists the features too. `db.source_of`, `db.layer_objectid`, `db.layer_key_of` and `db.EAGLE_COVE_SOURCE` own the encoding. An `eagle_cove` project holds only negative objectids of one layer and a `default` project only positive ones. Eagle Cove reports are generated with the script's lookup (ParcelID match, then point-in-polygon; nearest footprint from `EAGLE_COVE_FOOTPRINTS_GEOJSON_PATH`); per-report `resync` is 409 for them, use the project `sync` instead.
- **End to end (Eagle Cove):** the worker needs `ARCGIS_API_KEY` (or `ARCGIS_CLIENT_ID` / `ARCGIS_CLIENT_SECRET`) in its environment.
  1. `POST /api/v1/projects {"name": "Eagle Cove", "source": "eagle_cove_ha"}`, then poll the job in `active_job` with `getJob`.
  2. `POST /api/v1/projects/{id}/regenerate`, then poll `GET .../progress` until `done`.
  3. If `counts.failed > 0`, `POST .../retry-failed` and poll again.
  4. `POST .../summary`, poll the job, and download it with `GET .../summary` (or `result.url`).
  5. `GET .../export` for every report plus the summary in one zip, or `GET /api/v1/reports/{id}/export?format=pdf` for one report as a PDF.

  Each report's data and images are stored as a version under `STORAGE_DIR/reports/<id>/v<n>`.

### ArcGIS org layers (`/api/v1/arcgis`)

`listArcgisLayers` (`GET /api/v1/arcgis/layers`) lists every feature layer (not tables) of the Feature Service items in the ArcGIS org of the `ARCGIS_API_KEY` (or, without it, the `ARCGIS_CLIENT_ID` / `ARCGIS_CLIENT_SECRET`) credentials, as `{"data": [{url, name, service, compatible, missing_fields}]}` sorted by service title and layer name. The client credentials token of an ArcGIS Online org app only sees public content, so set `ARCGIS_API_KEY` to an API key credential with access to the org's items (the key is used as the token everywhere the client id/secret would be). It is not paginated. `compatible` is true for a point layer with `BuildingID`, `ParcelID` and `UTAddPtID`, the layers `createProject` accepts as `source`; `missing_fields` lists the ones a layer lacks. A service that cannot be read is left out. The list is cached for 5 minutes. 503 when the credentials are not configured or sign-in fails, 502 when the org content search fails. The New project dialog uses it for "Import an ArcGIS layer".

### Jobs (`/api/v1/jobs`) and the worker

| Operation | Endpoint |
|---|---|
| `getJob` | `GET /api/v1/jobs/{id}` |

A job has `status` (`queued`, `running`, `succeeded`, `failed`), `attempts` / `max_attempts` (3), `progress` (`{stage, completed, total}`; stages `resync`, `locate`, `compute`, `save`, `done`), `error`, and, once succeeded, `result` (fields depend on the job type, see below; for `regenerate_report`: `{version, storage_path, notes, overrides}`, where `notes` are soft lookup failures that did not fail the job). Poll it; responses are `Cache-Control: no-store`.

Jobs are run by a separate worker process, which must be running for queued jobs to progress:

```bash
python -m worker          # poll forever; SIGTERM/SIGINT stop it between jobs
python -m worker --once   # run at most one due job, then exit
```

The worker claims jobs atomically (run several processes for more concurrency), writes each regenerated version to `STORAGE_DIR/reports/<id>/v<n>`, and heartbeats while a job runs. Transient failures (network errors, timeouts, HTTP 429/5xx, database lock) are retried with exponential backoff up to `max_attempts`; anything else fails the job immediately. Jobs whose worker stopped heartbeating are requeued or failed. Settings (env): `JOB_TIMEOUT_S` (900), `JOB_HEARTBEAT_S` (10), `JOB_STALE_AFTER_S` (120, keep above 3x the heartbeat), `JOB_POLL_INTERVAL_S` (2), `JOB_RETRY_BASE_S` (30).

## Frontend (report management app)

The report management app's UI is a React + TypeScript SPA in `frontend/`, built with Vite (architecture D1 in `docs/architecture/report-management-app.md`; design system in `docs/ux/design-system.md`). It needs Node 22 or later.

### Develop

Run Flask and the Vite dev server side by side:

```bash
python app.py                    # terminal 1: Flask on :5050 (add `python -m worker` for jobs)
cd frontend && npm ci            # once
npm run dev                      # terminal 2: http://localhost:5173/reports
```

The dev server proxies `/api` and `/files` to Flask, so the app is same-origin as in production and needs no CORS. Point it at another backend with `VITE_BACKEND_URL=http://host:port npm run dev`.

### Demo data

`scripts/seed_demo_reports.py` fills a database with deterministic demo reports (default 300, in 3 projects, with ready, failed, draft, queued, generating and archived reports, failed-job errors and a few overrides). It needs no network or API keys and refuses to overwrite an existing file unless `--force` is given.

```bash
python scripts/seed_demo_reports.py --db /tmp/demo.db --count 300
DATABASE=/tmp/demo.db ARCGIS_FEATURE_LAYER_URL=http://localhost/x AZURE_MAPS_KEY=x GOOGLE_MAPS_KEY=x GPXZ_API_KEY=x python app.py
cd frontend && npm run dev   # or npm run build and use :5050
```

Without a worker, the queued and generating demo reports never finish, so the Reports page keeps polling every 5 seconds.

### Production build

`npm run build` writes `frontend/dist/`. Flask then serves the app itself (`spa.py`) at `/reports`, `/projects` and `/login` (and their sub-paths), with its bundles under `/assets/`. Without a build those paths are 404s. `/` redirects to `/reports`; the API and `/files` are unchanged. `FRONTEND_DIST` in the Flask config overrides the build directory. New top-level client routes in `frontend/src/routes.tsx` must also be added to `spa.CLIENT_ROUTES`.

### Pages

- `/reports/:id` is the report detail (wireframe `docs/ux/wireframes/02-report-detail.html`): the report preview in an iframe of `previewReportVersion`, the details panel (status, version, generated, source synced, project, profile, IDs), and the actions Edit, Export (PDF or HTML zip of the version shown), Regenerate (polls the job until it ends), and Archive / Restore. `?version=<n>` and the version selector show an older version.
- `/reports/:id/edit` is the report editor (wireframe `docs/ux/wireframes/03-report-editor.html`): a form generated from the report's `fields`, validated with the registry limits the API returns (`min`, `max`, `min_length`, `max_length`), saved with `updateReport`. Edited fields show the source value and Reset to source. Leaving with unsaved changes asks first, and a save that changes the report offers Regenerate. Edits are stored as overrides and kept on every regeneration; the preview and exports show them once the report is regenerated.

### Scripts

| Command | What it does |
|---|---|
| `npm run dev` | Dev server with hot reload |
| `npm run build` | Type-check and build to `dist/` |
| `npm test` | Unit tests (Vitest, Testing Library, jsdom); `npm run test:watch` to rerun on change |
| `npm run lint` | ESLint (TypeScript, React hooks); warnings fail |
| `npm run format` / `format:check` | Prettier |
| `npm run typecheck` | `tsc` only |
| `npm run gen:api` | Regenerate the typed API client (below) |
| `npm run check:api` | Fail if `src/api/schema.d.ts` is stale against `openapi.json` |

### Typed API client

`src/api/schema.d.ts` is generated by [openapi-typescript](https://openapi-ts.dev) from `frontend/openapi.json`, which `scripts/dump_openapi.py` writes from the Flask app without starting a server or needing API keys. Both files are committed, so the frontend builds without Python. After changing the API, run (with the Python virtualenv active):

```bash
cd frontend && npm run gen:api
```

`tests/test_dump_openapi.py` fails while `frontend/openapi.json` is stale. Call the API through `api` in `src/api/client.ts` (an [openapi-fetch](https://openapi-ts.dev/openapi-fetch/) client): paths, parameters and response bodies are type-checked, and `unwrap(result)` returns the data or throws an `ApiError` with the API's `status`, `code` and `details`.

### Authentication

Sign-in comes with #12. Until then the client already sends same-origin cookies, any `401` from the API sends the user to `/login?next=<page>`, and `useAuth()` returns `{ user: null }`.

## AI prompt regression check

Run `scripts/ai_regression.py` before releasing any new prompt version. It runs the edit function and then the summary (on the polished edit output) for about 10 held-out reports, with the output schema enforced. It writes `results.json` and `table.txt` to `export/ai-regression/<version>-<time>/`, prints a pass/fail table, and exits 1 if any check fails. This run makes real API calls.

```bash
ANTHROPIC_API_KEY=... python scripts/ai_regression.py --db wildfire.db --version v2
python scripts/ai_regression.py --db wildfire.db --report 12 --report 40   # choose the reports
```

By default the script picks reports round-robin across phases (the `BuildingID` prefix) and rating bands. It skips Not Determinable reports and the reports the version's examples come from. It checks:

- Both functions: the output matches the schema, and it uses none of the banned phrases ("Wild fire", "non-combustible", "you", "we", "our", "must", "Low Moderate").
- Edit: the `id`, `type` and `number` of each item come back unchanged. Each edited text has the same numbers as its input text, and a blank field stays blank.
- Summary: `rating_band` matches the input band. Every number is in the input's text or is a zone boundary, and no total or section score is stated. The conclusion opens with the standard sentence. Strengths and improvements together are 35-80 words, and the conclusion is 70-110 words.

The checks do not judge tone, so read a sample of the outputs before you release the version.

To add a prompt version, copy the latest `ai_prompts/vN/` directory to `ai_prompts/vN+1/` and edit the copy. Never edit a released version in place. The app uses the latest version by default. Run this check with `--version vN+1` and compare it with a run of the previous version.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
cd frontend && npm test          # frontend unit tests; see "Frontend" for lint and format
```

### End-to-end tests

`e2e/` drives the built frontend in headless Chromium (Playwright) through the core flows: the reports list and search, editing a field, regenerating a report, and exporting it as PDF and HTML zip. Each run seeds a fresh database (`scripts/seed_demo_reports.py` plus one property at the fixture report's location), starts Flask on a free port and the job worker with every external service faked (`e2e/fake_worker.py`, which reuses the fixture report's stand-ins). No network access or API keys are needed.

```bash
python -m playwright install chromium   # once
cd frontend && npm ci && npm run build && cd ..
pytest e2e
```

Plain `pytest` runs only `tests/`. Server and worker logs, and a screenshot of each failed test, go to `E2E_OUTPUT_DIR` (default: a temporary directory, printed at the end of the run).

### CI

`.github/workflows/ci.yml` runs on every pull request and every push to `main`: `pytest` (with Chromium, so the PDF tests run), the frontend checks (`tsc -b`, ESLint, Prettier, `check:api`, Vitest, `npm run build`) and the end-to-end tests. Its `CI passed` job fails when any of them fails, so it is the one check to require on `main`.

## Fixture report (layout preview)

`scripts/generate_fixture_report.py` builds a full report from fake data with no network access or API keys: a fake assessment, parcel, building, neighbors, fire station, fire perimeter, and locations of concern (treatment polygons and hazard markers, some with photos). It runs the production generation and render path (`report_builder.compute_report`, `report_render`, `pdf_export`) with the network calls stubbed, so the HTML and PDF come from the production template and PDF code.

```bash
python scripts/generate_fixture_report.py export/fixture --pages
```

This writes `export/fixture/index.html`, `report.pdf`, and `pages/page-NN.png`. `--pages` needs `pymupdf` from `requirements-dev.txt`.

The **Report preview** workflow (`.github/workflows/report-preview.yml`) builds the fixture on every PR and on every merge to `main`:

- On a PR, it also builds the base branch, compares each page with `scripts/compare_report_pages.py`, and posts a comment with the PDF link, a contact sheet of every page, and before / after / diff images for changed pages. The comment updates on each push.
- On `main`, it publishes the latest PDF and page images to `main/report-preview/` on the `pr-screenshots` branch, so there is always a current copy of the report layout.
