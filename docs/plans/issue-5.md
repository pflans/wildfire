# Report management app: architecture decisions
status: draft
audit: not-required
issue: #5 (epic #22, milestone "Report Management App")

## Open questions
- **Hosting target (#21).** SQLite + local-disk storage only work on a host with a persistent volume (a single VM, or a container platform with a mounted disk). Ephemeral-filesystem PaaS (Cloud Run, Heroku-style dynos) would force Postgres and object storage from day one. Default assumption for the doc: one host with a persistent volume running a web process and a worker process. If the owner already has a different hosting target in mind, decisions 3 and 5 change.
- **PDF export (#11).** The example deliverables in `example_reports/` are PDFs. If PDF export must be produced server-side (headless Chromium/Playwright), it runs in the worker, which affects worker image size and the deployment in #21. The doc should name the worker as the place for it and leave the renderer choice to #11. Confirm that is acceptable.

## Goal
Write a short architecture doc at `docs/architecture/report-management-app.md` that records the five decisions issue #5 asks for: frontend framework and serving, API placement, database, background jobs, and asset storage. It also records one cross-cutting decision: a single shared render path. Issues #6 to #21 then build against this doc instead of each re-deciding. Each decision is grounded in how the code works today (see "Current-state facts" below) and the epic's scale: batches of about 55 properties, a small internal team, and slow, paid, sometimes flaky external APIs. The deliverable is docs only. No source, test, or config changes.

## Out of scope
- Any code change, including the app factory, the render-path extraction, the migration tool, or the jobs table. Those belong to #6, #7, #9 and the other issues; the doc only assigns them.
- Choosing the migration tool (#6), auth mechanism and roles (#12), PDF renderer (#11), hosting provider (#21), UI component library and design system (#13/#14), and polling vs SSE (#18). The doc may state constraints on these but does not decide them.
- Editing issues #6 to #21 on GitHub. Linking the doc from those issues is a follow-up step for the implementer/orchestrator after merge (see Steps). The planner does not touch GitHub.

## Current-state facts the doc must rest on (verified)
- `app.py` builds a module-level `Flask(__name__)` and runs side effects at import: `db.init_db`, `os.makedirs("static/generated")`, `os.makedirs("export")`. It is hardcoded to `DISPLAY_OBJECTID = 54023` and a single `SYNC_WHERE_CLAUSE`.
- Generated images go to fixed filenames (`map.png`, `streetview.jpg`) in `static/generated/`, so only one report's assets can exist at a time. Cache busting uses `?t=generated_at`.
- `/export-report` renders `templates/index.html` with `is_export=True` and copies images into `export/images/`. The same template is used for the live page and the export.
- `report_builder.compute_report(lat, lon, parcel_geometry, building_geometry, image_dir, ...)` is fail-soft and writes fixed filenames (`map.png`, `streetview.jpg`, `concern_<n>_<m>.jpg`) into whatever `image_dir` it is given. That makes per-version directories cheap.
- `scripts/generate_eagle_cove_reports.py` imports `app` only to get an app context for `render_template`, and duplicates the view-building glue (`render_report_html`) that `app._build_report_view`/`_build_page_context` also implement. It uses the Eagle Cove label/group/recommendation config, while `app.py` uses the defaults. So there are already two report "profiles".
- `db.py` uses raw `sqlite3`, a new connection per call, and no WAL or busy_timeout. `init_db` applies ad-hoc `ALTER TABLE ... ADD COLUMN` checks. `property_reports` is keyed by `objectid` and overwritten on each generation.
- `config.py` reads required API keys with `os.environ[...]` at import, so any process (web or worker) needs the full environment.
- No WSGI server, Dockerfile, or Procfile exists yet. Dependencies are plain Flask with no extensions.

## Design (content of the doc)

Target length is about 2 to 3 pages. Format: a short context section, then one ADR-style block per decision with the fields **Decision / Options considered / Why / Consequences / Revisit when**. Keep each block to roughly 10 to 20 lines.

### Doc outline
1. Context and constraints: the facts above in 5 to 8 bullets, plus scale assumptions.
2. Overview diagram (ASCII): browser → Flask (SPA static + `/api/v1` + authenticated asset route + server-rendered preview) → SQLite (WAL) ← worker process → external APIs; `STORAGE_DIR` on a persistent volume shared by web and worker.
3. Decisions D1 to D6 (below).
4. Mapping to milestone issues.
5. Revisit triggers summary: one consolidated list.

### D1. Frontend: React + TypeScript + Vite SPA, served by Flask from the same origin
- Options: (a) React/TS/Vite SPA served by Flask; (b) separate frontend deployment (own origin); (c) server-rendered Jinja + htmx; (d) Vue/Svelte.
- Decision: (a). In prod, `vite build` output is served by Flask with a catch-all route that returns `index.html` for client routes, excluding `/api/`. In dev, the Vite dev server proxies `/api` and the asset routes to Flask.
- Why: the epic needs rich interactive screens: a filterable table, an override-vs-source editor with dirty-state warnings, live job progress, and a version diff (#15, #17 to #19). A typed client generated from the OpenAPI spec (#7/#14) pays off with TS. Same origin means session cookies just work, no CORS (#7 task becomes "not needed"), and one deployable (#21). React is chosen over Vue/Svelte for ecosystem and hiring familiarity, not technical necessity. State this honestly.
- Rejected (c) htmx: least new tooling and reuses Jinja, but the editor/diff/progress screens become awkward. Note it as the credible alternative if the team strongly prefers to stay Python-only.
- **Report preview is not reimplemented in React.** #16 requires "preview matches the exported report" and #11 requires "exports match on-screen styling". So the preview is the existing Jinja `index.html` rendered server-side by a Flask route (e.g. `/reports/<id>/versions/<v>/preview`) and embedded in an iframe. One template therefore drives preview, HTML export, and PDF export.
- Consequences: Node is needed at build time (CI #20, deploy #21). Flask must not shadow SPA routes. The iframe preview route is auth-protected like the API.
- Revisit when: the frontend needs independent deploy cadence or a separate team owns it. Then move to a separate origin and add CORS plus token auth.

### D2. API: `/api/v1` blueprint inside the existing Flask app, via an app factory
- Options: (a) blueprint in the existing app; (b) new service (FastAPI or a separate Flask app); (c) keep adding routes to `app.py`.
- Decision: (a). Introduce `create_app(config)` and move the import-time side effects (`init_db`, `makedirs`) into it, so tests, the worker, and scripts can build an app without touching real paths. The legacy single-property routes (`/`, `/sync`, `/generate-report`, `/export-report`) stay working until the new UI replaces them. #22 says to keep single-report export.
- Why: all domain code (`report_builder`, `db`, `arcgis_client`, templates) is in-process Python. A second service would need either a shared library or an RPC hop for no scaling benefit at this size. FastAPI's typing/OpenAPI is attractive but would mean running two web frameworks or a rewrite. OpenAPI for Flask can be done with a lightweight extension (choice left to #7).
- Consequences: #7 owns the app factory, error format, and pagination conventions. The worker imports the same package and calls `create_app()` to get a context for template rendering. That replaces the `from app import app` hack in the script.
- Revisit when: a non-web consumer needs the API at a scale or availability that differs from the UI, or the team grows enough that separate deployables help.

### D3. Database: stay on SQLite (WAL, busy_timeout) with a real migration tool
- Options: (a) SQLite hardened; (b) Postgres now.
- Decision: (a). Enable `journal_mode=WAL` and a `busy_timeout` (e.g. 5 s) on every connection. Keep transactions short, and never hold one open across an external API call. Replace the `ALTER TABLE` checks with a migration tool; #6 picks it (Alembic or a minimal versioned-SQL runner both fit raw `sqlite3`). Do not mandate an ORM.
- Why: hundreds of rows, a handful of users, and one web process plus one worker is well within SQLite's single-writer limits under WAL. There is zero ops cost and the backup is a file copy (`sqlite3 .backup`). The existing code and tests are all raw `sqlite3`.
- Consequences: the web and worker processes must share one local disk; SQLite on network filesystems is unsafe. Write SQL that stays portable (no SQLite-only tricks beyond what the migration tool handles) to keep the move to Postgres cheap. Backups are a #21 task.
- Revisit when (explicit triggers): more than one host needs to write; "database is locked" errors show up in logs despite busy_timeout; the hosting target has no persistent disk; concurrent workers > ~4; or the need for features like full-text search across many communities or row-level security.

### D4. Background jobs: durable `jobs` table in SQLite + separate worker process
- Options: (a) in-process thread/ThreadPoolExecutor; (b) RQ + Redis; (c) Celery + Redis/RabbitMQ; (d) DB-backed jobs table + worker process.
- Decision: (d). The worker is a separate long-running process (e.g. `python -m worker`) that polls the `jobs` table. It claims a job atomically (`UPDATE ... SET status='running', worker_id=?, heartbeat_at=? WHERE id=? AND status='queued'` inside `BEGIN IMMEDIATE`), runs it, and records progress, error, and attempt count. The default concurrency is 1, configurable to a small number, because the external APIs are paid and rate-limited. A partial unique index enforces at most one active (`queued`/`running`) job per report (#9 "prevent duplicate concurrent jobs"). A stale-heartbeat sweep requeues or fails jobs from a crashed worker. Retries use bounded attempts with backoff, and only for errors classified as transient.
- Why: jobs survive restarts and are inspectable with plain SQL. Job state lives in the same DB as report status, so a status change and the matching job update can commit atomically. No Redis to run. Batch progress (#10) is a `GROUP BY status` query.
- Rejected (a): jobs are lost on restart or deploy, run once per gunicorn worker (duplicate execution), and tie long external calls to the web process. Rejected (c): too much operational weight for this scale.
- Upgrade path: RQ + Redis, if throughput or scheduling needs outgrow polling. Keep the job payload a small JSON (`{report_id, resync: bool}`) and the handler a plain function so the swap is mechanical.
- Consequences: two processes to run (#21). The worker needs the full `config` env. Polling interval (about 1 to 2 s) bounds job-start latency. The frontend polls `GET /api/v1/jobs/{id}`; SSE is optional (#18).
- Revisit when: more than one worker host; job volume in the thousands per day; need for scheduled/cron jobs or priorities beyond simple ordering.

### D5. Storage: local filesystem under configurable `STORAGE_DIR`, per-version directories, behind a thin interface
- Options: (a) keep `static/generated` with fixed names; (b) local `STORAGE_DIR` outside `static/`, per-version paths; (c) S3-compatible object storage now.
- Decision: (b). Layout: `STORAGE_DIR/reports/<report_id>/v<version>/images/...` (whatever `compute_report` writes, unchanged) plus exports (`.../export/index.html`, PDF, batch zips under `STORAGE_DIR/batches/<batch_id>/`). Assets are served by an authenticated Flask route (e.g. `/files/reports/<id>/v<n>/<path>`), not `/static`, so #12 permissions apply. Version directories are immutable once the version is `ready`, so they can be cached aggressively and need no `?t=` cache busting. The worker writes into a temp dir and renames it into place when complete. That way a failed generation never leaves a half-written version.
- Interface: a small module (`storage.py`) with roughly `version_dir(report_id, version)`, `open/read`, `url_for_asset(...)`, and `delete_version(...)`. Swapping in S3 later means implementing the same functions and serving via presigned URLs.
- Why: `compute_report` already takes `image_dir` and writes relative fixed filenames, so per-version directories need no change to `report_builder`. Volume is small (about 55 reports × a few MB × versions). Keeping files out of `static/` stops them being public and stops them colliding.
- Consequences: storage shares the persistent volume with SQLite and goes into the same backup (#21). Retention for old versions is undecided; note it as future work, with a manual "archive" in #8 for now.
- Revisit when: there are multiple web/worker hosts, the disk is ephemeral, or exports need to be shared by URL outside the app.

### D6. One shared render path (cross-cutting)
- Decision: extract the "DB row(s) + profile → template context → HTML" glue into one module (e.g. `report_render.py`). It is currently duplicated between `app._build_report_view`/`_build_page_context`/`export_report` and `scripts/generate_eagle_cove_reports.render_report_html`. The app preview, worker, HTML/PDF export, and remaining scripts all call it. The default vs Eagle Cove label/group/recommendation config becomes a named "report profile" stored on the batch/report (#6).
- Why: without it, the #16/#11 "preview matches export" criteria are enforced only by convention.
- Ownership: #9 (worker needs it first), with #11 consuming it. Must be behaviour-preserving. Existing `test_app.py` and `test_generate_eagle_cove_reports.py` must pass unchanged, and output HTML should be byte-identical or diffed on a sample report. **Because it touches report generation, the implementing issue's plan must set `audit: required`.** The architecture doc should say so.

### Mapping to milestone issues (section in the doc)
A table with one line per issue saying what the doc fixes for it:
- #6: SQLite + migration tool (choose); report versions map 1:1 to storage dirs; `jobs` table with partial unique index; report profile on batch/report; WAL/busy_timeout in `get_connection`.
- #7: app factory, `/api/v1` blueprint, same-origin so no CORS, OpenAPI tooling choice, health check also reports worker heartbeat.
- #8: asset URLs come from the storage interface; archive instead of delete.
- #9: jobs table + worker process, claim/heartbeat/retry semantics, one active job per report, D6 render extraction.
- #10: batches are rows that fan out to per-report jobs; progress is a status aggregate; summary sheet is a job.
- #11: exports are written to `STORAGE_DIR` by the worker via the shared render path; PDF renderer runs in the worker.
- #12: same-origin session cookies are the natural fit; the asset route and preview route are protected too.
- #13/#14: React + TS + Vite; the preview is an iframe of the server-rendered report, so the design system does not restyle the report itself.
- #15 to #19: consume `/api/v1`; job progress by polling first.
- #20: CI needs Python + Node; worker tests run the handler synchronously against a temp DB/`STORAGE_DIR`.
- #21: host with a persistent volume; processes: gunicorn web + worker; backups of DB file + `STORAGE_DIR`; Node only at build time.

### Alternatives rejected for the doc itself
- One long design doc per subsystem: rejected. The issue asks for "short", and the detailed design belongs in each sub-issue's plan.
- Putting it under `docs/superpowers/`: rejected. That folder holds per-feature specs/plans. Architecture is long-lived, so `docs/architecture/` it is.

## Steps
1. Write `docs/architecture/report-management-app.md` following the outline and D1 to D6 above. Keep it short: aim for about 250 lines or fewer, prefer bullets, include the ASCII diagram and the issue mapping table. Files: docs/architecture/report-management-app.md
2. (Optional, same PR) Add a one-line pointer to the doc in `README.md` under an appropriate heading. Files: README.md. It can run in parallel with step 1 since the files are separate.
3. Open the PR with `## Screenshots` containing `No visual changes` (docs only, per CLAUDE.md).
4. After merge, as an orchestrator task rather than in the PR, comment on or edit #6 to #21 to link the doc. This satisfies the acceptance criterion "other milestone issues reference it". Commenting on each issue is the least invasive way.

## Done criteria
- [ ] `docs/architecture/report-management-app.md` exists and contains exactly one section for each of D1 (frontend + serving), D2 (API placement), D3 (database), D4 (jobs), D5 (storage), and D6 (shared render path).
- [ ] Each decision section states the decision, the options considered (at least 2), the rationale, the consequences, and at least one concrete "revisit when" trigger.
- [ ] D3 lists explicit Postgres triggers. D4 explicitly rejects in-process threads and names RQ as the upgrade path. D5 names `STORAGE_DIR`, per-version layout, an authenticated serving route, and the storage interface.
- [ ] The doc states that report preview reuses the server-rendered Jinja template (iframe) rather than a React reimplementation.
- [ ] The doc states that D6 implementation touches report generation and requires `audit: required` in the implementing issue's plan.
- [ ] The doc contains a mapping that mentions every issue #6 through #21.
- [ ] The doc lists the open questions (hosting persistence assumption, PDF renderer location) as assumptions with their impact if wrong.
- [ ] Factual claims about current code (fixed filenames in `static/generated`, `DISPLAY_OBJECTID`, ad-hoc `ALTER TABLE`, duplicated render glue in `scripts/generate_eagle_cove_reports.py`) match the code at the time of merge.
- [ ] No files other than the doc (and optionally `README.md`) are changed. `git diff --stat origin/main` shows only docs.
- [ ] Full test suite (`pytest`) still passes. This is trivial, since no code changes.
- [ ] No grounding thresholds loosened (n/a: no code touched).
- [ ] PR description has `## Screenshots` with `No visual changes`.
- [ ] After merge: each of #6 to #21 links to the doc.

## Risks
- **Hosting assumption wrong.** If #21 lands on an ephemeral-disk platform, D3 and D5 both flip. Mitigation: the doc states the assumption up front, and the storage interface plus portable SQL keep the flip cheap. We'd notice when #21 picks a host.
- **SQLite locking under worker + web writes.** Mitigated by WAL, busy_timeout, short transactions, and never holding a transaction across external calls. We'd notice "database is locked" errors in logs. That is listed as a revisit trigger.
- **Preview/export drift** if D6 is skipped and the React app starts rendering report content itself. The doc makes the iframe preview and shared render path explicit, and #16's acceptance test (preview == export) catches drift.
- **Doc grows into a full design spec**, against the issue's "short". Keep detailed designs in each sub-issue's plan; the doc only fixes the decisions and constraints.
- **Overreach into sibling decisions** (migration tool, auth, PDF renderer). The doc states constraints only and names the owning issue.
