# Batch operations API: create, bulk regenerate, progress, retry, summary sheet
status: approved
audit: required
issue: #10 (epic #22, milestone "Report Management App")

## Open questions (resolved: defaults accepted)
The owner accepted the defaults: Q1 (b), negative objectids with no migration; Q2, #10 produces data, images and the summary sheet, and per-report HTML/PDF stays with #11. Q3 and Q4 use their defaults.

- **Q1. How Eagle Cove properties get into the DB (the main design fork).** Today the generation handler reads the `features` table, which holds only the default layer (`ARCGIS_FEATURE_LAYER_URL`), keyed by that layer's OBJECTID. Eagle Cove properties live in `EAGLE_COVE_HA_LAYER_URL`, use different credentials (`WILDWOODRISK_*`), and are not in the DB. Their OBJECTIDs are small integers from a different layer, so they can collide with default-layer objectids. `reports.objectid` is UNIQUE, `_insert_version` snapshots `features.attributes` by objectid, and `_REPORTS_CTE` LEFT JOINs `features` on objectid. A collision would therefore put **another property's attributes into an Eagle Cove report**. Options:
  - **(a) Migration 3: a real source dimension.** Add `source` to `features` (primary key `(source, objectid)`) and to `reports` (UNIQUE `(source, objectid)`). This is the cleanest model, but SQLite needs both tables rebuilt (with FKs from `report_versions`, `report_overrides`, `audit_events`, `jobs`). Every `features`/`reports` query in `db.py` and `api/` changes, and at least 3 existing tests that pin the migration count at 2 break (`tests/test_migrations.py:299`, `:428-458`). Large blast radius for one second layer.
  - **(b) Namespaced objectid, no migration (recommended).** Store an Eagle Cove HA feature with layer OBJECTID `n` as `features.objectid = -n`, and give its report `reports.objectid = -n`. ArcGIS OBJECTIDs are always positive, so a collision is impossible by construction. Everything downstream already works unchanged: snapshotting in `_insert_version`, the reports list (address, parcel_id, building_id come from the attrs), detail fields, the `/files` assets, and #9's `_locate` reading lat/lon. One helper owns the encoding (`db.EAGLE_COVE_SOURCE`, `db.source_of(objectid)`, `db.eagle_cove_objectid(ha_oid)`), so a later move to (a) is mechanical. The cost: API clients see negative `objectid`s for Eagle Cove reports, and `/api/v1/properties` lists them too.
  - **(c) Keep Eagle Cove attrs out of `features`, carried in job payloads or `source_attributes_json` only.** Rejected. Draft reports (no version yet) would have no address or point, and the `features` LEFT JOIN would still pick up a colliding default-layer row. It does not remove the collision; it only hides it.

  **Default: (b).** If the owner prefers (a), it becomes its own issue before #10, because it reshapes #6/#8.
- **Q2. What "fully produced through the API" means for #10 vs #11.** The reports script writes a rendered `index.html` (Eagle Cove profile) plus `images/` per building. Rendering HTML needs the D6 shared render path, which #9 deferred to #11. The worker must not import `app`, and the script's `render_report_html` is that glue. **Default: #10 produces everything the scripts compute, through the API.** That means every property imported as a report, a version per report (data, images, and the attribute snapshot under `STORAGE_DIR/reports/<id>/v<n>`), and the summary sheet HTML under `STORAGE_DIR/batches/<id>/`, downloadable via `/files`. Per-report HTML/PDF and the batch zip come from #11's export job, which reads these versions. The acceptance criterion is fully met once #11 lands. #10 removes every script step except the per-report HTML render. The alternative is to pull D6 into #10, which roughly doubles this change and adds a second audit surface (template output parity). Confirm.
- **Q3. Summary sheet values: source or effective (overrides applied)?** **Default: source values** (the latest version's attribute snapshot, falling back to the synced feature). This matches the script and the rendered reports, which show source values until #17. #17 then switches the reports and the summary together.
- **Q4. Batch membership conflicts.** A report has a single `batch_id`. **Default:** creating a batch from objectids or a filter is all-or-nothing. If any selected report already belongs to another batch, the request returns `409` with `details.report_ids` and moves nothing. The Eagle Cove import job does not move reports that belong to another batch either; it lists them under `result.conflicts`. Re-importing into the same batch updates attributes in place.

## Goal
Run the batch workflow from the API instead of `scripts/generate_eagle_cove_reports.py` and `scripts/generate_eagle_cove_summary.py`. This follows D4/D5 and the #10 row of `docs/architecture/report-management-app.md`: "a batch fans out to one job per report; progress is a status aggregate; the summary sheet is a job". New `/api/v1/batches` endpoints cover:
- **Create a batch** from a list of objectids, from the `/reports` list filters, or by importing a source layer. Importing the Eagle Cove HA layer is a batch-level `sync_batch_source` job, because it needs network access and its own credentials.
- **Bulk regenerate** a batch, a subset of a batch, or any selection of reports (`POST /reports/regenerate`). The request enqueues one #9 `regenerate_report` job per report in a single transaction.
- **Batch progress:** report counts by status, plus the failures with their last job error.
- **Retry failed items only.**
- **Generate the summary sheet** as a batch-level `batch_summary` job that writes an immutable HTML file under `STORAGE_DIR/batches/<id>/summary/<job_id>/summary.html`.

Eagle Cove reports are generated with the script's own parcel/footprint lookup (ParcelID match, then nearest footprint from `EAGLE_COVE_FOOTPRINTS_GEOJSON_PATH`), not the default lookup. Acceptance: with all network calls mocked, a test drives the whole Eagle Cove flow through the HTTP API and `worker.run_once`, with no script import (see Q2 for the #11 boundary).

## Out of scope
- **Per-report HTML/PDF export, batch zip, the D6 render extraction** (#11; see Q2). `templates/`, `report_builder.py`, and `app.py` are unchanged.
- **Migration 3** and any schema change (Q1). `schema_migrations` stays at versions 1 and 2.
- **Changing or deleting the two scripts.** They keep working, and their tests pass unchanged. Their logic is copied (see Design), the same approach #9 took with `app.generate_report`. A follow-up retires them once #11 lands.
- **Summary sheets for non-`eagle_cove` batches.** The template, related layers, and title are Eagle Cove-specific. A `default`-profile batch gets `409`.
- **Source import for the default layer** (a "sync from filter" for `ARCGIS_FEATURE_LAYER_URL`). Default-profile batches are built from properties already synced via `/sync`.
- Adding reports to or removing them from an existing batch, renaming or deleting batches, and cancelling jobs (there is still no `cancelled` path). Automatically archiving reports whose HA feature disappeared (the import lists them under `result.missing`).
- Filtering negative (Eagle Cove) objectids out of `/api/v1/properties` (it lists the `features` table as-is).
- UI (#18), auth and the real actor (#12; `_actor()` stays the hook), and SSE.
- Per-report resync for Eagle Cove reports. It stays `409`; the batch-level sync replaces it.

## Design

### Module layout
```
db.py              source helpers; batch create/select; bulk enqueue; batch-level jobs; import; progress; summary rows
storage.py         batch_staging_dir, promote_summary, summary_relpath (Flask-free)
generation.py      locate dispatch by source (+ _locate_eagle_cove); sync_batch_source handler; HANDLERS
summary_sheet.py   batch_summary handler: rows from DB, thumbnails, related counts, Flask-free Jinja render (new)
worker.py          staging dir for batch-level jobs (report_id NULL)
api/batches.py     /api/v1/batches endpoints (new)
api/reports.py     POST /api/v1/reports/regenerate (selection)
api/jobs.py        JobResultSchema fields made optional + batch-job result fields
api/__init__.py    register batches.blp
README.md          batch endpoints, the end-to-end Eagle Cove recipe, the objectid convention
```
`db.py` still imports neither `config` nor `report_builder`. `worker.py`, `generation.py`, and `summary_sheet.py` never import `app`.

### Source namespace (Q1 default)
- `db.EAGLE_COVE_SOURCE = "eagle_cove_ha"`. `db.source_of(objectid) -> "eagle_cove_ha" if objectid < 0 else "default"`. `db.eagle_cove_objectid(ha_oid) -> -int(ha_oid)` raises `ValueError` for `ha_oid <= 0`.
- `enqueue_regeneration`: `resync=True` on a report whose source is not `default` raises `ConflictError("Re-sync Eagle Cove reports with POST /batches/{id}/sync.")`. The existing profile check stays.
- `features` rows with negative objectids are written only by the import (below). `/sync` and `upsert_features` are unchanged.

### Batch creation (`POST /api/v1/batches`)
Body `CreateBatchSchema`. Unknown keys are rejected. Exactly one of `objectids`, `filter`, `source` is allowed (otherwise 422).
- `name` (required, 1 to 200 characters, unique, `409` on duplicate). `profile` (`default`|`eagle_cove`, default `default`).
- `objectids: [int]` (1 to 1000 unique values). Every id must have a `features` row, otherwise `422` with `details.objectids` listing the unknown ones. Properties without a report get a new `draft` report in the batch. Existing reports with `batch_id IS NULL` are attached. Reports in another batch cause `409` (Q4). Archived reports are rejected with `409`.
- `filter`: the `/reports` list filters (`q`, `status`, `risk_rate`, `total_score_min/max`, `generated_from/to`; not `batch_id`, `sort`, or pagination). It is resolved through `db.list_reports_page` with `limit=1001`. More than 1000 matches gives `422`, and zero matches gives `422`. The same attach and conflict rules apply.
- `source: "eagle_cove_ha"`: requires `profile` to be `eagle_cove` or omitted (it defaults to `eagle_cove`), otherwise `422`. The handler creates the empty batch and enqueues `sync_batch_source` in the same transaction.
- Response: `201` with `BatchSchema`, plus `Location: /api/v1/batches/<id>`. For `source`, the body's `active_job` is the sync job, so the client polls `GET /jobs/{id}`.
- DB: `db.create_batch_with_reports(db_path, name, profile, objectids=None, report_ids=None, source=None, actor=None) -> (batch_id, job_row|None)`. It runs in one `BEGIN IMMEDIATE`. It maps `sqlite3.IntegrityError` on `batches.name` to `ConflictError`. Audit events: `batch.created` and `batch.reports_added {report_ids, created, attached}`, plus `job.enqueued` for source imports. The existing `create_batch` is unchanged.

### `sync_batch_source` job (Eagle Cove import and re-sync)
- Enqueue: on create with `source`, or `POST /api/v1/batches/{id}/sync` (only for `eagle_cove` batches, else `409`). The job row has `report_id NULL`, `batch_id` set, and `payload {"source": "eagle_cove_ha", "where": "1=1"}`. The existing `jobs_one_active_per_batch` index enforces one batch-level job at a time. A duplicate gives `ActiveJobError` and `409 {job_id, status}`, as in #9. It is also `409` while any report in the batch has an active job, because a running regeneration must not snapshot attributes that changed mid-run. Conversely, `_enqueue_regeneration` refuses (single) or skips (bulk, reason `batch_sync_active`) while a sync job for that batch is active.
- Handler (`generation.sync_batch_source`):
  1. Progress `fetch`. If `config.WILDWOODRISK_CLIENT_ID/SECRET` are unset, raise `GenerationError("WILDWOODRISK_CLIENT_ID/SECRET are not configured.")`. Then `arcgis_client.get_access_token(WILDWOODRISK…)` and `fetch_all_features(token, config.EAGLE_COVE_HA_LAYER_URL, where=payload.where)`. `id_field = result["objectIdFieldName"] or "OBJECTID"`.
  2. Progress `import`. Call `db.complete_batch_sync(db_path, job_id, worker_id, batch_id, features, id_field, synced_at, actor)`. In one lease-checked transaction it:
     - upserts each feature as `features(objectid=-oid, attributes=json(attrs), lat=geometry.y, lon=geometry.x)`;
     - creates a `draft` report (`batch_id`, `profile NULL`) for each new objectid and leaves existing same-batch reports in place;
     - marks the job `succeeded` with `result {created, updated, conflicts: [report_id], missing: [objectid], skipped: [{reason, building_id}], duplicate_building_ids: [..]}`.
     `missing` lists batch reports whose objectid is no longer in the layer. Features without a positive integer id are skipped with reason `no objectid`. The audit event is `batch.synced` with the counts.
- Its errors follow #9's classification: `RuntimeError` from `arcgis_client` is permanent, network errors are transient.

### Locate dispatch for Eagle Cove reports (`generation.py`)
`regenerate_report` stays as it is except for one change: `_locate(objectid, ctx)` becomes a dispatch on `db.source_of(objectid)`. The `default` source keeps #9's `_locate` byte-for-byte (renamed `_locate_default`). `eagle_cove_ha` uses `_locate_eagle_cove`, copied from `generate_eagle_cove_reports.generate_all`:
- Read the `features` row. If it is missing, raise `GenerationError("No synced Eagle Cove feature for objectid N; run POST /batches/{id}/sync.")`. If lat/lon is null, raise `GenerationError("Eagle Cove feature N has no point geometry.")`.
- `parcel = geometry.find_feature_by_property(config.PARCELS_GEOJSON_PATH, "PARCEL_ID", attrs["ParcelID"])`. If that finds nothing, fall back to `find_containing_feature(lat, lon, PARCELS)` with the note `"parcel: point-in-polygon fallback"`. If still nothing, raise `GenerationError(f"Could not find a parcel for ParcelID={ParcelID!r}.")`.
- `building = geometry.find_nearest_feature_within(parcel["geometry"], lat, lon, config.EAGLE_COVE_FOOTPRINTS_GEOJSON_PATH)`. When it returns None, add the note `"no building footprint found"`. There is no footprint-service call and no local-extract fallback, matching the script.
- `compute_report` and the save step are shared and unchanged. The script's `copy_report_assets` (logos and diagrams) belongs to export (#11, D5) and is not part of a version.

The progress stages stay `locate, compute, save, done`.

### Bulk regenerate and retry
- `db._enqueue_regeneration(conn, report_id, resync, actor)`: the body of #9's `enqueue_regeneration` moves here. The public function wraps it with unchanged behavior and errors.
- `db.enqueue_bulk_regeneration(db_path, report_ids, resync=False, actor=None) -> {"enqueued": [{report_id, job_id}], "skipped": [{report_id, reason}]}` runs in one `BEGIN IMMEDIATE`. Skip reasons are `not_found`, `archived`, `active_job` (with `job_id`), `resync_unsupported`, and `batch_sync_active`. Skipping keeps the operation idempotent, so re-POSTing a batch never fails because some reports are already running. It writes one `batch.regenerate_requested {count, skipped}` audit event per batch touched, plus the per-report events from #9.
- `POST /api/v1/batches/{id}/regenerate` body `{report_ids?: [int], statuses?: [status], resync?: bool}`. With no `report_ids`, it targets all non-archived reports in the batch. `report_ids` that are not in the batch give `422`. `statuses` further filters the set, for example `["draft"]` to generate only new ones. The response is `202` with `{batch_id, enqueued, skipped}`, or `422` if the resulting set is empty.
- `POST /api/v1/batches/{id}/retry-failed` (no body) targets the batch's reports with `status='failed'`. Each one reuses the `resync` flag of that report's most recent job. The response has the same `202` shape, and returns `409` when nothing is failed.
- `POST /api/v1/reports/regenerate` body `{report_ids: [int] (1 to 1000), resync?: bool}` does the same for any selection across batches. The response is `202`.
- **Fan-out runs in the request, not in a job.** It writes about 55 rows in one short transaction with no external calls. A fan-out job would occupy the single batch-level job slot (summary/sync) for no benefit.

### Progress (`GET /api/v1/batches/{id}/progress`)
`db.get_batch_progress(db_path, batch_id)` returns:
- `counts`: `{draft, queued, generating, ready, failed, archived}`, every key present (0 when none), from `GROUP BY status`.
- `total` (non-archived) and `done` (true when no report is queued or generating).
- `failures`: for each `failed` report, `{report_id, objectid, building_id, address, job_id, error, finished_at}`, taken from that report's latest job.
- `active_jobs`: the number of queued or running report jobs.
- `batch_jobs`: the latest `sync_batch_source` and `batch_summary` jobs (`{id, status, error, finished_at}` or null).

The response sends `Cache-Control: no-store`.

### Summary sheet job (`summary_sheet.py`)
- Enqueue: `POST /api/v1/batches/{id}/summary`. It returns `409` unless the effective profile is `eagle_cove`, and `409` with `ActiveJobError` details while another batch-level job is active. The response is `202` with `JobSchema`, the `Location` header, `type="batch_summary"`, and `report_id NULL`. Report jobs that are still running do not block it: it reads committed snapshots, and `result.pending` counts the rows that have no version yet.
- Rows: `db.list_batch_summary_rows(db_path, batch_id)` returns one row per non-archived report in the batch: `report_id, objectid, attrs (latest version's source_attributes_json, else features.attributes), lat, lon (features), has_version`.
- For each row, `_build_row(attrs, lat, lon)` is copied from the script's `_build_row`/`_feature_point`. It covers the address split, `report_builder._format_value("assess_date", …)`, the ParcelID→point-in-polygon parcel lookup, the nearest footprint, `bbox_with_padding(pad_m=5)`, World Imagery with the same retry rule, the data-URI thumbnail, and the `"No parcel found"`/`"Imagery unavailable"` placeholders. It never raises, the same as the script.
- `_fetch_related_counts(token)` is copied unchanged (failed layer → `None` → "—"). The token comes from `WILDWOODRISK_*`, and a missing configuration raises `GenerationError`.
- Rows are sorted with the copied `_building_id_sort_key`.
- Render: a module-level `jinja2.Environment(loader=FileSystemLoader(<repo>/templates), autoescape=select_autoescape(["html"]))` renders `eagle_cove_summary.html` with `rows` and `related_labels`. This matches Flask's autoescape for `.html`, and the template uses no Flask globals. The template file is unchanged.
- Write the output to `storage.batch_staging_dir(...)/summary.html`. Then `db.complete_batch_job(db_path, job_id, worker_id, result, finalize_storage)` runs `storage.promote_summary(root, staging, batch_id, job_id)` under the write lock. That moves the staging directory to `batches/<id>/summary/<job_id>/` and marks the job succeeded with `result {storage_path: "batches/<id>/summary/<job_id>", file: "summary.html", url: "/files/batches/<id>/summary/<job_id>/summary.html", rows, pending, thumbnails_missing}`. The audit event is `batch.summary_generated {job_id}`.
- Progress stages are `related`, `rows` (with `completed` counting rows), `render`, then `done`. Each row calls `ctx.progress`, which also heartbeats, so a 55-thumbnail run stays leased.
- Each output is immutable, so `/files` caching stays safe (D5). `GET /batches/{id}` exposes `summary_url` from the latest succeeded summary job.

### `storage.py` and `worker.py`
- `storage.batch_staging_dir(root, batch_id, job_id, attempt)` returns `<root>/batches/<id>/.staging-<job>-<attempt>`. `storage.summary_relpath(batch_id, job_id)`. `storage.promote_summary(root, staging, batch_id, job_id) -> relpath` follows #9's `promote` rules (it replaces an orphan target).
- `worker.run_once`: when `job["report_id"] is None` it uses `batch_staging_dir(..., job["batch_id"], ...)`. Today it uses `reports/0/...`. Nothing else changes in the worker.

### `db.py` job additions
- `JOB_TYPES = ("regenerate_report", "sync_batch_source", "batch_summary")`.
- `enqueue_batch_job(db_path, batch_id, type, payload, actor=None) -> job row`. It raises `NotFoundError`, or `ActiveJobError` (from the SELECT, or mapped from an `IntegrityError` on `jobs_one_active_per_batch`). For `sync_batch_source` it raises `ConflictError` while report jobs are active.
- `complete_batch_job(db_path, job_id, worker_id, result, finalize_storage=None)` and `complete_batch_sync(...)` (above). Both are lease-checked, like `complete_regeneration`. `claim_next_job`, `fail_job`, and `sweep_stale_jobs` already handle `report_id NULL` and are unchanged.

### API (`api/batches.py`, `url_prefix="/api/v1/batches"`)
| Method and path | operationId | Notes |
|---|---|---|
| `POST /batches` | `createBatch` | 201, 409 (name or conflicts), 422 |
| `GET /batches` | `listBatches` | Paginated envelope (`api.pagination`). Items are `BatchSchema` |
| `GET /batches/{id}` | `getBatch` | `BatchSchema`: `id, name, profile, created_at, report_count, counts, active_job (batch-level, nullable), summary_url (nullable)` |
| `POST /batches/{id}/sync` | `syncBatch` | 202 `JobSchema`; 404, 409 |
| `POST /batches/{id}/regenerate` | `regenerateBatch` | 202 `BulkEnqueueSchema`; 404, 422 |
| `POST /batches/{id}/retry-failed` | `retryFailedBatchReports` | 202 `BulkEnqueueSchema`; 404, 409 |
| `GET /batches/{id}/progress` | `getBatchProgress` | 200 `BatchProgressSchema`, no-store; 404 |
| `POST /batches/{id}/summary` | `generateBatchSummary` | 202 `JobSchema`; 404, 409 |
| `POST /reports/regenerate` | `regenerateReports` | 202 `BulkEnqueueSchema`; 422 (in `api/reports.py`) |

`JobResultSchema`: its fields become optional, and it gains `url`, `file`, `rows`, `pending`, `thumbnails_missing`, `created`, `updated`, `conflicts`, `missing`, `skipped`, `duplicate_building_ids`. The README documents which job type sets which fields. Marshmallow omits absent keys on dump, so the `regenerate_report` result body stays exactly as it is (the existing equality assertions in `tests/test_jobs_api.py` keep passing). The actor comes from `_actor()`. Errors use the existing envelope.

### End-to-end Eagle Cove recipe (README)
1. `POST /batches {"name":"Eagle Cove","source":"eagle_cove_ha"}`, then poll the sync job.
2. `POST /batches/{id}/regenerate`, then poll `GET /batches/{id}/progress` until `done`.
3. If `counts.failed > 0`, `POST /batches/{id}/retry-failed`.
4. `POST /batches/{id}/summary`, poll the job, and download `result.url`.

Per-report HTML/PDF: #11.

### Why `audit: required`
- The change adds a second parcel and footprint lookup feeding `compute_report` (`_locate_eagle_cove`), and a new way attributes get snapshotted into versions (negative-objectid features).
- A wrong sign, a collision, or a wrong lookup would put another property's numbers or images on a risk report.
- The summary sheet is generated output with risk ratings.

The audit should check four things:
- (1) `_locate_eagle_cove` matches the script call-for-call, and `_locate_default` is byte-identical to #9.
- (2) No code path maps an Eagle Cove report to a positive objectid or a default report to a negative one.
- (3) Summary rows match the script's rows for identical inputs (the parity test below).
- (4) Version snapshots for Eagle Cove reports are the HA attributes.

There are no grounding thresholds or diff-based validation layer in this repo (per #6/#8/#9), so neither is touched.

### Visible output and screenshots
Templates are unchanged. Visible changes:
- The summary sheet is now produced by the worker. Screenshot the API-generated `summary.html` next to the script-generated one for the same mocked fixture rows (they should look identical).
- Swagger UI gains a Batches section and `regenerateReports`. Before and after screenshots are needed.

Follow CLAUDE.md's `pr-screenshots` procedure. The headless browser needs network access for Swagger's CDN assets.

## Steps
Owner: **I** = implementer, **T** = test-writer. Steps 1, 2, and 3 touch different files and can run in parallel, because the function names above are fixed.
1. (I) db: source helpers, `_enqueue_regeneration` refactor + Eagle Cove resync guard + sync-active guard, `create_batch_with_reports`, `enqueue_bulk_regeneration`, `enqueue_batch_job`, `complete_batch_sync`, `complete_batch_job`, `get_batch_progress`, `list_batch_summary_rows`, batch list/detail queries, `JOB_TYPES` — files: `db.py`
2. (I) storage write side for batches — files: `storage.py`
3. (I) Summary handler with copied row/related/sort logic and a Flask-free Jinja render — files: `summary_sheet.py` (new)
4. (I) Locate dispatch, `_locate_eagle_cove`, `sync_batch_source`, HANDLERS registration (including `batch_summary` from `summary_sheet`) — files: `generation.py`. Depends on 1 and 3.
5. (I) Batch-job staging dir — files: `worker.py`. Depends on 2. Can run in parallel with 4.
6. (I) API: batches blueprint, selection regenerate, result schema, registration — files: `api/batches.py` (new), `api/reports.py`, `api/jobs.py`, `api/__init__.py`. Depends on 1 only, so it can run in parallel with 3 to 5.
7. (I) README: batch endpoints, the recipe, the negative-objectid convention, required `WILDWOODRISK_*` on the worker — files: `README.md`. Can run in parallel with 2 to 6.
8. (T) Tests from the Done criteria. Can start in parallel with 1 to 7. Files (all new): `tests/test_batches_db.py`, `tests/test_batches_api.py`, `tests/test_batch_generation.py`, `tests/test_summary_sheet.py`, `tests/test_batch_acceptance.py`. Reuse `tests/jobs_support.fake_services`. Mock `generation.arcgis_client`, `summary_sheet.arcgis_client`/`arcgis_public`/`geometry`. Use `tmp_path` for the DB and `STORAGE_DIR`, and set `retry_base_s=0`. Do not modify existing tests.
9. (I) `.venv/bin/python -m pytest -q`, then open the PR with screenshots.

## Done criteria
Batch creation
- [ ] `POST /batches {name, objectids:[a,b]}` with synced features and no reports gives `201`, a `Location` header, two `draft` reports with `batch_id` set, and `batch.created` + `batch.reports_added` events. A report with no batch is attached, not duplicated.
- [ ] Unknown objectid → `422`, listing it in `details`, with no batch row created. A duplicate name → `409`. A report in another batch → `409` with `details.report_ids`, and nothing moved. Archived → `409`. More than one of `objectids`/`filter`/`source` → `422`. An empty filter result → `422`.
- [ ] `filter {risk_rate:"High"}` selects exactly the reports that `GET /reports?risk_rate=High` returns.
- [ ] `source:"eagle_cove_ha"` with `profile:"default"` → `422`. Without a profile, the batch profile is `eagle_cove`, and `active_job.type == "sync_batch_source"`.

Eagle Cove import (sync job)
- [ ] With HA features OBJECTID 1, 2, 3 (one with a null geometry) and a **pre-existing default-layer feature and report at objectid 2**, running the worker gives:
  - features `-1, -2, -3` with the HA attrs and points;
  - three draft reports in the batch with objectids `-1, -2, -3`;
  - the default report and feature for objectid 2 byte-for-byte unchanged.
  The job succeeds with `result.created == 3`. `get_access_token` was called with the `WILDWOODRISK_*` values and `fetch_all_features` with `EAGLE_COVE_HA_LAYER_URL`.
- [ ] Re-running sync after an attribute change updates `features.attributes` and gives `result.created == 0, updated == 3`, with no new reports. A feature removed from the layer is listed in `result.missing`, and its report is untouched.
- [ ] Unset `WILDWOODRISK_*` → the job fails after 1 attempt with a `"fetch: "` error. `RuntimeError` from `arcgis_client` is permanent, and `requests.ConnectionError` is retried.
- [ ] Sync enqueue while a report job in the batch is active → `409`. Single and bulk regenerate while a sync is active → `409` and skip (`batch_sync_active`) respectively. A second sync while one is queued → `409` with `details.job_id`.

Eagle Cove generation
- [ ] Regenerating report `-2` calls `geometry.find_feature_by_property(PARCELS_GEOJSON_PATH, "PARCEL_ID", <ParcelID>)` and `find_nearest_feature_within(parcel_geom, lat, lon, EAGLE_COVE_FOOTPRINTS_GEOJSON_PATH)`. It never calls `arcgis_public.fetch_geojson_features_in_bbox` or `find_largest_feature_within`. Version 1's `source_attributes` equals the HA attrs, and `storage_path == "reports/<id>/v1"`.
- [ ] A failed ParcelID match falls back to point-in-polygon and adds the note `"parcel: point-in-polygon fallback"`. No parcel → the job fails with `"locate: Could not find a parcel for ParcelID='…'."`. A null point → fails with `"locate: Eagle Cove feature -3 has no point geometry."`. No footprint → succeeds with `building_geom=None` passed to `compute_report` and the note `"no building footprint found"`.
- [ ] Default-source regeneration is unchanged: all existing `tests/test_generation.py` tests pass, and the `_locate_default` body matches #9's `_locate`.
- [ ] Per-report `resync=true` on a negative-objectid report → `409`, with no job created.

Bulk regenerate, progress, retry
- [ ] `POST /batches/{id}/regenerate` on 3 reports, where one already has an active job, gives `202` with 2 `enqueued` and 1 `skipped {reason:"active_job", job_id}`. Archived reports are skipped. `statuses:["draft"]` limits the set. `report_ids` outside the batch → `422`. `POST /reports/regenerate` with ids from two batches enqueues both.
- [ ] Two bulk calls in two threads at once for the same batch leave exactly one active job per report.
- [ ] Progress after enqueue shows `counts.queued == 3`, `done == false`, and all six status keys present. After running the worker with one injected permanent failure, it shows `counts.ready == 2`, `counts.failed == 1`, `done == true`, and `failures[0]` carrying that report's `job_id`, `building_id`, and `error`. It sends `Cache-Control: no-store`.
- [ ] `retry-failed` enqueues only the failed report (reusing its last job's `resync`). After a successful run, progress shows `ready == 3, failed == 0`. With no failed reports it returns `409`.

Summary sheet
- [ ] **Parity:** for the same mocked HA features, geometry, imagery, and related-layer responses, the HTML written by the `batch_summary` job is byte-identical to `scripts/generate_eagle_cove_summary.generate_summary` output. This covers row order (`2-1 < 2-2 < 2-23`), the formatted `assess_date`, risk rate `0` shown as `0`, related counts with `—` for a failed layer, and the `No parcel found`/`Imagery unavailable` placeholders.
- [ ] The file is at `STORAGE_DIR/batches/<id>/summary/<job_id>/summary.html`. `result.url` is served by `GET /files/...` with `200`. `GET /batches/{id}` returns `summary_url` equal to `result.url`. A second summary job writes a new directory and leaves the first unchanged. No `.staging-*` directory is left behind, including after a failed attempt.
- [ ] Rows use the latest version snapshot when one exists (an attribute changed after a later sync is not shown until the report is regenerated) and `features.attributes` otherwise. `result.pending` counts the rows without a version. Archived reports are excluded. Overrides are not applied (Q3).
- [ ] `default`-profile batch → `409`. A second summary while one is queued → `409` with `details.job_id`. Progress stages recorded are `related, rows, render, done`.
- [ ] `import summary_sheet`, `import generation`, and `import worker` do not import `app` (check `sys.modules` in a subprocess). `import db` imports neither `config` nor `report_builder`.

**Acceptance:** `tests/test_batch_acceptance.py` runs the full flow with HTTP calls through the Flask test client and jobs through `worker.run_once` until idle, with no import of `scripts.*`:
- [ ] Create from source; sync.
- [ ] Bulk regenerate with one injected transient-then-permanent failure, then retry-failed, until every report is `ready` with a version and images under `STORAGE_DIR`.
- [ ] Generate the summary; download it via `/files`.

Compatibility, OpenAPI, suite
- [ ] `/api/v1/openapi.json` contains every operationId in the API table with the listed status codes. The `regenerate_report` job body is unchanged (existing `tests/test_jobs_api.py` passes).
- [ ] Full suite passes with no existing test modified (`.venv/bin/python -m pytest -q`; baseline 699 passed, 2 skipped). There is no separate validation suite in this repo.
- [ ] No grounding thresholds loosened. `git diff main -- report_builder.py templates/ app.py scripts/ migrations.py` is empty. `schema_migrations` still has exactly versions 1 and 2. No new dependencies (`jinja2` already ships with Flask).

## Risks
- **The negative-objectid convention leaks.** A future caller could write a raw HA OBJECTID into `features` or `reports` and reintroduce the collision. Mitigations: one helper owns the encoding; the acceptance test seeds a deliberate collision; the audit checks every write path. If a third source appears, do Q1(a) properly.
- **HA OBJECTIDs are not stable across a layer reload.** If the owner republishes the layer, a re-sync creates new reports and lists the old ones under `missing`. `result.duplicate_building_ids` and `missing` make this visible, and nothing is deleted. Keying on `BuildingID` would need a column, which means Q1(a).
- **The copied logic drifts** from the scripts (`_locate_eagle_cove`, the summary row builder). The parity test pins the summary, and the generation test pins the call sequence. The scripts should be retired after #11.
- **Throughput.** One worker runs about 55 jobs serially (several minutes each with paid APIs). That is acceptable per D4. Run more worker processes for speed; the claim is atomic.
- **Summary job runtime.** 55 imagery calls plus retries must fit within `JOB_TIMEOUT_S` (900 s). Per-row progress keeps the heartbeat fresh, and a timeout is transient and retried. We would notice through `"timed out"` errors on the summary job.
- **Snapshot vs live.** The summary reflects the last regeneration, not live field data. That is intended (Q3), but users who expect the script's live behavior need the recipe in the README: sync, regenerate, summary.
- **Per-report HTML is still missing until #11** (Q2). If #11 slips, the acceptance criterion is only partly met. That is called out in the PR description.
- **Batch staging directories are visible under `/files`** while a job runs, as in #9, until #12.
