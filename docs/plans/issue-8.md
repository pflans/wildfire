# Reports API: list, view, edit, versions, archive
status: approved
audit: not-required
issue: #8 (epic #22, milestone "Report Management App")

## Goal
Add the `/api/v1/reports` endpoints that #15 to #19 build on: a filtered, sorted, paginated report list; a report detail with the current version, editable fields, overrides, and asset URLs; a `PATCH` that edits overrides in one transaction with one audit event per changed field; version history; a per-report audit log; and archive/restore instead of delete. The issue also asks for a registry of editable fields with validation (`report_fields.py`). It also needs the minimal `storage.py` and `/files` route from D5, because the #8 row of `docs/architecture/report-management-app.md` says asset URLs come from `storage.py`. Acceptance criterion: edits persist, appear in the audit log, and survive regeneration. Overrides are keyed on the report (#6), so a new version from `db.save_report` leaves them in place. The tests prove this through the API.

## Out of scope
- **Applying overrides to rendered output** (the index page, export, and preview). That is #17. After this change, rendered reports still show source values only. The API's `value`, `risk_rate`, and `total_score` are *effective* values (the override wins), so for an edited report they differ from the rendered page until #17 lands.
- Optimistic locking, ETags, and `If-Match`. Last write wins.
- Regeneration and jobs (#9), batch edits and batch endpoints (#10), export (#11), auth and the real actor (#12).
- Hard delete. Retention of old versions (D5: "#8 provides manual archiving for now").
- Editing `batch_id` or `profile` on a report.
- Moving `/generate-report` output into `STORAGE_DIR` or setting `storage_path`. That is #9. Until then every version has `storage_path` NULL, so every asset URL is null (see Design).
- `storage.version_dir`, `open_file`, and `delete_version`. #8 only needs `asset_url` and the file route. #9 adds the write side.
- Defining which ArcGIS attributes beyond the registry below are editable (for example individual `z1_*` items). Adding one later is a one-line registry entry.

## Design

### Changes to the starting design
The starting design mostly holds up against the code. These are the places where I changed it, and why:
- **Exception names.** Use `db.NotFoundError(ValueError)` and `db.ConflictError(Exception)` instead of `NotFound`/`Conflict`, so they do not shadow `werkzeug.exceptions.NotFound` in modules that import both. `set_report_status`, `set_override`, and `get_effective_profile` now raise `NotFoundError` for a missing report. It subclasses `ValueError`, so the existing `pytest.raises(ValueError)` tests in `tests/test_db.py` still pass.
- **Registry attribute name.** Call the registry's "where the source value comes from" attribute `origin` (`version` | `attributes` | `annotation`), not `source`. In the API, `fields[name].source` is the source *value*, so one word with two meanings would confuse #17's code.
- **`current_version` name clash.** The list item has `current_version: int`. The detail reuses the list item schema and keeps `current_version` as an int. It adds the full current version object as `version`. One key with two types across schemas would produce a confusing generated TypeScript client (#14).
- **`updated_at`.** `apply_overrides`, `archive_report`, and `restore_report` bump `reports.updated_at` when they change something. The list's default sort is `-updated_at`, so an edited report moves to the top. The existing `set_override`/`clear_override` keep their behavior exactly (they do not bump it), as the starting design requires.
- **Score overrides are integers** (`Integer(strict=True)`), not floats. Every ArcGIS score in fixtures and rubrics is an int. A float field would store `3.0` and change formatting when #17 renders it. `score_str` can be negative, so score fields have no lower bound.

### Module layout
```
report_fields.py   editable-field registry (top level, so #17's renderer can import it without Flask)
storage.py         STORAGE_DIR root, asset_url(), files route view
api/reports.py     the blueprint
db.py              new errors, list/page queries, apply_overrides, archive/restore
config.py          STORAGE_DIR env var
app.py             app.config["STORAGE_DIR"], /files/<path:path> route
```

### Editable field registry (`report_fields.py`)
`FieldSpec` is a frozen dataclass with these attributes: `name`, `label`, `origin`, `field` (a marshmallow field instance used to validate the override value), and `kind` (`"number" | "integer" | "boolean" | "string" | "text"`, for #17 and the UI). Public API:
- `FIELDS: dict[str, FieldSpec]` (insertion order is the display order).
- `validate(name, value) -> value`: raises `marshmallow.ValidationError`. The API maps an unknown name to the message `"Unknown field."`.
- `source_value(spec, version_row, attrs)`: for `version` fields, the version column (`in_wui_zone` converted 0/1 → bool); for `attributes` fields, `attrs.get(name)`; for `annotation` fields, `None`. Returns `None` if the version or attrs are missing.

| name | origin | validation | label |
|---|---|---|---|
| `parcel_acres` | version | Float ≥ 0 | Parcel size (acres) |
| `building_sqft` | version | Float ≥ 0 | Building size (sq ft) |
| `in_wui_zone` | version | Boolean (strict: JSON `true`/`false` only) | In WUI zone |
| `fire_station_name` | version | String, 1 to 200 characters | Nearest fire station |
| `fire_station_distance_mi` | version | Float ≥ 0 | Fire station distance (mi) |
| `site_slope_building_deg` | version | Float 0 to 90 | Slope at building (°) |
| `site_slope_parcel_deg` | version | Float 0 to 90 | Slope across parcel (°) |
| `risk_rate` | attributes | String, 1 to 50 characters | `ATTRIBUTE_LABELS["risk_rate"]` |
| `score_z1`, `score_z2`, `score_z3`, `score_str`, `score_acc` | attributes | Integer(strict), no range | `ATTRIBUTE_LABELS[...]` |
| `recommendations` | attributes | String, up to 10000 characters | Assessor recommendations |
| `comments` | attributes | String, up to 10000 characters | `ATTRIBUTE_LABELS["comments"]` |
| `notes` | annotation | String, up to 10000 characters | Internal notes |

Float fields reject NaN and Infinity (marshmallow's default `allow_nan=False`). This matters because Flask's JSON parser accepts the `NaN` literal. Labels for attribute fields are imported from `report_builder.ATTRIBUTE_LABELS`, so they do not drift. `score_tot` is not editable: it is derived, and the effective total is recomputed from effective components. The override field namespace is the bare field name. This is the namespace #6 deferred. The registry guarantees that version column names and attribute names do not collide.

### Effective values
`value = override if overridden else source`. `overridden` is true when an override row exists, even if its value equals the source. Effective attrs = source attrs (latest version's `source_attributes_json`, else the live `features.attributes`, else `{}`), with attribute-origin overrides applied on top. Detail computes `total_score = report_builder._total_score(effective_attrs)` in Python, and `risk_rate = effective_attrs.get("risk_rate")`.

The list must filter and sort on the same two values in SQL, so `db.py` builds them with SQL expressions:
- `eff(f) = CASE WHEN o_f.report_id IS NOT NULL THEN json_extract(o_f.value_json, '$') ELSE json_extract(attrs, '$.' || f) END`, with one `LEFT JOIN report_overrides o_f ON o_f.report_id = r.id AND o_f.field = 'f'` per score field and for `risk_rate`. Field names come from `report_builder.SCORE_COMPONENT_FIELDS`, never from the request.
- `total_score = CASE WHEN <no component has typeof IN ('integer','real')> THEN NULL ELSE SUM over components of (CASE WHEN typeof(eff) IN ('integer','real') THEN eff ELSE 0 END) END`.
- Parity with `_total_score`: `json_extract` returns JSON strings as `text` (Python `str`, excluded in both), JSON `null` as NULL (excluded in both), and JSON `true`/`false` as integer 1/0. Python counts `True` too, because `bool` is a subclass of `int`. So the results match. A test pins the SQL value to `_total_score` on fixtures that include each of these cases.

### `db.py` additions
- `class NotFoundError(ValueError)` and `class ConflictError(Exception)`.
- `_set_override(conn, report, field, value, actor)` and `_clear_override(conn, report, field, actor)`: conn-level internals taken from the current helpers, with the same SQL and audit events (`override.set` with field/before/after; `override.cleared` with field/before). `set_override` and `clear_override` become thin wrappers with unchanged behavior and return values. `set_override` still writes an event even for a same-value set, and `clear_override` still returns False without an event when there is nothing to clear.
- `apply_overrides(db_path, report_id, changes: dict, actor=None) -> list[str]` (the changed field names). One `BEGIN IMMEDIATE`. Raises `NotFoundError` if the report is missing and `ConflictError` if its status is `archived`, both before any write. For each field (in sorted order, so event order is deterministic): `None` → clear if present, otherwise no-op. Otherwise → compare `json.dumps(value)` with the stored `value_json`. If they are equal, skip it (no-op, no event). Otherwise set it. If anything changed, bump `reports.updated_at` once. Field names are not validated here (the db stays generic). The API validates against the registry first.
- `archive_report(db_path, report_id, actor=None) -> bool`: in one transaction. Missing → `NotFoundError`. Status `queued`/`generating` → `ConflictError`. Already `archived` → return False, no event. Otherwise set status `archived`, bump `updated_at`, emit `report.archived` `{"from": old, "to": "archived"}`, and return True.
- `restore_report(db_path, report_id, actor=None) -> str` (new status): not archived → `ConflictError`. New status is `ready` if the report has any version, else `draft`. Emit `report.restored` `{"from": "archived", "to": new}`. I rejected restoring the pre-archive status from the audit trail: archiving is only allowed from draft/ready/failed, and "ready if it has a version" is deterministic and needs no event lookup.
- `list_reports_page(db_path, *, q=None, statuses=None, batch_id=None, risk_rate=None, total_score_min=None, total_score_max=None, generated_from=None, generated_to=None, sort=(("updated_at", True),), limit=25, offset=0) -> (rows, total)`. One CTE: latest version per report (`version = MAX(version)`), `LEFT JOIN` features and batches, `attrs = COALESCE(v.source_attributes_json, f.attributes)`, effective profile `COALESCE(r.profile, b.profile, 'default')`, `override_count` subquery, and effective `risk_rate`/`total_score` as above. Filters:
  - `q`: `LIKE` with the same escaping as `list_features_page`, ORed over `json_extract(attrs,'$.UTAddPtID')`, `'$.ParcelID'`, and `'$.BuildingID'`. SQLite `LIKE` is case-insensitive for ASCII. Values are cast to text, because ParcelID can be numeric.
  - `statuses`: `status IN (...)`. When `statuses` is None: `status != 'archived'`.
  - `risk_rate`: `lower(eff_risk_rate) = lower(?)`.
  - `total_score_min`/`total_score_max`: inclusive. A NULL total never matches a score filter.
  - `generated_from`/`generated_to` (ISO dates): `substr(generated_at, 1, 10) BETWEEN ? AND ?` (inclusive, UTC dates). Reports with no version never match a date filter.

  Sort map `REPORT_SORT_COLUMNS`: `id`, `address`, `status`, `updated_at`, `generated_at`, `total_score`, each mapped to a fixed expression. `id ASC` is appended unless `id` is already in the sort. NULLs sort first ascending and last descending (SQLite default), and the README documents this.
- `get_report_summary(db_path, report_id)`: the same query for one id with no status filter. Returns a row or None.
- `list_versions_page(db_path, report_id, *, descending=True, limit, offset) -> (rows, total)`.
- `list_audit_events_page(db_path, report_id, *, descending=True, limit, offset) -> (rows, total)`, ordered by `id`.
- `count_versions(db_path, report_id)`, or fold the count into `get_report_summary` as `version_count`. The implementer chooses.

### Storage and assets (`storage.py`, D5)
- `config.STORAGE_DIR = os.environ.get("STORAGE_DIR", "storage")`. `create_app` sets `app.config["STORAGE_DIR"]` (overridable by `test_config`). `.gitignore` gets `storage/`. The factory does **not** create the directory (no new import-time or factory side effects).
- `storage.root()`: `os.path.abspath(current_app.config["STORAGE_DIR"])`.
- `storage.asset_url(storage_path, relpath)`: returns `None` if either argument is falsy, else `/files/<storage_path>/<relpath>` with each segment URL-quoted. No cache-busting query: version dirs are immutable (D5).
- `storage.serve_file(path)`: `send_from_directory(root(), path)`. Werkzeug's `safe_join` rejects `..` and absolute paths with 404. `app.py` registers it as `/files/<path:path>` (endpoint `files`, GET only). It is not under `/api/`, so errors stay HTML. Auth is #12 (D5 / #12 row).
- `storage.version_assets(version_row)` returns `{"map_image": url|None, "streetview_image": url|None}` and adds `photo_urls` to each parsed location of concern:
  - `map_image` = `asset_url(storage_path, map_image_path)`.
  - `streetview_image` is the same for `streetview_image_path`, but only when `streetview_status == 'OK'`. This matches `app._build_report_view`.
  - Each location gets `photo_urls = [asset_url(storage_path, f"images/{name}") for name in photos]`. This matches `_location_of_concern_rows`.
  - Assumption that #9 must honor: for storage versions, `map_image_path`/`streetview_image_path` are relative to the version dir (`images/map.png`, which is what `compute_report` returns).
- Why legacy and `/generate-report` versions (`storage_path` NULL) get null URLs: `static/generated/` uses fixed filenames shared by every property and overwritten on each generation, so those files cannot be attributed to a specific version. Returning a `/static/generated/...` URL would show the wrong report's image. The raw `map_image_path` etc. are still returned.

### Endpoints (`api/reports.py`, blueprint `reports`, `url_prefix="/api/v1/reports"`, added to `api.BLUEPRINTS`)
All views read `current_app.config["DATABASE"]`. The actor comes from one helper, `_actor()`, which returns `None` and is commented as the #12 hook. The API does not read a client-supplied actor. `db.NotFoundError` → `abort(404, "Report <id> not found.")`. `db.ConflictError` → `abort(409, <message>)`. Every operation documents its error responses with `alt_response`.

| Method and path | operationId | Notes |
|---|---|---|
| `GET /api/v1/reports` | `listReports` | `ReportListArgsSchema(ListArgsSchema)`: `q`, `status` (comma-separated; every part must be in `db.STATUSES`, else 422 under `query.status`), `batch_id` (int), `risk_rate`, `total_score_min`/`total_score_max` (Float), `generated_from`/`generated_to` (Date). `@validates_schema`: min > max → 422, from > to → 422. Sort default `-updated_at`. Response: `page_schema(ReportSummarySchema)`. |
| `GET /api/v1/reports/{id}` | `getReport` | `ReportDetailSchema`. |
| `PATCH /api/v1/reports/{id}` | `updateReport` | Body `{"overrides": {field: value \| null}}`. `overrides` is required. An empty object is a valid no-op (200, no events). Unknown top-level keys → 422 (marshmallow RAISE). Each field goes through `report_fields.validate`. All errors are collected into `details.json.overrides.<field>` before anything is written, so one bad field means nothing is written. Archived → 409. Response: `ReportDetailSchema`. |
| `DELETE /api/v1/reports/{id}` | `archiveReport` | Soft archive, 200 with `ReportDetailSchema`. Idempotent. 409 when `queued`/`generating`. |
| `POST /api/v1/reports/{id}/restore` | `restoreReport` | 200 with `ReportDetailSchema`. 409 if not archived. |
| `GET /api/v1/reports/{id}/versions` | `listReportVersions` | Paginated. Sort field `version` only, default `-version`. 404 if the report is missing. Item `ReportVersionSummarySchema`. |
| `GET /api/v1/reports/{id}/versions/{version}` | `getReportVersion` | `ReportVersionSchema`. 404 if the report or version is missing. |
| `GET /api/v1/reports/{id}/audit-events` | `listReportAuditEvents` | Paginated. Sort field `id` only, default `-id` (newest first). 404 if the report is missing. Item `AuditEventSchema`. |

Schemas:
- `ReportSummarySchema`: `id`, `objectid`, `address` (`UTAddPtID`), `parcel_id`, `building_id` (Raw, because they can be numbers or strings), `batch_id`, `profile` (effective), `status`, `current_version` (int\|null), `generated_at` (null if no versions), `risk_rate`, `total_score` (Float\|null), `override_count`, `created_at`, `updated_at`.
- `ReportDetailSchema(ReportSummarySchema)` adds:
  - `version_count`.
  - `version` (`ReportVersionSchema` \| null).
  - `fields`: an object keyed by registry name, in registry order, each `{label, origin, kind, source, override, value, overridden}`. Every registry field is present, even when null.
  - `overrides`: a list of `{field, value, created_by, created_at, updated_at}`, sorted by field. It includes stored overrides whose field is no longer in the registry, so nothing is hidden.
- `ReportVersionSummarySchema`: `version`, `generated_at`, `created_at`, `created_by`, `storage_path`.
- `ReportVersionSchema`: `report_id`, `version`, the 13 data columns with `historical_fires_json` → `historical_fires` (list, `[]` if NULL) and `locations_of_concern_json` → `locations_of_concern` (list with `photo_urls`), `in_wui_zone` as bool\|null, `source_attributes` (dict\|null), `assets` `{map_image, streetview_image}`, `storage_path`, `created_by`, `created_at`.
- `AuditEventSchema`: `id`, `occurred_at`, `actor`, `action`, `entity_type`, `entity_id`, `report_id`, `batch_id`, `details` (parsed dict\|null).

### Why `audit: not-required`
This change does not touch report generation, the rendered page or export, the numeric grounding guardrails, or a diff-based validation layer (none exists in this repo, per #6). `compute_report`, `report_builder`, `templates/`, and the legacy routes are unchanged. Overrides are stored but not rendered (#17 is where an audit becomes required). The only new number is the list's SQL `total_score`, which duplicates `report_builder._total_score` for filtering and sorting only. The detail endpoint calls `_total_score` itself, and a test pins the SQL value to `_total_score` on fixtures covering ints, negative ints, floats, numeric strings, nulls, booleans, missing keys, and overrides.

## Steps
Owner: **I** = implementer, **T** = test-writer.
1. (I) Editable-field registry — files: `report_fields.py` (new). Parallel with 2 and 3.
2. (I) `STORAGE_DIR` config, `storage.py`, `/files` route, `.gitignore` entry — files: `config.py`, `storage.py` (new), `app.py` (only `create_app`: config key and `add_url_rule`), `.gitignore`. Parallel with 1 and 3.
3. (I) db: errors, conn-level override internals, `apply_overrides`, `archive_report`, `restore_report`, `list_reports_page`, `get_report_summary`, `list_versions_page`, `list_audit_events_page` — files: `db.py`. Parallel with 1 and 2.
4. (I) Blueprint and schemas, registered in `BLUEPRINTS` — files: `api/reports.py` (new), `api/__init__.py`. Depends on 1 to 3.
5. (I) README "JSON API": list the reports endpoints, filters, sort fields and NULL ordering, PATCH semantics (null clears, all-or-nothing, effective values not yet rendered), archive/restore, `/files` and `STORAGE_DIR` (also under configuration) — files: `README.md`. Parallel with 4.
6. (T) Tests written from this plan's Done criteria. Can start in parallel with 1 to 5 because the names and shapes are fixed above — files: `tests/test_reports_api.py` (new), `tests/test_db.py` (append only), `tests/test_report_fields.py` (new). Do not modify existing tests.
7. (I) Run `.venv/bin/pytest -q`. Open the PR with before/after Swagger UI screenshots of `/api/v1/docs` showing the Reports operations, following CLAUDE.md's `pr-screenshots` procedure, and note "no report output changes". Before = main, after = this branch.

## Done criteria
Registry
- [ ] `report_fields.FIELDS` contains exactly the 16 names in the table, with the given `origin`. `validate` accepts a valid value for each, and rejects: negative `parcel_acres`/`building_sqft`/`fire_station_distance_mi`; slopes < 0 or > 90; `"yes"` and `1` for `in_wui_zone`; `3.5` and `"3"` for a score; `float("nan")`; empty `risk_rate`/`fire_station_name`; strings over the length limits. It accepts `-2` for `score_str`. An unknown name raises.

List `GET /api/v1/reports`
- [ ] Returns the page envelope. Each item has exactly the `ReportSummarySchema` keys. A report with no versions has `current_version`, `generated_at` null and `total_score` computed from live features.
- [ ] Attribute source is the latest version's snapshot. When the snapshot is NULL (legacy version), it falls back to live `features.attributes`. Proven by changing the feature after `save_report`: the item shows the snapshot value, and for a NULL-snapshot version it shows the live value.
- [ ] `q` matches address, ParcelID, and BuildingID case-insensitively as a substring, and treats `%`/`_` literally.
- [ ] Archived reports are excluded by default and included with `status=archived` or `status=ready,archived`. `status=bogus` → 422 `validation_error` with `details.query.status`.
- [ ] `batch_id`, `risk_rate` (case-insensitive; an override wins over the source), `total_score_min/max` (inclusive; an overridden score changes membership), and `generated_from/to` (inclusive on both ends; uses the latest version) each filter correctly and combine with each other and with `q`.
- [ ] min > max and from > to → 422. Invalid dates → 422. Unknown query params → 422.
- [ ] Each sort field works ascending and descending with an `id` tiebreaker. The default is `-updated_at`. A PATCH moves the report to the first item under the default sort. An unknown sort field → 422.
- [ ] For fixtures covering ints, a negative int, a float, a numeric string, null, a boolean, a missing key, all components non-numeric (→ null), and a score override, the list's `total_score` equals `report_builder._total_score(effective_attrs)` and equals the detail endpoint's `total_score`.

Detail `GET /api/v1/reports/{id}`
- [ ] Returns the summary keys plus `version_count`, `version`, `fields`, and `overrides`. `fields` has every registry name with `{label, origin, kind, source, override, value, overridden}`. `version` is null and version-origin `source` values are null for a draft with no versions.
- [ ] After overriding `parcel_acres` and `risk_rate`: their `value` equals the override, `source` equals the version or attribute value, and `overridden` is true. The top-level `risk_rate` is the override.
- [ ] Missing id → 404 `not_found` JSON.

Edit `PATCH /api/v1/reports/{id}`
- [ ] Setting three fields writes three overrides and exactly three `override.set` events (field/before/after, actor null) in one transaction, and returns the detail body with the new values.
- [ ] `null` clears an existing override (`override.cleared`). `null` for a field with no override writes nothing. Re-sending an identical value writes no event. An empty `overrides` object returns 200 with no events.
- [ ] An unknown field, an invalid value, a missing `overrides` key, or an extra top-level key → 422 with `details.json...`. When one field of several is invalid, no override and no event is written.
- [ ] Archived report → 409 `conflict` with nothing written. Missing report → 404.
- [ ] **Acceptance:** PATCH an override → `db.save_report` creates a new version → GET shows `current_version` incremented, the override still present, `value` still the override, and `source` equal to the new version's value. `GET .../audit-events` contains the `override.set` event and the `version.created` event.

Archive and restore
- [ ] `DELETE` sets `archived`, emits one `report.archived` `{from, to}`, and returns 200 with the detail. A second `DELETE` returns 200 with no new event. `queued`/`generating` → 409 with status unchanged.
- [ ] `POST .../restore` → `ready` when versions exist, else `draft`, and emits `report.restored`. When not archived → 409. Missing → 404 for both.

Versions and audit
- [ ] `GET .../versions` is paginated, newest first by default, `sort=version` ascending, other sort fields → 422. Missing report → 404.
- [ ] `GET .../versions/{n}` returns version n's own values (not the latest) with parsed `historical_fires`, `locations_of_concern`, `source_attributes`, and bool `in_wui_zone`. Missing version or report → 404.
- [ ] With `storage_path` NULL, every asset URL and `photo_urls` entry is null. With `storage_path='reports/1/v2'` inserted directly: `assets.map_image == "/files/reports/1/v2/images/map.png"`; `streetview_image` is null unless `streetview_status == 'OK'`; each location's `photo_urls` are `/files/reports/1/v2/images/<photo>`.
- [ ] `GET .../audit-events` is paginated, newest first, with `details` parsed, and contains only that report's events.

Files route
- [ ] With `STORAGE_DIR` set to a tmp dir containing `reports/1/v2/images/map.png`, `GET /files/reports/1/v2/images/map.png` returns 200 with the bytes. A missing file → 404. `/files/../api.db` and encoded traversal → 404 and never serve a file outside `STORAGE_DIR`.

db
- [ ] `apply_overrides`, `archive_report`, `restore_report` behave as above at the db level, including `NotFoundError` (an instance of `ValueError`) and `ConflictError`. `set_override`/`clear_override` behave exactly as before (existing tests pass unchanged).
- [ ] If an exception is injected (monkeypatched) after the first change inside `apply_overrides`, no overrides or events from that call remain.

OpenAPI and suite
- [ ] `/api/v1/openapi.json` contains operationIds `listReports`, `getReport`, `updateReport`, `archiveReport`, `restoreReport`, `listReportVersions`, `getReportVersion`, `listReportAuditEvents`, each with its documented 404/409/422 responses where applicable.
- [ ] Full test suite passes (`.venv/bin/pytest -q`; baseline 416 passed) with no existing test modified. There is no separate validation suite in this repo.
- [ ] No grounding thresholds loosened. `report_builder.py`, `templates/`, and the legacy routes are unchanged (`git diff main -- report_builder.py templates/` is empty).
- [ ] No new dependencies.

## Risks
- **SQL/Python total-score drift.** A future change to `_total_score` or `SCORE_COMPONENT_FIELDS` that is not mirrored in SQL would make list filters disagree with the detail. The parity test detects this. The SQL builds its component list from `SCORE_COMPONENT_FIELDS`, so adding a field stays consistent.
- **Effective values differ from the rendered report** until #17. A user who edits `risk_rate` sees it in the list but not on the page. The README and PR description say so.
- **`save_report` sets `status='ready'` unconditionally**, so `/generate-report` on an archived report un-archives it. Explicit regeneration is arguably user intent. #9 should refuse to enqueue archived reports. This is noted for #9 and not changed here.
- **Concurrent PATCHes** are last-write-wins (no ETag). Each PATCH is atomic and fully audited, so lost updates are visible in the audit log.
- **List query cost** is one `json_extract` per field per row with no index. That is fine at hundreds of reports. Revisit with generated columns if it reaches thousands (D3 "revisit").
- **`/files` is unauthenticated** until #12, but there are no files in `STORAGE_DIR` until #9 writes them.
- **Screenshots:** Swagger UI loads its assets from the jsdelivr CDN, so the headless browser needs network access.
