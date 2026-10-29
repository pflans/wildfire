# Report management app: architecture

Status: proposed (accepted when merged). Issue #5 (epic #22, milestone "Report Management App").

This doc records the high-level decisions for the report management app. Issues #6 to #21 build against it. Detailed designs belong in each issue's own plan, not here.

## Context

How the code works today:

- `app.py` creates a module-level `Flask(__name__)` and runs side effects at import time (`db.init_db`, `os.makedirs` for `static/generated` and `export`). It shows one hardcoded property (`DISPLAY_OBJECTID`) and syncs with one hardcoded `SYNC_WHERE_CLAUSE`.
- Generated images use fixed filenames (`map.png`, `streetview.jpg`, ...) in `static/generated/`, so only one report's images can exist at a time.
- `templates/index.html` renders both the live page and the HTML export (`is_export=True`).
- `report_builder.compute_report(..., image_dir, ...)` wraps each external lookup so one failure does not stop the rest. It writes fixed filenames into whatever `image_dir` it is given and returns paths relative to the report's `index.html` (`images/map.png`), so the HTML must sit next to `images/`.
- `scripts/generate_eagle_cove_reports.py` and `scripts/generate_eagle_cove_summary.py` import `app` only to get a template context. `render_report_html` in the project script repeats the view-building glue in `app._build_report_view` and `app._build_page_context`, with Eagle Cove labels and groups instead of the defaults.
- `db.py` uses raw `sqlite3` with a new connection per call, no WAL, and ad-hoc `ALTER TABLE` checks in `init_db`. `property_reports` has one row per `objectid`, overwritten on each generation.
- `config.py` reads the required API keys at import time, so every process needs the full environment.

Scale: projects of about 55 properties, a small internal team, and slow, paid external APIs that sometimes fail (ArcGIS, Azure Maps, Google Street View, GPXZ).

Assumptions. If one turns out wrong, revisit the listed decisions.

- **The host has a persistent disk** (one VM, or a container with a mounted volume), shared by the web and worker processes. If #21 picks a platform with an ephemeral disk, D3 and D5 change to Postgres and object storage.
- **Server-side PDF export runs in the worker.** The deliverables in `example_reports/` are PDFs. #11 picks the renderer.

## Overview

```
browser ──> Flask (one process group, one origin)
              ├── SPA static files (React build)
              ├── /api/v1/...            JSON API (blueprint)
              ├── /reports/.../preview   server-rendered report (Jinja)
              └── /files/...             authenticated asset route
                     │            │
                     ▼            ▼
               SQLite (WAL)   STORAGE_DIR      <- persistent volume
                     ▲            ▲
                     │            │
              worker process ─────┘ ──> external APIs
```

## D1. Frontend: React + TypeScript + Vite SPA, served by Flask

- **Decision:** a React + TypeScript SPA built with Vite. In production, Flask serves the build output, with a catch-all route that returns `index.html` for client routes (not for `/api/`). In development, the Vite dev server proxies `/api`, `/files`, and the preview routes to Flask.
- **Options considered:** (a) SPA served by Flask; (b) SPA deployed separately on its own origin; (c) Jinja + htmx; (d) Vue or Svelte.
- **Why:** the editor (source vs override, unsaved-change warnings), live job progress, and version diff (#17 to #19) are interactive enough to justify a SPA. A typed client generated from the OpenAPI spec (#7, #14) fits TypeScript. One origin means session cookies work without CORS, and there is one thing to deploy. React over Vue or Svelte is for ecosystem familiarity, not a technical need. htmx is the credible alternative if the team wants to stay Python-only, but the editor and diff screens are awkward in it.
- **The report preview is not rebuilt in React.** A Flask route renders the existing `index.html` template server-side, and the SPA shows it in an iframe. One template then drives preview, HTML export, and PDF export, which is what #16 ("preview matches export") and #11 ("export matches on-screen styling") need.
- **Consequences:** Node is needed at build time (#20, #21). Flask routes must not shadow SPA routes. The preview route is protected like the API.
- **Revisit when:** the frontend needs its own release cadence or a separate team owns it. Then move it to its own origin and add CORS and token auth.

## D2. API: `/api/v1` blueprint in the existing Flask app

- **Decision:** add a `create_app(config)` app factory and register an `/api/v1` blueprint. Move the import-time side effects (`init_db`, `makedirs`) into the factory. Keep the legacy routes (`/`, `/sync`, `/generate-report`, `/export-report`) working until the new UI replaces them; the epic requires single-report export to keep working.
- **Options considered:** (a) blueprint in the existing app; (b) new service (FastAPI or a second Flask app); (c) keep adding routes to `app.py`.
- **Why:** all domain code (`report_builder`, `db`, `arcgis_client`, templates) is in-process Python. A second service would need a shared library or an RPC hop and gives no scaling benefit at this size. FastAPI's typing and OpenAPI support are attractive, but they mean two frameworks or a rewrite. A light Flask extension can produce OpenAPI (#7 picks it).
- **Consequences:** #7 owns the factory, error format, and pagination. The worker and scripts call `create_app()` to render templates, which replaces `from app import app`.
- **Revisit when:** another consumer needs the API with different scaling or availability than the UI, or the team grows enough that separate deployables help.

## D3. Database: stay on SQLite, hardened, with a real migration tool

- **Decision:** keep SQLite. Set `journal_mode=WAL` and a `busy_timeout` (for example 5 s) on every connection. Keep transactions short and never hold one open across an external API call. Replace the `ALTER TABLE` checks with a migration tool; #6 picks it (Alembic, or a small versioned-SQL runner). No ORM is required.
- **Options considered:** (a) SQLite, hardened; (b) Postgres now.
- **Why:** hundreds of rows, a few users, one web process and one worker are well inside SQLite's single-writer limits under WAL. There is nothing to operate, and a backup is `sqlite3 .backup`. The existing code and tests use raw `sqlite3`.
- **Consequences:** web and worker must share one local disk; SQLite on a network filesystem is not safe. Keep SQL portable so a later move to Postgres is cheap. #21 owns backups.
- **Revisit when (move to Postgres):** more than one host must write; "database is locked" errors appear despite `busy_timeout`; the host has no persistent disk; more than about 4 concurrent workers are needed; or features such as full-text search across many communities or row-level security are needed.

## D4. Background jobs: `jobs` table in SQLite and a separate worker process

- **Decision:** a long-running worker process (for example `python -m worker`) polls a `jobs` table every 1 to 2 s. It claims a job atomically inside `BEGIN IMMEDIATE` (`UPDATE jobs SET status='running', worker_id=?, heartbeat_at=? WHERE id=? AND status='queued'`), runs it, and records progress, errors, and the attempt count. Default concurrency is 1, configurable to a small number, because the external APIs are paid and rate-limited. A partial unique index allows at most one active (`queued` or `running`) job per report, for jobs that have a `report_id`; project-level jobs such as the summary sheet (#10) use the same rule keyed on `project_id`. Each job has a timeout. A sweep requeues or fails jobs whose heartbeat is stale after a worker crash or timeout. Only errors classed as transient are retried, with bounded attempts and backoff.
- **Options considered:** (a) in-process thread or `ThreadPoolExecutor`; (b) RQ + Redis; (c) Celery + Redis or RabbitMQ; (d) DB-backed jobs table + worker process.
- **Why:** jobs survive restarts and can be inspected with plain SQL. Job state is in the same database as report status, so a status change and its job update commit together. There is no Redis to run. Project progress (#10) is a `GROUP BY status` query.
- **Rejected:** in-process threads lose jobs on restart or deploy, and a background poller started with the app runs once per gunicorn worker (duplicate execution). Threads also tie slow external calls to the web process. Celery is too heavy for this scale.
- **Upgrade path:** RQ + Redis, if throughput or scheduling outgrow polling. Keep the job payload a small JSON object (`{"report_id": ..., "resync": true}`) and the handler a plain function, so the swap is mechanical.
- **Consequences:** two processes to run (#21), both with the full `config` environment. The poll interval sets job start latency. The frontend polls `GET /api/v1/jobs/{id}`; SSE is optional (#18).
- **Revisit when:** more than one worker host; thousands of jobs per day; or scheduled jobs or priorities beyond simple ordering are needed.

## D5. Storage: local `STORAGE_DIR`, one directory per report version

- **Decision:** store generated files under a configurable `STORAGE_DIR` outside `static/`:
  - `STORAGE_DIR/reports/<report_id>/v<version>/images/...`: whatever `compute_report` writes, unchanged, plus the copied static report assets (logos, diagrams).
  - `STORAGE_DIR/reports/<report_id>/v<version>/index.html` and `report.pdf`: the exports, next to `images/` so the relative `images/...` paths work as they do in `export/` today. A downloadable export is a zip of the version directory.
  - `STORAGE_DIR/projects/<project_id>/`: project zips and summary sheets.

  An authenticated Flask route (for example `/files/reports/<id>/v<n>/<path>`) serves the files, not `/static`, so #12 permissions apply. A version directory never changes after the version is `ready`, so it can be cached and needs no `?t=` cache busting. The worker writes into a temporary directory and renames it into place when done, so a failed generation never leaves a half-written version.
- **Interface:** a small `storage.py` module with functions such as `version_dir(report_id, version)`, `open_file(...)`, `asset_url(...)`, and `delete_version(...)`. Moving to S3 later means reimplementing these functions and serving presigned URLs.
- **Options considered:** (a) keep `static/generated` with fixed filenames; (b) local `STORAGE_DIR` with per-version directories; (c) S3-compatible object storage now.
- **Why:** `compute_report` already takes `image_dir` and writes fixed relative filenames, so per-version directories need no change to `compute_report`. The preview route rewrites the relative `images/...` paths to `/files/...` URLs inside the shared render path (D6), the same way `app.py` uses `is_export` today. Volume is small (about 55 reports, a few MB each, times versions). Files outside `static/` are not public and do not overwrite each other.
- **Consequences:** storage shares the persistent volume and the backup with SQLite (#21). Retention of old versions is future work; #8 provides manual archiving for now.
- **Revisit when:** multiple web or worker hosts, an ephemeral disk, or exports must be shared by URL outside the app.

## D6. One shared render path

- **Decision:** move the "database rows + profile → template context → HTML" glue into one module (for example `report_render.py`). The preview route, worker, HTML and PDF export, and the remaining scripts all call it. The default and Eagle Cove label, group, and recommendation settings become a named **report profile**, stored on the project or report (#6).
- **Options considered:** (a) one shared module; (b) keep separate copies in `app.py` and the scripts.
- **Why:** with separate copies, "preview matches export" (#16, #11) holds only by convention.
- **Owner:** #9, because the worker needs it first; #11 uses it too. The change must keep behavior the same: `test_app.py` and `test_generate_eagle_cove_reports.py` pass unchanged, and output HTML for a sample report is identical or its diff is reviewed. **This touches report generation, so the plan for that issue must set `audit: required`.**
- **Revisit when:** a report type needs a different template rather than a different profile.

## D7. Overrides apply at generation, as a per-version snapshot

- **Decision:** saved overrides stay keyed on the report (#6). When a version is created, `db._insert_version` copies the report's overrides into `report_versions.overrides_json` (migration 3), next to the attribute snapshot. The render path (`report_render.version_bundle`) and the summary sheet apply that snapshot with `report_fields.apply`. So the preview, HTML and PDF export, project zip, and summary sheet all show the edits from the next regeneration on (#89).
- **Options considered:** (a) snapshot at generation; (b) apply the report's current overrides at render time.
- **Why:** a version is immutable (D5): its preview and exports must not change after it is `ready`, and older versions must keep rendering as they were generated. Applying current overrides at render time would change every past version on each edit. The editor already asks the user to regenerate after a save that affects the report (#64).
- **Derived values:** the renderer builds the total score, the score breakdown, the score labels and colors, and the assessment recommendations from the attributes after the overrides are applied, so they follow edited inputs. `risk_rate` is entered by the assessor and is not derived from the scores, so an edit to it is shown as entered and does not change the scores. `notes` is internal and is never shown in the report. The item rows of an assessment section are not editable, so an edited section score (`score_z1` and the others) replaces that section's total and its place in the score breakdown, but the item rows keep their source scores. Version fields (parcel size, slope, WUI zone, fire station) replace the generated values in the report view.
- **Consequences:** an edit is not visible in the output until the report is regenerated. The cover image choice (#114) follows the same rule: it is kept on the report, and each version copies the selected upload into its own files. Versions created before migration 3 have no snapshot and render their source values. The reports list and report detail API show the current effective values (override wins) right away.

## What this means for each issue

| Issue | What this doc fixes |
|---|---|
| #6 Data model | SQLite with WAL and `busy_timeout`; choose the migration tool; each report version maps to one storage directory; `jobs` table with a partial unique index; report profile on project or report. |
| #7 API foundation | `create_app()` factory; `/api/v1` blueprint; same origin, so no CORS; choose OpenAPI tooling; health check includes worker heartbeat. |
| #8 Reports API | Asset URLs come from `storage.py`; archive instead of delete. |
| #9 Regeneration and jobs | `jobs` table and worker process; claim, heartbeat, and retry rules; one active job per report; owns the D6 render extraction (`audit: required`). |
| #10 Project operations | A project fans out to one job per report; progress is a status aggregate; the summary sheet is a job. |
| #11 Export | The worker writes exports to `STORAGE_DIR` through the shared render path; the PDF renderer runs in the worker. |
| #12 Auth | Same-origin session cookies fit best; the preview and `/files` routes are protected too. |
| #13 UI/UX | The report preview is the server-rendered report in an iframe; the design system covers the app shell, not the report. |
| #14 Frontend setup | React + TypeScript + Vite; Vite dev proxy to Flask; production build served by Flask. |
| #15 Reports list | Uses `/api/v1` list endpoints. |
| #16 Report detail | Preview is an iframe of the server-rendered preview route. |
| #17 Editor | Edits go through `/api/v1`; overrides are stored apart from source data (#6). |
| #18 Job progress | Poll `GET /api/v1/jobs/{id}`; SSE optional. |
| #19 History | Versions and audit log from `/api/v1`; each version's files live in its own directory. |
| #20 Testing and CI | CI needs Python and Node; worker tests run the handler synchronously against a temporary database and `STORAGE_DIR`. |
| #21 Deployment | Host with a persistent volume; gunicorn web process plus worker process; back up the database file and `STORAGE_DIR`; Node at build time only. |

## When to revisit

- More than one host must write to the database or storage: move to Postgres (D3), object storage (D5), and possibly RQ (D4).
- The host has an ephemeral disk: Postgres and object storage from day one.
- "database is locked" errors in logs despite `busy_timeout`, more than about 4 concurrent workers, or a need for full-text search or row-level security: Postgres.
- Thousands of jobs per day, or scheduled or prioritized jobs: RQ + Redis.
- The frontend needs its own deploy cadence or team: separate origin, CORS, token auth.
- Exports must be shared by URL outside the app: object storage with presigned URLs.
- Another consumer needs the API with different scaling or availability than the UI: split out a service (D2).
- A report type needs a different template, not just a different profile: extend the shared render path (D6).
