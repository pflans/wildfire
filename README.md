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

Headless Chromium (via Playwright) prints the report to PDF on the server, using the same template and print CSS as the page in the browser. "Download PDF" serves it from `/report.pdf`, and "Export Report" writes `report.pdf` next to the exported `index.html`. `--with-deps` installs Chromium's system libraries and fonts; it needs root (or run `playwright install chromium` and install those libraries yourself).

Fill in `.env`:

- `ARCGIS_CLIENT_ID` / `ARCGIS_CLIENT_SECRET` — from an ArcGIS Online **Application** item. In ArcGIS Online: Content → New Item → Application, then note the Client ID and generate a Client Secret under the item's Settings → Credentials.
- `ARCGIS_FEATURE_LAYER_URL` — the REST URL of the specific layer you want to sync, ending in `/FeatureServer/<layer index>` (e.g. `.../FeatureServer/0`).
- `FLASK_SECRET_KEY` — a long random string, **required**. It signs flash messages and the sign-in session cookie; with the built-in default anyone can forge a session, and the app logs a warning at startup.
- `AZURE_MAPS_KEY` — subscription key from an Azure Maps account (Azure Portal → create a "Maps" resource → Settings → Authentication). Used for the outlined parcel/building map image.
- `GOOGLE_MAPS_KEY` — API key from a Google Cloud project with the **Street View Static API** enabled and billing set up. Used for the front-of-house photo.
- `STORAGE_DIR` (optional, default `storage`) — directory for per-version report files, served at `/files/<path>`. Git-ignored; not created until report generation writes to it.

**Sharing note:** this app authenticates as the Application item itself (OAuth client-credentials / "app login"), not as the ArcGIS user who owns the layer. If the layer is only privately shared with that user, syncing may fail with a permissions error — make sure the layer (or explicit access to the Application item) is shared appropriately in ArcGIS Online.

### Parcel data

`data/Parcels_Summit_County-1708208589039504075.geojson` is Summit County, UT parcel polygon data (visible via the `CoParcel_URL` field in the file: `maps.summitcounty.org`). Re-download an updated copy from Summit County GIS / Utah AGRC open data if needed. This file is large and gitignored — not committed.

### Building footprint data

Generating a report fetches the building footprints around the property's parcel from UGRC's public [Utah Buildings](https://services1.arcgis.com/99lidPhWCzftIe9K/arcgis/rest/services/Buildings/FeatureServer/0) feature service (derived from Microsoft's [US Building Footprints](https://github.com/microsoft/USBuildingFootprints), no API key needed). The building is the largest footprint that intersects the parcel. Override the layer with `BUILDING_FOOTPRINTS_LAYER_URL`.

If the service call fails or has no building on the parcel, the report falls back to the local extract at `data/building_footprints_extract.geojson` (a small pre-filtered slice of the Microsoft data around 205 Lower Evergreen Dr) and says so in the flash message. The local extract also supplies the neighboring buildings drawn on the elevation map. To regenerate it (e.g. after moving to a different property):

```bash
curl -L -o data/Utah.geojson.zip https://minedbuildings.z5.web.core.windows.net/legacy/usbuildings-v2/Utah.geojson.zip
unzip data/Utah.geojson.zip -d data/
pip install -r requirements-dev.txt   # for ijson
python3 scripts/filter_building_footprints.py data/Utah.geojson data/building_footprints_extract.geojson --lat <LAT> --lon <LON>
```

The raw `Utah.geojson` (~300MB) and its zip are gitignored — safe to delete after generating the extract.

### Locations of concern (polygons and markers)

The reference map shows the treatment polygons and hazard markers that assessors draw in Field Maps, numbered polygons first, then markers. Their findings, recommendations and photo attachments are listed in the report's "Findings and Recommendations" section. Only features that intersect the property's parcel are included. By default they come from the `Recommended_Treatment` (polygons) and `Hazards` (markers) layers in the same ArcGIS org as `ARCGIS_FEATURE_LAYER_URL`, using the same client credentials. Override them with `CONCERN_POLYGONS_LAYER_URL` / `CONCERN_MARKERS_LAYER_URL`.

## Run

```bash
python app.py
# or
flask --app app run
```

Both start the server with debug mode and hot reload on (`.flaskenv` sets `FLASK_DEBUG=1`, so it applies regardless of which command you use) — the server restarts automatically when you edit a `.py` file, and templates reload on every request with no restart needed. Visit `http://127.0.0.1:5050/`, click **Sync Now** to pull the latest record from ArcGIS, then click **Generate Property Report** to produce the outlined map image, Street View photo, parcel acreage, and building footprint size.

The dev server listens on all interfaces (`FLASK_RUN_HOST=0.0.0.0` in `.flaskenv`), so when it runs inside a Docker container you can reach it from other machines at `http://<docker-host-ip>:5050/`, provided the container publishes port 5050 (e.g. `-p 5050:5050`). Debug mode exposes the Werkzeug debugger, so keep this port on a trusted LAN only — never forward it to the internet.

## Authentication and permissions

Every route except a short public list (`/info`, `/api/v1/health`, the OpenAPI document and Swagger UI, `POST /api/v1/auth/login` and `logout`, and the frontend shell and assets) needs a signed-in user. Sign-in is a same-origin, signed session cookie (`HttpOnly`, `SameSite=Lax`).

**Roles** are hierarchical: `viewer` < `editor` < `admin`. A viewer can read everything (API GETs, `/files`, `/static`, the legacy page and `/report.pdf`). Anything that changes data (PATCH, DELETE, POST) needs `editor`. `admin` currently has the same permissions as `editor`; there is no user-management API. Policy lives in one place, `auth.policy_for`, and is fail-closed: a route with no policy returns 403 to everyone, so give new routes a rule there (a test walks the URL map). Denied API requests return 401 `unauthorized` or 403 `forbidden`; legacy HTML pages redirect anonymous users to `/login?next=<path>`; `/files` and `/static` return a plain 401.

**Users** are created from the command line (there is no signup):

```bash
flask users create alice --role editor      # prompts for the password (12+ characters)
echo "a long password" | flask users create bob --role viewer --password-stdin
flask users set-password alice
flask users set-role alice admin             # effective on their next request
flask users disable alice                    # also: enable, list
```

Changing a password or disabling a user signs them out everywhere. Usernames are lowercase `[a-z0-9._-]`, up to 64 characters.

**Bootstrap admin:** set `BOOTSTRAP_ADMIN_USERNAME` and `BOOTSTRAP_ADMIN_PASSWORD` and `create_app` creates that admin if no user has the name. It never changes an existing user, so it is safe to leave set. The staging container starts with an empty database on each deploy, so staging needs these (and `FLASK_SECRET_KEY`) in `/opt/wildfire-staging/.env`.

**Settings (env):** `FLASK_SECRET_KEY` (required), `SESSION_COOKIE_SECURE` (set `true` behind HTTPS), `SESSION_LIFETIME_HOURS` (12, idle timeout), `CSRF_TRUSTED_ORIGINS` (comma-separated origins allowed to make unsafe requests besides this host), `BOOTSTRAP_ADMIN_USERNAME`, `BOOTSTRAP_ADMIN_PASSWORD`.

**CSRF:** besides `SameSite=Lax`, POST, PUT, PATCH and DELETE requests whose `Origin` (or, without it, `Referer`) is not this host or a trusted origin get 403 `csrf_failed`. Requests with neither header (curl, scripts) pass. Behind a proxy that rewrites `Host`, list the public origin in `CSRF_TRUSTED_ORIGINS`.

**Audit actor:** the audit log records the signed-in username for web requests, and `system:worker`, `system:cli`, `system:bootstrap` or `system:migration` otherwise. Scripts that write audit events should pass `db.SYSTEM_CLI`.

## JSON API

The report management app's API is mounted at `/api/v1` (package `api/`, registered by `create_app()` in `app.py`). With the server running:

- Interactive docs (Swagger UI): `http://127.0.0.1:5050/api/v1/docs`
- OpenAPI document: `http://127.0.0.1:5050/api/v1/openapi.json`
- Health check: `GET /api/v1/health` returns 200 with `{"status": "ok", ...}`, or 503 with `"status": "error"` when the database is unusable.

Conventions every endpoint follows (`/api/v1/properties` is the reference example):

- **Errors** are always JSON: `{"error": {"code": "not_found", "message": "...", "details": {...}}}`. `code` is stable (`bad_request`, `not_found`, `method_not_allowed`, `conflict`, `validation_error`, `internal_error`, `unauthorized`, `forbidden`, `invalid_credentials`, `csrf_failed`, ...); `details` is optional. Raise them with `api.errors.abort(status, message, code=None, details=None)`.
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
| `archiveReport` | `DELETE /api/v1/reports/{id}` |
| `restoreReport` | `POST /api/v1/reports/{id}/restore` |
| `regenerateReport` | `POST /api/v1/reports/{id}/regenerate` |
| `regenerateReports` | `POST /api/v1/reports/regenerate` |
| `listReportVersions` | `GET /api/v1/reports/{id}/versions` |
| `getReportVersion` | `GET /api/v1/reports/{id}/versions/{version}` |
| `listReportAuditEvents` | `GET /api/v1/reports/{id}/audit-events` |
| `exportReport` | `GET /api/v1/reports/{id}/export?format=html\|pdf` |
| `exportReportVersion` | `GET /api/v1/reports/{id}/versions/{version}/export?format=html\|pdf` |

- **List filters:** `q` (case-insensitive substring of address, parcel ID, or building ID; `%` and `_` are literal), `status` (comma-separated; archived reports are hidden unless listed), `batch_id`, `risk_rate` (case-insensitive), `total_score_min` / `total_score_max` (inclusive), `generated_from` / `generated_to` (inclusive ISO dates, UTC, latest version). Filters combine with AND. Unknown parameters and `min > max` / `from > to` are 422.
- **List sort:** `id`, `address`, `status`, `updated_at`, `generated_at`, `total_score`; default `-updated_at`, with `id` as the final tiebreaker. NULLs sort first ascending and last descending. Versions sort on `version` only (default `-version`); audit events on `id` only (default `-id`, newest first).
- **Effective values:** `risk_rate`, `total_score`, and each entry in the detail's `fields` use the override when one exists. In `fields`, `source` is the value without the override, `override` is the stored override, and `value` is what wins. `total_score` is recomputed from the effective score components. Overrides are stored but **not yet applied to the rendered report, summary sheet, or export** (that is #17), so an edited report shows its source values there.
- **Editing:** `PATCH` takes `{"overrides": {"<field>": <value> | null}}`. The editable fields are the registry in `report_fields.py` (listed in the `updateReport` schema and in each report's `fields`). A `null` clears the override. The request is all-or-nothing: if any field is unknown or invalid, the response is 422 (`details.json.overrides.<field>`) and nothing is written. Each changed field writes one `override.set` / `override.cleared` audit event; sending a value identical to the stored override, or clearing a field with no override, writes nothing. Archived reports return 409. Last write wins (no ETag). Overrides belong to the report, so they survive regeneration of new versions.
- **Archive and restore:** `DELETE` archives instead of deleting (idempotent; 409 while the report is `queued` or `generating`). `POST .../restore` returns it to `ready` if it has a version, else `draft` (409 if not archived).
- **Regeneration:** `POST .../regenerate` (optional body `{"resync": true}`, default false) queues a background job and returns 202 with the job and a `Location` header. The report moves `queued` -> `generating` -> `ready` (or `failed`, keeping its earlier versions). Errors: 404 unknown report; 409 if the report is archived, already has a queued or running job (`details.job_id`), or `resync` is requested for a non-default profile; 422 for an invalid body. `resync` first re-fetches the property's attributes from ArcGIS (default profile only). Saved overrides are never touched; they apply on top of the new version's data, and the job result lists which fields have overrides. A regeneration needs a synced feature for the property (`resync` fetches it if missing).
- **Bulk regeneration:** `POST /api/v1/reports/regenerate` with `{"report_ids": [..up to 1000], "resync": false}` queues one job per report in a single transaction and returns 202 `{enqueued: [{report_id, job_id}], skipped: [{report_id, reason, job_id?}]}`. Reports that cannot be queued are skipped, never an error, so repeating the call is safe. Reasons: `not_found`, `archived`, `active_job`, `resync_unsupported`, `batch_sync_active`.
- **Export:** `exportReport` downloads the current version and `exportReportVersion` a given one. `format=html` (default) returns `report-<id>-v<n>.zip`, which holds `report-<id>-v<n>/index.html` plus `images/` (maps, photos, logos, fonts). `format=pdf` returns `report-<id>-v<n>.pdf`, which headless Chromium prints from that same page. Both use `templates/index.html` and its stylesheet, as the on-screen report does; the export leaves out the toolbar. Exports are built per request from the stored version (the profile comes from the report or its batch), and nothing is written to `STORAGE_DIR`. They show source values; overrides are not applied yet (#17). Errors: 404 for an unknown report or version; 409 if the report has no version yet, or if the version has no stored files (output of the legacy `/generate-report` page; regenerate it through the API); 422 for another `format`; 503 when Chromium fails. The PDF needs Chromium installed (see Setup).
- **Files:** version assets are served from `STORAGE_DIR` at `/files/<storage_path>/<file>` (viewer role or above). The `assets` and `photo_urls` in a version are `null` when the version has no `storage_path`, which is the case for everything generated by the current `/generate-report` page.

### Batches (`/api/v1/batches`)

| Operation | Endpoint |
|---|---|
| `createBatch` | `POST /api/v1/batches` |
| `listBatches` | `GET /api/v1/batches` |
| `getBatch` | `GET /api/v1/batches/{id}` |
| `syncBatch` | `POST /api/v1/batches/{id}/sync` |
| `regenerateBatch` | `POST /api/v1/batches/{id}/regenerate` |
| `retryFailedBatchReports` | `POST /api/v1/batches/{id}/retry-failed` |
| `getBatchProgress` | `GET /api/v1/batches/{id}/progress` |
| `generateBatchSummary` | `POST /api/v1/batches/{id}/summary` |
| `downloadBatchSummary` | `GET /api/v1/batches/{id}/summary?format=html\|pdf` |
| `exportBatch` | `GET /api/v1/batches/{id}/export` |

- **Create:** the body has `name` (unique, 1 to 200 characters), optional `profile` (`default` or `eagle_cove`), and exactly one of `objectids` (1 to 1000 properties with a synced feature; reports are created as `draft` or attached), `filter` (the `/reports` list filters `q`, `status`, `risk_rate`, `total_score_min/max`, `generated_from/to`; at most 1000 matches) or `source: "eagle_cove_ha"` (the batch starts empty and a `sync_batch_source` job imports the layer; `profile` defaults to `eagle_cove`). Returns 201 with a `Location` header. Creation from objectids or a filter is all-or-nothing: a report that is archived or already in another batch gives 409 with `details.report_ids` and nothing is changed; unknown objectids, an empty or oversized filter, or more than one selector give 422. A report belongs to at most one batch.
- **Batch fields:** `report_count` (non-archived), `counts` (reports per status, every status present), `active_job` (the queued or running batch-level job, if any), `summary_url` (latest generated summary sheet).
- **Regenerate:** `POST .../regenerate` with an optional body `{report_ids?, statuses?, resync?}` queues a job per report (default: every non-archived report; `statuses: ["draft"]` limits it to new ones) and returns 202 with `{batch_id, enqueued, skipped}` as for `regenerateReports`. 422 if `report_ids` are not in the batch or nothing is selected.
- **Progress:** `GET .../progress` (`Cache-Control: no-store`) returns `counts`, `total`, `done` (true when nothing is queued or generating), `failures` (per failed report: `report_id`, `objectid`, `building_id`, `address`, `job_id`, `error`, `finished_at`), `active_jobs` and `batch_jobs` (the latest `sync_batch_source` and `batch_summary` jobs).
- **Retry:** `POST .../retry-failed` regenerates the failed reports only, each with the `resync` flag of its last job; 409 when nothing failed.
- **Sync:** `POST .../sync` re-imports the Eagle Cove layer (`eagle_cove` batches only). 409 while any report job in the batch is active or another batch-level job is queued or running (`details.job_id`); conversely, regeneration of the batch's reports is refused or skipped (`batch_sync_active`) while a sync is active. Features of reports that belong to another batch are not touched and are listed under `result.conflicts`.
- **Summary sheet:** `POST .../summary` (`eagle_cove` batches only) queues a `batch_summary` job that writes an immutable `STORAGE_DIR/batches/<id>/summary/<job_id>/summary.html`; `result.url` downloads it from `/files`. It shows each report's source values (latest version's attribute snapshot, else the synced feature; overrides are not applied, see #17) and is byte-identical to the sheet from `scripts/generate_eagle_cove_summary.py` for the same inputs. Reports without a version yet are counted in `result.pending`.
- **Download the summary:** `GET .../summary` returns the latest generated sheet as `batch-<id>-summary.html`, or with `format=pdf` as `batch-<id>-summary.pdf`. It returns 404 until a summary job has succeeded, and 503 when Chromium fails.
- **Export:** `GET .../export` returns `batch-<id>.zip`. The zip holds `batch-<id>/<folder>/index.html` plus `images/` for the current version of every non-archived report. `<folder>` is the BuildingID in `eagle_cove` batches and `report-<id>` otherwise; a duplicate name gets `-<report id>` appended. The zip also holds `batch-<id>/summary.html` when a summary exists, and `batch-<id>/manifest.json`. The manifest lists the included reports (`report_id`, `objectid`, `building_id`, `address`, `version`, `folder`) and the skipped ones, with `reason` `no_version` or `no_files`. Bulk export is HTML only; download PDFs per report.
- **Job results by type:** `regenerate_report`: `version`, `storage_path`, `notes`, `overrides`. `sync_batch_source`: `created`, `updated`, `conflicts` (report ids), `missing` (objectids of batch reports no longer in the layer; nothing is archived automatically), `skipped`, `duplicate_building_ids`. `batch_summary`: `storage_path`, `file`, `url`, `rows`, `pending`, `thumbnails_missing`. Stages: `sync_batch_source` `fetch`, `import`; `batch_summary` `related`, `rows`, `render`; all end with `done`.
- **Eagle Cove objectids are negative.** An Eagle Cove HA feature with layer OBJECTID `n` is stored as `features.objectid = -n` and its report has `objectid = -n`, so it can never collide with a default-layer property (ArcGIS OBJECTIDs are positive). API clients see negative `objectid`s for these reports, and `/api/v1/properties` lists the features too. `db.source_of`, `db.eagle_cove_objectid` and `db.EAGLE_COVE_SOURCE` own the encoding. An `eagle_cove` batch holds only negative objectids and a `default` batch only positive ones. Eagle Cove reports are generated with the script's lookup (ParcelID match, then point-in-polygon; nearest footprint from `EAGLE_COVE_FOOTPRINTS_GEOJSON_PATH`); per-report `resync` is 409 for them, use the batch `sync` instead.
- **End to end (Eagle Cove):** the worker needs `WILDWOODRISK_CLIENT_ID` / `WILDWOODRISK_CLIENT_SECRET` in its environment.
  1. `POST /api/v1/batches {"name": "Eagle Cove", "source": "eagle_cove_ha"}`, then poll the job in `active_job` with `getJob`.
  2. `POST /api/v1/batches/{id}/regenerate`, then poll `GET .../progress` until `done`.
  3. If `counts.failed > 0`, `POST .../retry-failed` and poll again.
  4. `POST .../summary`, poll the job, and download it with `GET .../summary` (or `result.url`).
  5. `GET .../export` for every report plus the summary in one zip, or `GET /api/v1/reports/{id}/export?format=pdf` for one report as a PDF.

  Each report's data and images are stored as a version under `STORAGE_DIR/reports/<id>/v<n>`.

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

The dev server proxies `/api`, `/files` and `/report.pdf` to Flask, so the app is same-origin as in production and needs no CORS. Point it at another backend with `VITE_BACKEND_URL=http://host:port npm run dev`. The Reports page shows "API connected" when the proxy and the API work.

### Production build

`npm run build` writes `frontend/dist/`. Flask then serves the app itself (`spa.py`) at `/reports`, `/batches`, `/jobs` and `/login` (and their sub-paths), with its bundles under `/assets/`. Without a build those paths are 404s. The legacy page at `/`, the API and `/files` are unchanged. `FRONTEND_DIST` in the Flask config overrides the build directory. New top-level client routes in `frontend/src/routes.tsx` must also be added to `spa.CLIENT_ROUTES`.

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

The login page posts to `POST /api/v1/auth/login`; `AuthProvider` loads `GET /api/v1/auth/me` and `useAuth()` returns `{ user, setUser }` (`user` is `{ id, username, role }` or `null`). Any `401` from the API sends the user to `/login?next=<page>`. There is no sign-out button or role-aware UI yet.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
cd frontend && npm test          # frontend unit tests; see "Frontend" for lint and format
```

## Fixture report (layout preview)

`scripts/generate_fixture_report.py` builds a full report from fake data with no network access or API keys: a fake assessment, parcel, building, neighbors, fire station, fire perimeter, and locations of concern (treatment polygons and hazard markers, some with photos). It runs the real Generate Report and Export Report routes, so the HTML and PDF come from the production template and PDF code.

```bash
python scripts/generate_fixture_report.py export/fixture --pages
```

This writes `export/fixture/index.html`, `report.pdf`, and `pages/page-NN.png`. `--pages` needs `pymupdf` from `requirements-dev.txt`.

The **Report preview** workflow (`.github/workflows/report-preview.yml`) builds the fixture on every PR and on every merge to `main`:

- On a PR, it also builds the base branch, compares each page with `scripts/compare_report_pages.py`, and posts a comment with the PDF link, a contact sheet of every page, and before / after / diff images for changed pages. The comment updates on each push.
- On `main`, it publishes the latest PDF and page images to `main/report-preview/` on the `pr-screenshots` branch, so there is always a current copy of the report layout.
