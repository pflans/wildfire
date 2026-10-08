# Report regeneration API and background jobs
status: approved
audit: required
issue: #9 (epic #22, milestone "Report Management App")

## Open questions (resolved: defaults accepted)
All three defaults below are accepted: defer D6 to #11, defer the worker health entry to #21 with no migration, and return `409` for duplicate enqueues.

- **D6 render extraction (`report_render.py`).** The architecture doc assigns the shared render path to #9 "because the worker needs it first". In this plan the worker does not render HTML. It produces data and images (the issue's "asset generation"). HTML and PDF export in the worker is #11. Default: **defer D6 to #11**, its first real consumer, and keep this PR off `app.py`'s render code and `templates/`. If the owner wants D6 in #9 anyway, add it as a separate step that leaves the HTML output byte-identical. That step would carry its own audit.
- **Worker heartbeat in `/api/v1/health`.** #7 left a `worker` health entry to #9. A real worker heartbeat needs somewhere to store it. The `jobs` table only has per-job heartbeats, and adding a `workers` table means migration 3. Existing tests pin the migration count at 2 (`tests/test_migrations.py:280,299,458`), and the rules forbid modifying existing tests. Default: **defer the health entry to #21 (deployment)** and add no schema change in #9. If it is wanted now, the owner has to accept migration 3 and updating those three assertions.
- **Duplicate enqueue response.** Default: `409 conflict` with `details: {"job_id": <active id>, "status": ...}`, so the UI (#18) can attach to the running job. The alternative is to return the existing job with `200`. That is friendlier, but it hides the fact that the request did nothing. Confirm the default.

## Goal
Regenerate a report asynchronously, following decision D4 in `docs/architecture/report-management-app.md`: jobs live in the SQLite `jobs` table (#6), and a separate worker process (`python -m worker`) polls it. `POST /api/v1/reports/{id}/regenerate` writes a `queued` job, moves the report to `queued`, and returns `202` with the job. The worker claims the job atomically and sets the report to `generating`. It can optionally re-sync the property's attributes from ArcGIS first. It then locates the parcel and building, runs `report_builder.compute_report` into a staging directory, and in one transaction moves that directory to `STORAGE_DIR/reports/<id>/v<n>` and inserts version `n` with `storage_path` set. The report goes to `ready`. Saved user edits (`report_overrides`, which are keyed on the report) are left unchanged, so the effective values from #8 are now overrides applied on top of the fresh source data. `GET /api/v1/jobs/{id}` exposes status, progress, attempts, the result (new version and notes), and the error. Jobs have a wall-clock timeout and a heartbeat. Transient failures are retried with backoff up to `max_attempts`. Stale jobs left by a crashed worker are requeued or failed. The existing partial unique index allows at most one active job per report. Acceptance: regenerating creates a new version, and the report moves through `queued → generating → ready` (or `→ failed`).

## Out of scope
- **D6 render extraction, HTML/PDF export in the worker** (#11; see Open questions). `report_builder.py`, `templates/`, and the legacy routes in `app.py` are unchanged.
- **Rendering overrides into the page** (#17). Overrides are applied as effective values in the API (#8), as they are today.
- **Batch fan-out and the batch summary job** (#10). The worker's handler registry is where #10 adds `regenerate_batch` and the summary sheet.
- **Job cancellation**, priorities, scheduling, SSE progress (#18 may poll), and listing jobs (`GET /api/v1/jobs`, `GET /reports/{id}/jobs`).
- **Worker health entry** (see Open questions) and any schema migration. All job state fits the existing #6 `jobs` columns.
- **Re-sync for non-`default` profiles.** Eagle Cove data comes from a different layer (`EAGLE_COVE_HA_LAYER_URL`) and footprint source, and its reports are not in the DB today. A resync request for such a report gets `409`. Plain regeneration of any report that has a synced `features` row is allowed.
- **Per-request `timeout=` on the external clients** (`mapping`, `streetview`, `arcgis_client` have none). The job-level timeout covers hangs. Adding per-call timeouts touches generation modules and is a separate change.
- **Refactoring `app.generate_report`** to use the new module. `tests/test_app.py` patches `app.geometry`/`app.arcgis_public`, so routing the legacy route through a new module would break existing tests. The roughly 25-line parcel/building lookup is copied, and a follow-up should delete the legacy route.
- More than one worker thread per process. Concurrency means running more worker processes; the claim is atomic, so this is safe. The default deployment runs one (D4).
- Enforcing a status transition table in `set_report_status` (it stays generic). The job helpers perform the lifecycle transitions themselves.

## Design

### Module layout
```
db.py            job helpers (enqueue, claim, heartbeat, progress, complete, fail/retry, sweep); save_report(storage_path=)
storage.py       write side, Flask-free: version_relpath, staging_dir, promote, discard
config.py        JOB_* settings
generation.py    regenerate_report handler: resync, locate, compute_report, save (new; imports report_builder)
worker.py        poll loop, claim, heartbeat thread, timeout, retry classification, CLI (new)
api/jobs.py      GET /api/v1/jobs/{id} (new)
api/reports.py   POST /api/v1/reports/{id}/regenerate
api/__init__.py  register jobs.blp
README.md        endpoints, worker command, JOB_* settings
```
`db.py` keeps no import of `report_builder` or `config` (the #8 fix). Only `generation.py` and `worker.py` import `config`, `report_builder`, and the API clients. `worker.py` must not import `app` (importing it calls `create_app()` at module load).

### Job row conventions (existing #6 table, no migration)
- `type = 'regenerate_report'`, `report_id` set, `batch_id` = the report's batch, `payload_json = {"resync": bool}`.
- `progress_json` = `{"stage": str, "completed": int, "total": int}`. Stages are `resync` (only when requested), `locate`, `compute`, `save`, then `done`. On success the stage is `done` and the object also carries `"result": {"version": n, "storage_path": "...", "notes": [...], "overrides": [field, ...]}`. The table has no `result_json` column, and adding one would need a migration (see Open questions). The API splits `result` out into its own key.
- `attempts` is incremented at claim. `max_attempts` keeps the table default of 3. `run_after` holds the backoff time. `error` holds the last error message (kept on retry and cleared on success). `started_at` is the first claim and `finished_at` the terminal transition.
- All timestamps use `db._now()` UTC ISO strings, so `run_after <= ?` compares correctly as text.

### Report and job lifecycle
| Event | job.status | report.status | audit events (same txn) |
|---|---|---|---|
| enqueue | `queued` | → `queued` | `job.enqueued` {job_id, resync}, `report.status_changed` {from, to, job_id} |
| claim | `running` (attempts+1, worker_id, heartbeat_at) | → `generating` | `report.status_changed` |
| success | `succeeded` | → `ready` | `version.created` {version, job_id}, `report.status_changed` |
| transient failure, attempts < max | `queued`, `run_after` = now + backoff, worker_id NULL | → `queued` | `job.retry_scheduled` {job_id, attempt, error, run_after}, `report.status_changed` |
| non-transient failure, or attempts exhausted | `failed` | → `failed` | `job.failed` {job_id, attempt, error}, `report.status_changed` |
| stale heartbeat (sweep) | same as the two rows above, with error `"worker stopped responding"` | same | same |

Every write after the claim checks that the job is still `status='running' AND worker_id=?`. If it is not (the lease was lost to the sweep), the call raises `db.ConflictError`, and the worker discards its staging directory without writing anything. A `failed` report keeps all its earlier versions, and the latest version stays the one that is served.

### `db.py` additions
- `JOB_TYPES = ("regenerate_report",)`.
- `save_report(..., *, actor=None, storage_path=None)`: the existing body moves into a conn-level `_insert_version(conn, objectid, data, storage_path, actor, extra_details=None) -> (report_id, version)`. `save_report` keeps its exact behavior and return value. The only change is that `storage_path` is no longer hard-coded NULL.
- `enqueue_regeneration(db_path, report_id, resync=False, actor=None) -> sqlite3.Row` (the job). Runs in one `BEGIN IMMEDIATE`. A missing report raises `NotFoundError`. `archived` raises `ConflictError("Report <id> is archived.")`. If `resync` is set and the effective profile is not `'default'`, it raises `ConflictError`. If an active job already exists, it raises `ActiveJobError(ConflictError)` carrying `.job` (the active row). The code checks with a SELECT first, and an `IntegrityError` from `jobs_one_active_per_report` maps to the same error, which covers the race. On success it inserts the job, sets the report to `queued`, and writes the audit events.
- `get_job(db_path, job_id) -> Row | None`.
- `claim_next_job(db_path, worker_id, now=None) -> Row | None`. Runs in `BEGIN IMMEDIATE`. It selects the oldest due job (`status='queued' AND (run_after IS NULL OR run_after <= now)`, ordered by `COALESCE(run_after, created_at), id`), sets it to running (`started_at = COALESCE(started_at, now)`), sets the report to `generating`, and writes the audit event.
- `heartbeat_job(db_path, job_id, worker_id, progress=None)`: updates `heartbeat_at`, and `progress_json` when given. Raises `ConflictError` if the lease is lost.
- `complete_regeneration(db_path, job_id, worker_id, objectid, data: dict, finalize_storage, notes, actor=None) -> version`. Runs in one `BEGIN IMMEDIATE`: lease check, compute the next version, call `finalize_storage(version) -> storage_path` (which moves the staging directory into place under the write lock), then `_insert_version(..., storage_path, extra_details={"job_id": ...})`, report → `ready`, and job → `succeeded` with `progress_json.result` and `error=NULL`. If anything raises, the transaction rolls back. `finalize_storage` first removes any leftover `v<n>` directory, which is safe because no row can reference `n` while the lock is held.
- `fail_job(db_path, job_id, worker_id, error, retry_at=None)`: when `retry_at` is set and `attempts < max_attempts`, it schedules a retry. Otherwise it marks the job failed (see the lifecycle table). It has a lease check and returns the new job status.
- `sweep_stale_jobs(db_path, stale_before, now=None) -> list[job_id]`: for each `running` job with `heartbeat_at < stale_before`, it requeues the job (with `run_after = now`) or fails it, applying the same rules without a lease check.

### `storage.py` write side (Flask-free; existing functions unchanged)
- `version_relpath(report_id, version) -> "reports/<id>/v<n>"` (the layout #8's tests assume, `reports/1/v2`).
- `staging_dir(root, report_id, job_id, attempt) -> abs path` at `<root>/reports/<id>/.staging-<job_id>-<attempt>`, created along with `images/`. `version_assets` resolves paths relative to the version directory as `images/...`, which matches what `compute_report` returns when `image_dir = <staging>/images`.
- `promote(root, staging, report_id, version) -> relpath`: `rmtree` any existing target, then `os.replace(staging, target)`.
- `discard(path)`: `rmtree(path, ignore_errors=True)`.
- Staging directories start with `.` under `reports/<id>/`. They can be reached through `/files` while a job runs, as everything under `STORAGE_DIR` can until #12. That is acceptable, and it is noted under Risks.

### `generation.py`: the handler
`regenerate_report(job, ctx)`, where `ctx` provides `db_path`, `storage_root`, `progress(stage, completed, total)`, `staging` (the directory), and `actor` (`"system:worker"`). The module imports `arcgis_client`, `arcgis_public`, `geometry`, `mapping`, `elevation`, `streetview`, `locations_of_concern`, `report_builder`, and `config` at module level. It passes the generation modules to `compute_report` explicitly, the same way `app.generate_report` does, so tests patch `generation.<module>`. (`compute_report`'s keyword defaults are bound when the function is defined, so patching `report_builder.<module>` would not take effect.)
1. **resync** (only if `payload.resync`): `arcgis_client.get_access_token(config.ARCGIS_CLIENT_ID, config.ARCGIS_CLIENT_SECRET)`, then `fetch_all_features(token, config.ARCGIS_FEATURE_LAYER_URL, max_records=1, where=f"OBJECTID={int(objectid)}")`, then `db.upsert_features(...)`. If no features come back, it raises `GenerationError("ArcGIS returned no feature for objectid N.")`, which is non-transient.
2. **locate**: read the `features` row (lat/lon). If there is none, raise `GenerationError("No synced ArcGIS feature for objectid N; regenerate with resync=true.")`. Find the parcel: containing feature, else nearest. If there is no parcel, raise `GenerationError("Could not find a parcel for this property.")`, the same message as the legacy route. Find the building: service footprints, then the local extract, with the same notes as `app.generate_report`. This logic is copied verbatim.
3. **compute**: `report_builder.compute_report(lat, lon, parcel_geom, building_geom, <staging>/images, geometry=..., ...)`. It is fail-soft and never raises for lookup failures. Its `notes`, plus the locate notes, go into the job result. They are not errors, which keeps today's partial-success semantics. The worker does not retry because of a note.
4. **save**: build the 13 data columns the same way `app.generate_report` does (`historical_fires_json`/`locations_of_concern_json` as JSON or None, a new `generated_at`). `map_image_path`/`streetview_image_path` are the version-relative paths `compute_report` returns (`images/map.png`). Then `db.complete_regeneration(..., finalize_storage=lambda n: storage.promote(root, staging, report_id, n))`.

**Saved user edits.** Overrides are keyed on the report (#6). The worker never reads, copies, or deletes them. The new version's `source_attributes_json` is snapshotted inside `_insert_version` after any resync. So `GET /reports/{id}` shows `source` = fresh data and `value` = the override. The result's `overrides` field lists the overridden field names so the UI can say which edits were re-applied. Copying overrides into the version was rejected because versions hold generated source data only (#6). Dropping overrides whose value now equals the new source was also rejected: it is a silent data change, and #17 can decide.

### `worker.py`: loop, timeout, retries
- `run_once(db_path, storage_root, worker_id, *, timeout_s, retry_base_s, heartbeat_s, now=None) -> job_id | None`: claim one job and run it synchronously to a terminal or retry state. Tests use this entry point.
- `main(argv)`: `python -m worker [--once]`. `worker_id = f"{hostname}:{pid}"`. It runs `db.init_db(config.DATABASE)` once. Each loop iteration does `sweep_stale_jobs(now - JOB_STALE_AFTER_S)`, then `run_once`, and sleeps `JOB_POLL_INTERVAL_S` when idle. It exits cleanly on SIGTERM/SIGINT between jobs. If the signal arrives during a job, the job's lease expires and the sweep requeues it.
- **Heartbeat:** a daemon thread calls `db.heartbeat_job` every `heartbeat_s` until the job finishes. Progress callbacks also heartbeat. If the lease is lost, a flag is set and the main thread aborts at the next progress call.
- **Timeout:** `_deadline(timeout_s)` uses `signal.setitimer(ITIMER_REAL)` with a SIGALRM handler that raises `JobTimeout(f"timed out after {timeout_s}s")`. On Linux this interrupts blocking socket reads (PEP 475 runs the handler, and the exception propagates). It only works in the main thread. When `run_once` is not on the main thread, the code logs a warning and relies on the stale sweep. A `ThreadPoolExecutor` with an abandoned future was rejected because it leaves the external calls running and writing into the staging directory.
- **Transient classification** (`is_transient(exc)`): `TransientError`, `JobTimeout`, `requests.ConnectionError`, `requests.Timeout`, `requests.HTTPError` with status 429 or 5xx, and `sqlite3.OperationalError` whose message contains `locked` or `busy`. Everything else is permanent: `GenerationError`, `RuntimeError` from `arcgis_client` (it raises that for ArcGIS JSON errors and token failures), `ValueError`, and so on. Backoff is `retry_base_s * 2 ** (attempts - 1)`.
- **Error message:** `"<stage>: <message>"` (for example `"resync: ArcGIS returned no feature for objectid 7."`, or `"compute: timed out after 900s"`), truncated to 1000 characters. Unexpected exceptions get `"<stage>: <ExceptionType>: <message>"`. The traceback goes to the log and never to the API.
- In every failure path (`finally`) the staging directory is discarded. A handler type missing from `HANDLERS` makes the job fail permanently with `"unknown job type <t>"`.

### `config.py`
These settings have env overrides and defaults: `JOB_TIMEOUT_S=900`, `JOB_HEARTBEAT_S=10`, `JOB_STALE_AFTER_S=120` (must be larger than 3 × heartbeat), `JOB_POLL_INTERVAL_S=2`, `JOB_RETRY_BASE_S=30`.

### API
| Method and path | operationId | Behavior |
|---|---|---|
| `POST /api/v1/reports/{id}/regenerate` | `regenerateReport` | Optional JSON body `RegenerateSchema {resync: Boolean(strict), default false}`, with unknown keys rejected (422). A missing or empty body means `resync=false`. Returns `202` with `JobSchema` and `Location: /api/v1/jobs/<id>`. Errors: `404` for a missing report; `409` for archived, for resync on a non-default profile, or for an active job (with `details: {"job_id", "status"}`); `422` for an invalid body. |
| `GET /api/v1/jobs/{id}` | `getJob` | `200` with `JobSchema`, or `404 not_found`. Sends `Cache-Control: no-store` because clients poll it. |

`JobSchema`: `id`, `type`, `status`, `report_id`, `batch_id`, `payload` (dict), `attempts`, `max_attempts`, `progress` (`{stage, completed, total}` or null), `result` (`{version, storage_path, notes, overrides}`, or null until succeeded), `error` (str or null), `run_after`, `heartbeat_at`, `created_at`, `started_at`, `finished_at`. `worker_id` is not exposed. The new blueprint `api/jobs.py` (`url_prefix="/api/v1/jobs"`) is added to `api.BLUEPRINTS`. The actor comes from the existing `_actor()` hook (None until #12).

### Why `audit: required`
This change adds a second report-generation path: a new caller of `compute_report` that decides which parcel and building feed it, which attributes are snapshotted, and which image files a version points to. A mistake there would put wrong numbers or another property's images on a risk report with no template change. The audit should check four things:
- The copied locate logic matches `app.generate_report`.
- The data-column mapping into `_insert_version` is correct, with no column swap.
- The `storage_path`/asset paths resolve to that version's own files.
- Overrides are untouched, and `source` comes from the new snapshot.

Unchanged: `compute_report`, the scoring code, `_total_score`, `templates/`, and the legacy routes. There are no grounding thresholds and no diff-based validation layer in this repo (per #6/#8), so neither is touched.

### Visible output and screenshots
No change to rendered reports, the summary sheet, maps, or templates. The visible change is Swagger UI at `/api/v1/docs`, which gains `regenerateReport` and a new Jobs section with `getJob`. The PR needs before (main) and after screenshots of those sections, following CLAUDE.md's `pr-screenshots` procedure, and should state "no report output changes". Swagger UI loads its assets from the jsdelivr CDN, so the headless browser needs network access.

## Steps
Owner: **I** = implementer, **T** = test-writer. Steps 1, 2, and 3 touch different files and can run in parallel.
1. (I) db: `_insert_version` refactor, `save_report(storage_path=)`, `JOB_TYPES`, `ActiveJobError`, `enqueue_regeneration`, `get_job`, `claim_next_job`, `heartbeat_job`, `complete_regeneration`, `fail_job`, `sweep_stale_jobs` — files: `db.py`
2. (I) storage write side — files: `storage.py`
3. (I) JOB_* settings — files: `config.py`
4. (I) Handler — files: `generation.py` (new). Depends on 1 to 3.
5. (I) Worker loop, timeout, heartbeat, classification, CLI — files: `worker.py` (new). Depends on 1, 2, and 4.
6. (I) API: jobs blueprint, regenerate endpoint, registration — files: `api/jobs.py` (new), `api/reports.py`, `api/__init__.py`. Depends on 1 only, so it can run in parallel with 4 and 5.
7. (I) README: regenerate and jobs endpoints, lifecycle, `python -m worker`, JOB_* env vars, the note that resync is default-profile only — files: `README.md`. Parallel with 4 to 6.
8. (T) Tests from the Done criteria. Can start in parallel with 1 to 7, because the names above are fixed. Files: `tests/test_jobs_db.py`, `tests/test_generation.py`, `tests/test_worker.py`, `tests/test_jobs_api.py` (all new). Do not modify existing tests. All network calls are mocked: patch `generation.arcgis_client`, `generation.arcgis_public`, `generation.mapping`, `generation.streetview`, `generation.elevation`, `generation.locations_of_concern`, and `generation.geometry` (or use real geometry on fixture GeoJSON as `footprint_client` does). Use `tmp_path` for the DB and `STORAGE_DIR`, and set `retry_base_s=0`.
9. (I) Run `.venv/bin/pytest -q`, then open the PR with Swagger screenshots (see above).

## Done criteria
Enqueue (`POST /api/v1/reports/{id}/regenerate`)
- [ ] For a `ready` report with no body: `202`, a `Location` header pointing to `/api/v1/jobs/<id>`, a body with `status="queued"`, `type="regenerate_report"`, `payload={"resync": false}`, `attempts=0`, and `progress`, `result`, and `error` all null. The report status is now `queued`. Audit has `job.enqueued` and `report.status_changed` `{from:"ready", to:"queued", job_id}`.
- [ ] `{"resync": true}` is stored in the payload. `{"resync": "yes"}` and `{"bogus": 1}` → `422 validation_error` under `details.json`, with no job created.
- [ ] Missing report → `404`. Archived → `409`, no job. Resync on a report whose effective profile is `eagle_cove` → `409`, no job.
- [ ] A second POST while the first job is `queued` → `409 conflict` with `details.job_id` equal to the first job. The same holds while it is `running`. After the job is `succeeded` or `failed`, a new POST → `202`.
- [ ] `db.enqueue_regeneration` called from 2 threads at once for the same report: exactly one succeeds, the other raises `ActiveJobError`, and the table has exactly one active job.

Job status (`GET /api/v1/jobs/{id}`)
- [ ] Returns exactly the `JobSchema` keys with `Cache-Control: no-store`. Missing → `404 not_found` JSON. A succeeded job has `result.version`, `result.storage_path`, `result.notes` (list), and `result.overrides` (list), and `progress.stage == "done"` with `completed == total`.

Worker and lifecycle (**acceptance**)
- [ ] Report at version 1 with an override on `parcel_acres` and on `risk_rate`. POST regenerate, then `worker.run_once` with mocked services. Checks:
  - The job is `succeeded` with `attempts=1`.
  - The report is `ready` with `current_version=2`. Version 2 has `storage_path="reports/<id>/v2"` and the mocked computed values, and `STORAGE_DIR/reports/<id>/v2/images/map.png` contains the mocked bytes.
  - The detail's `version.assets.map_image` is `/files/reports/<id>/v2/images/map.png` and `GET` on it returns those bytes.
  - Version 1 is unchanged.
  - The overrides still exist, unchanged. Their `value` is the override and their `source` is the new data.
  - `result.overrides == ["parcel_acres", "risk_rate"]`.
  - No `.staging-*` directory is left.
- [ ] Lifecycle is observable: a mocked `compute_report` side effect reads the DB during the run and sees report `generating` and job `running` with `worker_id` and `heartbeat_at` set. The report's `report.status_changed` events, in order, are `ready→queued`, `queued→generating`, `generating→ready`, and `version.created` details include `job_id`.
- [ ] Progress: the stages recorded via `heartbeat_job` are `locate, compute, save, done` without resync, and `resync, locate, compute, save, done` with it. `total` is 3 or 4 accordingly.
- [ ] `compute_report` notes (for example a mocked street-view failure) cause no retry. The job succeeds, and the notes appear in `result.notes`.
- [ ] `run_once` returns None and changes nothing when no job is due. A job whose `run_after` is in the future is not claimed.
- [ ] Two `claim_next_job` calls with different worker ids against one queued job: exactly one gets it.

Re-sync
- [ ] With `resync=true`, `arcgis_client.get_access_token` and `fetch_all_features` are called once each, with `where="OBJECTID=<objectid>"` and `max_records=1`. The returned attributes are upserted. Version 2's `source_attributes` equals the new attributes, and the detail's `risk_rate` source reflects them while an override still wins.
- [ ] With `resync=false`, `arcgis_client` is not called at all.
- [ ] Resync returning zero features → the job fails after 1 attempt with an error starting `"resync: "`, the report is `failed`, and there is no new version.

Retries, timeouts, errors
- [ ] `requests.ConnectionError` raised on the first two attempts and success on the third (`retry_base_s=0`): the job ends `succeeded` with `attempts=3`. Between attempts the job is `queued` with `run_after` set and the report is `queued`. Two `job.retry_scheduled` events.
- [ ] A transient error on every attempt: after 3 attempts the job is `failed`, `finished_at` is set, `error` contains the stage and message, the report is `failed`, there is a `job.failed` event, the version count is unchanged, and the staging directory is removed.
- [ ] Permanent errors (no feature row; no parcel; `RuntimeError` from `arcgis_client`): `failed` after exactly 1 attempt, with clear messages (`"locate: No synced ArcGIS feature for objectid N; regenerate with resync=true."`, `"locate: Could not find a parcel for this property."`). The API `error` contains no traceback.
- [ ] `is_transient` is true for `requests.Timeout`, `requests.ConnectionError`, `HTTPError` 503 and 429, `sqlite3.OperationalError("database is locked")`, `JobTimeout`, and `TransientError`. It is false for `HTTPError` 404, `RuntimeError`, `ValueError`, and `GenerationError`.
- [ ] Timeout: a handler that sleeps 5 s with `timeout_s=0.2` and `max_attempts=1` → the job is `failed` within about 1 s, with `error` containing `"timed out after 0.2s"`. No alarm is left armed afterwards (`signal.getitimer(ITIMER_REAL)` is zero).
- [ ] Stale sweep: a `running` job with an old `heartbeat_at` and `attempts < max_attempts` → `queued` and report `queued`. With `attempts == max_attempts` → `failed` with error `"worker stopped responding"` and report `failed`. Fresh running jobs are untouched.
- [ ] Lost lease: after the sweep requeues a job, `heartbeat_job` and `complete_regeneration` with the old `worker_id` raise `ConflictError`. No version is inserted and no `v<n>` directory is created.
- [ ] If `complete_regeneration` raises after `finalize_storage` (injected), no version row exists. A later successful attempt still produces `v<n>` with the correct files.
- [ ] An unknown job type → `failed`, `"unknown job type"`, 1 attempt.

Compatibility, OpenAPI, suite
- [ ] `save_report` without `storage_path` behaves exactly as before (existing tests pass unchanged). With `storage_path` it stores the value.
- [ ] `/api/v1/openapi.json` contains `regenerateReport` (202, 404, 409, 422) and `getJob` (200, 404).
- [ ] `import worker` and `import generation` do not import `app`. `import db` still does not import `report_builder` or `config` (an existing test may cover this; add a check if not).
- [ ] Full test suite passes with no existing test modified (`.venv/bin/pytest -q`; current baseline is 591 passed, 2 skipped). There is no separate validation suite in this repo.
- [ ] No grounding thresholds loosened. `git diff main -- report_builder.py templates/` is empty, and the legacy routes in `app.py` are unchanged.
- [ ] No new dependencies and no new migration (`schema_migrations` still has exactly versions 1 and 2).

## Risks
- **Copied locate logic drifts** from `app.generate_report`. The audit compares them, and a follow-up should retire the legacy route. Until then, the legacy `/generate-report` can also append a version (with a NULL `storage_path`) while a job runs for the same property. Versions stay consistent because both insert under `BEGIN IMMEDIATE`, but the version numbers interleave.
- **`OBJECTID` field name assumption in resync.** If the layer's object-id field has a different name, resync returns zero features and fails with a clear, permanent error. A safer fix later is to use `objectIds=` in `arcgis_client` (a separate change).
- **SIGALRM timeout** only works on the worker's main thread and on POSIX. A C extension call that never returns to the interpreter can ignore it, and then the stale sweep is the backstop (requeue or fail after `JOB_STALE_AFTER_S`). We would notice through the timeout and sweep tests and through jobs failing with "worker stopped responding".
- **Retrying a timed-out or transient job repeats paid API calls** (up to 3 attempts). This is bounded by `max_attempts` and the backoff. Fail-soft lookups inside `compute_report` never trigger retries.
- **ArcGIS returns HTTP 200 with an error JSON** for some transient conditions. `arcgis_client` turns these into `RuntimeError`, which is treated as permanent. The job fails clearly and the user can re-enqueue. This is preferable to retrying on unknown errors.
- **Report `failed` after a previously good version.** The latest good version is still served, so the UI (#16/#18) must show `failed` as "last regeneration failed", not "no report".
- **Staging directories are visible under `/files`** while a job runs (they start with `.` and are unauthenticated until #12). They hold the same kind of data as the published versions.
- **Crash between `promote` and `COMMIT`** leaves an orphan `v<n>` directory. The next attempt removes it under the lock before promoting. An orphan only lasts if no later job ever runs for that report, which is harmless disk use.
