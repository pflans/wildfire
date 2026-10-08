# API foundation: versioning, errors, validation, pagination, docs, health
status: approved
audit: not-required
issue: #7 (epic #22, milestone "Report Management App")

## Goal
Add the JSON API foundation that #8 to #12 build on, as assigned by D2 of `docs/architecture/report-management-app.md`:
a `create_app()` app factory, an `/api/v1` blueprint, one JSON error format, request validation, pagination, sorting and filtering conventions, a generated OpenAPI spec with interactive docs, and a health check.
A sample endpoint (`/api/v1/properties`) and tests demonstrate every convention.

## Out of scope
- Report, job, batch, export, and auth endpoints (#8 to #12).
- Worker heartbeat in the health check. The worker does not exist until #9; #9 adds a `worker` entry to the health payload.
- CORS. D1 serves the SPA from the same origin as the API (the Vite dev server proxies `/api`), so no CORS headers are added. If the frontend moves to its own origin (D1 "revisit when"), add `flask-cors` scoped to `/api/`.
- Moving the legacy routes (`/`, `/sync`, `/generate-report`, `/export-report`) into a blueprint. They keep their endpoint names, so `url_for('sync')` etc. in templates still work.
- Making `config.py` stop requiring API keys at import time.

## Design

### Tooling: flask-smorest
`flask-smorest` (marshmallow + webargs + apispec) is the "light Flask extension" D2 leaves for #7 to pick. One schema declaration gives request validation, response serialization, and the OpenAPI document, so the spec cannot drift from the code. That matters because #14 generates the typed TypeScript client from the spec. Alternatives: hand-written validation plus a hand-written spec (drifts); `flask-openapi3`/`spectree` with pydantic (less mature on Flask, adds pydantic). Added to `requirements.txt`.

### App factory
`app.create_app(test_config=None)`:
- Creates the Flask app, sets `SECRET_KEY` and `DATABASE` from `config`, then applies `test_config`.
- Moves the import-time side effects (`db.init_db`, `makedirs` of `static/generated` and `export`) into the factory.
- Registers the legacy routes with `app.add_url_rule`, keeping their endpoint names.
- Calls `api.init_app(app)`.
- `app = create_app()` stays at module level, so `python app.py`, `flask --app app`, and existing tests are unchanged.

API code reads the database path from `current_app.config["DATABASE"]`. Legacy routes still read `config.DATABASE` (unchanged).

### Package layout
```
api/
  __init__.py      init_app(app): Api instance, OpenAPI config, registers blueprints
  errors.py        error schema + handlers
  pagination.py    list query args, sort parsing, page envelope
  health.py        GET /api/v1/health
  properties.py    sample endpoint
```

### Versioning
All JSON routes live under `/api/v1`. The OpenAPI document is at `/api/v1/openapi.json` and Swagger UI at `/api/v1/docs`. A breaking change ships as `/api/v2` alongside v1.

### Error format
Every error response under `/api/` is JSON:
```json
{"error": {"code": "validation_error", "message": "Request validation failed.", "details": {"query": {"per_page": ["Must be between 1 and 100."]}}}}
```
- `code` is a stable snake_case string the frontend can switch on. `message` is human readable. `details` is optional.
- Codes and statuses: `bad_request` 400, `unauthorized` 401, `forbidden` 403, `not_found` 404, `method_not_allowed` 405, `conflict` 409, `validation_error` 422, `internal_error` 500, `service_unavailable` 503. Other statuses fall back to a snake_case form of the HTTP reason phrase.
- Endpoints raise `api.errors.APIError(status, message, code=None, details=None)` or call flask-smorest `abort()`.
- Unhandled exceptions under `/api/` return a 500 `internal_error` without a traceback in the body; the exception is logged.
- Unmatched paths under `/api/` (for example `/api/v1/nope`) return the JSON 404. Non-API paths keep Flask's HTML error pages.
- The OpenAPI spec documents this schema as the `Error` component, and every operation lists its error responses.
- Every operation has an explicit camelCase `operationId` (`getHealth`, `listProperties`, `getProperty`) so the generated client (#14) has stable method names.

### Validation
Query strings and JSON bodies are declared as marshmallow schemas with `@blp.arguments(...)`. Unknown query parameters are rejected (`unknown = RAISE`) so typos like `?sort_by=` fail loudly. Failures return 422 `validation_error` with `details` keyed by location (`query`, `json`) then field.

### Pagination, sorting, filtering
- Query parameters: `page` (default 1, min 1), `per_page` (default 25, 1 to 100), `sort` (comma-separated fields, `-` prefix for descending, e.g. `sort=-synced_at,objectid`).
- Each list endpoint declares its sortable fields and a default sort. An unknown sort field is a 422. Sort fields map to fixed SQL expressions, never interpolated from user input. A unique tiebreaker column is always appended so pages are stable.
- Filters are plain query parameters named after the field (`?q=` for free-text search), declared per endpoint.
- Response envelope:
  ```json
  {"data": [...], "meta": {"page": 1, "per_page": 25, "total": 54, "total_pages": 3}}
  ```
  A page past the end returns an empty `data` with correct `meta`, not a 404.
- `api.pagination` provides `ListArgsSchema` (base query schema), `parse_sort(raw, allowed, default, tiebreaker)` returning an `ORDER BY` clause, and `page_envelope(items, page, per_page, total)`, plus `page_schema(ItemSchema)` for response documentation.

### Sample endpoint: properties
Synced ArcGIS features (the `features` table) are the property list every later screen starts from, and they do not overlap the #8 reports API.
- `GET /api/v1/properties`: paginated. Sort: `objectid`, `address`, `synced_at` (default `objectid`). Filter: `q` (case-insensitive substring of the address). Item: `objectid`, `address` (from the `UTAddPtID` attribute), `lat`, `lon`, `synced_at`.
- `GET /api/v1/properties/<int:objectid>`: one item, 404 `not_found` if missing.
- `db.list_features_page(db_path, *, q, order_by, limit, offset)` returns `(rows, total)`. The address uses `json_extract(attributes, '$.UTAddPtID')`.

### Health check
`GET /api/v1/health`: runs `SELECT MAX(version) FROM schema_migrations`. Returns 200 `{"status": "ok", "checks": {"database": {"status": "ok", "schema_version": 2}}}`, or 503 with the same shape and `"status": "error"` if the query fails. Not cached.

## Steps
1. Add `flask-smorest` to `requirements.txt`.
2. `create_app()` in `app.py`; keep `app = create_app()`.
3. `api/` package: errors, pagination, health, properties.
4. `db.list_features_page`.
5. Tests: `tests/test_api.py` (factory, errors, validation, pagination, sorting, filtering, health, OpenAPI), `tests/test_db.py` for `list_features_page`.
6. README: API section (where the docs are, conventions summary).

## Done criteria
- `create_app({"DATABASE": tmp})` builds an isolated app; no import-time `init_db` or `makedirs` remains outside the factory.
- All existing tests pass unchanged.
- `GET /api/v1/health` returns 200 with schema version; returns 503 with `status: error` when the database is unusable.
- `GET /api/v1/properties` paginates (`meta.total`, `total_pages`, empty page past the end), sorts ascending and descending on each allowed field with a stable tiebreaker, filters by `q`, and rejects unknown sort fields, unknown parameters, and out-of-range `page`/`per_page` with 422 `validation_error`.
- `GET /api/v1/properties/<missing>` returns 404 `not_found` JSON; `/api/v1/does-not-exist` returns 404 JSON; `POST /api/v1/health` returns 405 JSON; an unhandled exception in an API view returns 500 `internal_error` JSON; `/does-not-exist` still returns HTML.
- `/api/v1/openapi.json` is valid OpenAPI 3 and documents the properties and health operations, the pagination parameters, and the `Error` schema. `/api/v1/docs` serves Swagger UI.

## Risks
- flask-smorest registers an app-wide `HTTPException` handler. It is overridden so non-API paths keep HTML errors; a test covers it.
- `json_extract` needs SQLite JSON1, which is built into the SQLite bundled with supported Python versions.
