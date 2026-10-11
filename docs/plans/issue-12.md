# Authentication and permissions
status: approved
audit: not-required
issue: #12 (epic #22, milestone "Report Management App")

## Open questions (defaults taken; confirm on the PR)
- **Q1. Working sign-in form.** No open frontend issue owns the sign-in form, and `frontend/src/pages/LoginPage.tsx` says "Sign-in is not available yet". Once this lands, every protected page redirects to `/login`. Without a form there, the only way to sign in is Swagger UI at `/api/v1/docs`. **Default: include the smallest working form** (username, password, submit, error message, then go to `next`). Include `AuthProvider` loading `GET /auth/me`. No sign-out button, user menu or role-aware UI; those belong to the frontend issues (#15 to #19). If you would rather split this out, steps 6 and 7 move to a new frontend issue and the backend ships alone.
- **Q2. Default secret key.** `config.FLASK_SECRET_KEY` falls back to `"dev-secret-change-me"`. With signed-cookie sessions, that fallback lets anyone forge a session. **Default: log a warning at startup when the fallback is used, and do not fail.** Failing hard is safer, but it could break the staging deploy if `/opt/wildfire-staging/.env` does not set `FLASK_SECRET_KEY`, and that cannot be checked from here. The README and `.env.example` will say it is required.
- **Q3. Admin-only API.** **Default: no user-management API.** Users are managed with a CLI and an env-seeded bootstrap admin, as the brief asks. So today `admin` has the same API permissions as `editor`. The role exists so a later users API (or admin-only operations) can use it without another migration.

## Goal
Every route except a short public allowlist requires a signed-in user. Sign-in uses same-origin session cookies (architecture D1 and the #12 row of the issue table). There are three hierarchical roles: `viewer` < `editor` < `admin`. Each API endpoint, legacy route, `/files` and `/static` gets a permission check, and the checks are tested. The audit log records the signed-in user's username as `actor` for web requests. The worker, CLI and migrations record a `system:*` actor. As a result, no new audit event has a NULL actor.

## Out of scope
- SSO/OIDC, API tokens, CORS. Revisit these when the frontend moves to its own origin (D1).
- Self-signup, password reset by email, a users admin API or UI (Q3), MFA.
- Login rate limiting or lockout. Failed logins are logged; throttling is a follow-up.
- Server-side session store or revoking a single session. A per-user `session_epoch` revokes all of a user's sessions instead (see Design).
- Frontend beyond Q1: sign-out button, showing the user's name, hiding edit controls from viewers. Those belong to #15 to #19. Until then the backend returns 403 to a viewer's write attempts.
- An `actor_user_id` column on `audit_events` (#6 left room for one). Usernames are immutable, so the text actor is enough.
- Report generation, rendering, templates and the grounding and validation layers are unchanged. No LLM or report-content code is touched.

## Design

### Auth approach: Flask signed-cookie session
- After login, `session` holds `{"uid": <user id>, "epoch": <users.session_epoch>}`. Flask's built-in cookie session is signed with `SECRET_KEY`, so no new dependency and no session table are needed.
- Cookie settings in `create_app`:
  - `SESSION_COOKIE_HTTPONLY=True` (the Flask default)
  - `SESSION_COOKIE_SAMESITE="Lax"`
  - `SESSION_COOKIE_SECURE` from env `SESSION_COOKIE_SECURE` (default false; README says to set it to true behind HTTPS)
  - `PERMANENT_SESSION_LIFETIME` from `SESSION_LIFETIME_HOURS` (default 12). `session.permanent = True`. Flask refreshes the cookie on each request, so this works as an idle timeout.
- On each request, `auth.load_user()` (an `app.before_request` hook) reads the user row by `uid`. If the user is missing, disabled, or the epoch differs, it clears the session and the request is treated as anonymous. Role changes therefore take effect on the next request. A password change or disable bumps `session_epoch`, which signs out all of that user's sessions.
- Login calls `session.clear()` before setting the new values, which prevents session fixation.
- Password hashing uses `werkzeug.security.generate_password_hash` (default scrypt) and `check_password_hash`. Werkzeug ships with Flask, so nothing is added to `requirements.txt`. When the username is unknown, login still checks the password against a fixed dummy hash, so response timing does not reveal which usernames exist.
- **Rejected:**
  - Flask-Login: it adds a dependency, and we would still write the role and epoch logic ourselves.
  - A server-side session table: revoking a single session is not needed yet.
  - API tokens: the frontend is same-origin (D1).

### Users storage: migration 3 `users`
```
users(
  id INTEGER PRIMARY KEY,
  username TEXT NOT NULL UNIQUE,          -- lowercase, ^[a-z0-9._-]{1,64}$ (no ':' so it can never collide with 'system:*' actors)
  password_hash TEXT NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('viewer','editor','admin')),
  disabled INTEGER NOT NULL DEFAULT 0,
  session_epoch INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL, last_login_at TEXT NULL
)
```
`migrations.py` appends `(3, "users", _users)`, using one `conn.execute` per statement as that file requires.

New `db.py` helpers:
- `create_user(db_path, username, password_hash, role, actor)`
- `get_user(db_path, user_id)`
- `get_user_by_username(db_path, username)`
- `list_users(db_path)`
- `set_user_role(db_path, username, role, actor)`
- `set_user_password(db_path, username, password_hash, actor)`: bumps the epoch
- `set_user_disabled(db_path, username, disabled, actor)`: bumps the epoch
- `record_login(db_path, user_id)`

Each write emits an audit event (`user.created`, `user.role_changed`, `user.password_changed`, `user.disabled` or `user.enabled`) with `entity_type='user'`, `entity_id=<user id>`, and `report_id`/`batch_id` NULL. These events never contain password hashes. `db.py` takes hashes, not passwords, so it stays free of Werkzeug.

### Creating users: CLI plus env bootstrap (no signup)
- `flask users create <username> --role viewer|editor|admin`, then `set-password <username>`, `set-role <username> <role>`, `disable <username>`, `enable <username>`, `list`. Registered with `app.cli.add_command` in `create_app`.
- Passwords come from a hidden prompt with confirmation, or from `--password-stdin` for scripts. The minimum length is 12. The CLI's actor is `system:cli`.
- **Bootstrap admin:** if `BOOTSTRAP_ADMIN_USERNAME` and `BOOTSTRAP_ADMIN_PASSWORD` are both set and no user has that username, `create_app` creates that user as `admin` with actor `system:bootstrap`. The bootstrap never overwrites an existing user's password or role, so it is idempotent and safe to leave set.
- Staging needs the bootstrap. The staging container runs without a volume (`staging-deploy.yml`), so the database starts fresh on each deploy and a CLI-created user would be lost. Document both variables in `.env.example` and the README.

### Roles and the permission rule
`auth.ROLES = ("viewer", "editor", "admin")`, ordered. `has_role(user, minimum)` compares their positions in that order.

Policy is **fail-closed and lives in one place**, `auth.policy_for(endpoint, method)`:
1. If the endpoint is in `PUBLIC_ENDPOINTS`, no login is needed.
2. If the endpoint is in `ENDPOINT_ROLES` (explicit overrides), that minimum role applies.
3. If the endpoint is under the API blueprints, `/files` or `/static`: GET and HEAD need `viewer`, any other method needs `editor`.
4. Anything else, i.e. an endpoint registered without a policy, gets 403 for everyone. A test walks `app.url_map` so a new route without a policy fails CI (see Done criteria).

Rejected: per-view decorators. They are easy to forget on a new route, and with a central rule one test can enumerate the whole URL map.

**Permission matrix (every route that exists today):**

| Route | Endpoint(s) / operationId | Anonymous | viewer | editor | admin |
|---|---|---|---|---|---|
| `GET /info` | `info` | yes | yes | yes | yes |
| `GET /api/v1/health` | `getHealth` | yes | yes | yes | yes |
| `GET /api/v1/openapi.json`, `/api/v1/docs` | flask-smorest `api-docs.*` | yes | yes | yes | yes |
| `POST /api/v1/auth/login` (new) | `login` | yes | yes | yes | yes |
| `POST /api/v1/auth/logout` (new) | `logout` | yes (no-op 204) | yes | yes | yes |
| `GET /api/v1/auth/me` (new) | `getCurrentUser` | 401 | yes | yes | yes |
| SPA shell: `/reports*`, `/batches*`, `/jobs*`, `/login*`, `/assets/*`, `/favicon.svg` | `spa_*` | yes | yes | yes | yes |
| `GET /api/v1/properties`, `/properties/{objectid}` | `listProperties`, `getProperty` | 401 | yes | yes | yes |
| `GET /api/v1/reports`, `/reports/{id}`, `/versions`, `/versions/{v}`, `/audit-events` | `listReports`, `getReport`, `listReportVersions`, `getReportVersion`, `listReportAuditEvents` | 401 | yes | yes | yes |
| `GET /api/v1/reports/{id}/export`, `/versions/{v}/export` | `exportReport`, `exportReportVersion` | 401 | yes | yes | yes |
| `PATCH /api/v1/reports/{id}` | `updateReport` | 401 | 403 | yes | yes |
| `DELETE /api/v1/reports/{id}` | `archiveReport` | 401 | 403 | yes | yes |
| `POST /api/v1/reports/{id}/restore` | `restoreReport` | 401 | 403 | yes | yes |
| `POST /api/v1/reports/regenerate`, `/reports/{id}/regenerate` | `regenerateReports`, `regenerateReport` | 401 | 403 | yes | yes |
| `GET /api/v1/jobs/{id}` | `getJob` | 401 | yes | yes | yes |
| `GET /api/v1/batches`, `/batches/{id}`, `/progress`, `/summary`, `/export` | `listBatches`, `getBatch`, `getBatchProgress`, `downloadBatchSummary`, `exportBatch` | 401 | yes | yes | yes |
| `POST /api/v1/batches` | `createBatch` | 401 | 403 | yes | yes |
| `POST /api/v1/batches/{id}/sync`, `/regenerate`, `/retry-failed`, `/summary` | `syncBatch`, `regenerateBatch`, `retryFailedBatchReports`, `generateBatchSummary` | 401 | 403 | yes | yes |
| `GET /files/<path>` | `files` | 401 | yes | yes | yes |
| `GET /static/<path>` (legacy page CSS and `static/generated/*` property images) | `static` | 401 | yes | yes | yes |
| `GET /` (legacy page), `GET /report.pdf` | `index`, `report_pdf` | 302 to `/login?next=<path>` | yes | yes | yes |
| `POST /sync`, `/generate-report`, `/export-report` (legacy) | `sync`, `generate_report`, `export_report` | 302 to `/login?next=/` | 403 | yes | yes |

Notes:
- `/files` is protected as D5 requires. The planned `/reports/.../preview` route (#16) does not exist yet. Rule 4 means it will 403 until it gets a policy, so #16 cannot ship it unprotected by accident.
- `/static` is protected because `static/generated/` holds the legacy page's property map and street-view images. Only the legacy page uses `/static`; the SPA uses `/assets`.
- The OpenAPI document and Swagger UI stay public. They contain no data, `scripts/dump_openapi.py` and `test_dump_openapi` read the spec without a session, and Swagger UI's "Try it out" works once you have signed in through `POST /auth/login`.
- `/info` stays public because the staging smoke test curls it.

**How denials look:**
- Under `/api/`: 401 `{"error": {"code": "unauthorized", ...}}` or 403 `{"code": "forbidden"}`, in the standard error body (`api/errors.py` already maps both codes). The frontend already redirects to `/login` on 401.
- Legacy HTML routes when anonymous: 302 to `/login?next=<path>`. For POSTs, `next` is `/`.
- `/files` and `/static` when anonymous: plain 401. They are sub-resources, so a redirect would make no sense.
- Non-API 403s are plain-text `abort(403)`.
- A request with no matched endpoint (404 or 405) skips the policy, so unknown paths still return 404.

### API: `/api/v1/auth` (new `api/auth.py`, registered in `api.BLUEPRINTS`)
- `POST /login` takes `{"username", "password"}`. It returns 200 with `UserSchema` `{id, username, role}`, or 401 with code `invalid_credentials` and a single message for an unknown user, a wrong password or a disabled user. Usernames are lowercased before lookup. It updates `last_login_at`, and logs failures with the username only.
- `POST /logout` clears the session and returns 204, whether or not anyone was signed in.
- `GET /me` returns 200 with `UserSchema`, or 401.
- OpenAPI:
  - add a `sessionCookie` security scheme (apiKey, in cookie, name `session`);
  - mark operations with it by default, and override with `security: []` on public ones;
  - add 401/403 alternate responses through one helper, so every protected operation documents them.
  - Regenerate `frontend/openapi.json` and `frontend/src/api/schema.d.ts` with `npm run gen:api`. `test_dump_openapi` and `check-api-types` enforce this.

### CSRF for cookie sessions
- First layer: `SameSite=Lax`. Modern browsers do not send the cookie on cross-site POST, PATCH or DELETE.
- Second layer: an **Origin check** in `before_request` for every unsafe method (POST, PUT, PATCH, DELETE) on every route, including login (to prevent login CSRF) and the legacy form posts.
  - If `Origin` is present, its scheme, host and port must match `request.host_url`, or appear in `CSRF_TRUSTED_ORIGINS` (comma-separated env, default empty).
  - If `Origin` is absent, the `Referer` origin is checked the same way.
  - If both are absent, the request is allowed. Browsers always send `Origin` on unsafe-method fetches and form posts, so only non-browser clients such as curl and the test client reach this branch.
  - A failure returns 403 with code `csrf_failed` (JSON under `/api/`, plain text elsewhere).
- This works with the Vite dev proxy as configured. `vite.config.ts` does not set `changeOrigin`, so `Host` and `Origin` both stay `localhost:5173`.
- **Rejected:**
  - Synchronizer tokens (Flask-WTF): a new dependency, plus a token-fetch round trip in the SPA and hidden fields in the legacy forms.
  - A required custom header: it needs a frontend client change and breaks the legacy HTML forms.

### Recording the actor
- `auth.current_actor()` returns `g.user["username"]`, or None if no one is signed in, which cannot happen on protected routes. `api.reports._actor` and `api.batches._actor`, the existing #12 hooks, return it. The API still ignores any `actor` the client sends, so `test_patch_ignores_client_supplied_actor` keeps passing, but now asserts the username.
- Legacy `/generate-report` passes `actor=current_actor()` to `db.save_report`. That parameter already exists.
- **System actors**, as constants in `db.py`: `SYSTEM_WORKER = "system:worker"`, `SYSTEM_CLI = "system:cli"`, `SYSTEM_BOOTSTRAP = "system:bootstrap"`. The migration keeps its literal `'system:migration'`.
- Today the worker writes a mix of actors:
  - `"system:worker"` for versions, through `generation.JobContext`;
  - the raw `worker_id` (`host:pid`) in `claim_next_job`, `complete_batch_job` and `complete_batch_sync`;
  - NULL in `fail_job` from the worker, and in `sweep_stale_jobs`.

  Normalize all of these to `db.SYSTEM_WORKER`:
  - change the three `actor=worker_id` sites;
  - give `sweep_stale_jobs` an `actor=SYSTEM_WORKER` default;
  - have `worker.py` pass `actor=db.SYSTEM_WORKER` to `fail_job`.

  The worker id is still recorded in `jobs.worker_id`. The `db.py` defaults of `actor=None` stay, for direct callers and existing DB tests.
- Scripts: `generate_eagle_cove_reports.py` and `generate_eagle_cove_summary.py` only render, and `generate_fixture_report.py` only calls `upsert_features`. None of them writes audit events, so they need no change. Any future script that writes should pass `db.SYSTEM_CLI`, and the README will say so.

### Test support
- New `tests/auth_support.py`:
  - `make_user(app, username="tester", role="editor")` inserts a user directly through `db.create_user`. It uses a hash precomputed once per session (scrypt is slow), so tests stay fast.
  - `sign_in(client, user)` sets `uid` and `epoch` with `client.session_transaction()`.
  - `signed_in_client(app, role="editor")` combines the two.
- Existing fixtures that build clients switch to `signed_in_client(..., role="editor")`, so every existing request keeps working unchanged:
  - `tests/batches_support.py::client`, which also covers `test_batches_api`, `test_batch_acceptance`, `test_summary_sheet` and `test_batch_generation`;
  - `test_api.py::client`;
  - `test_jobs_api.py::client`;
  - `test_reports_api.py::client`;
  - `test_generation.py::client`;
  - `test_app.py::client`. This one uses the module-level `app_module.app`, so the user is created in `app_module.app.config["DATABASE"]`.
- Ad hoc clients:
  - `test_api.py::test_unhandled_exception_is_json_500_without_internals` and `test_reports_api.py:915` sign in;
  - `test_spa.py::test_files_route_is_not_shadowed` signs in, or asserts 401, whichever keeps its intent ("/files is not the SPA");
  - SPA shell tests stay anonymous, because those routes are public.
- `TESTING=True` does **not** bypass auth. A bypass would hide missing policy.
- The test client sends no `Origin` header, so the CSRF check passes, and existing POST, PATCH and DELETE tests need no headers.

### Frontend (Q1, minimal)
- `LoginPage.tsx`: a form that posts to `/api/v1/auth/login` through the typed client. It shows "Incorrect username or password." on 401, and navigates to the validated `next` (keep the existing `//` and backslash guard) on success.
- `AuthProvider` loads `GET /auth/me` once and exposes `{ user }`. `User` gains `username` and `role`, replacing `name`.
- Use only existing design-system classes. No other pages change.

### Visible output and screenshots
- The rendered reports, summary sheet and exports are unchanged.
- With Q1, the `/login` page changes, so the PR needs before and after screenshots of `/login`. Add one screenshot of the error state, and one of the legacy `/` redirecting to `/login?next=/` while signed out, then loading after sign-in.
- If Q1 is split out, the PR has no visual changes, so write `No visual changes` under `## Screenshots` and mention the redirect behavior in the PR text.

### Why `audit: not-required`
This change does not touch report generation (`report_builder`, `generation.compute*`), rendering (`report_render`, templates), report content, numeric grounding guardrails, or the diff-based validation layer. Report-path changes are limited to:
- the actor string passed to existing `db` write calls;
- the worker's actor constant;
- an auth gate in front of the routes.

The grounding-auditor is not needed. The reviewer should confirm that the diff leaves `templates/` and the render and generation modules untouched.

## Steps
1. Migration 3 `users` and the `db.py` user helpers with their audit events; add the system-actor constants. Files: `migrations.py`, `db.py`, `tests/test_migrations.py`, `tests/test_db.py`.
2. `auth.py`, which contains:
   - the roles and `policy_for`, with `PUBLIC_ENDPOINTS` and `ENDPOINT_ROLES`;
   - `load_user` and `enforce` in `before_request`, plus the Origin check;
   - `current_actor`;
   - hashing helpers;
   - the `users` CLI group;
   - the bootstrap admin.

   Wire it into `create_app`: cookie config, `before_request`, the CLI, the bootstrap, and the secret-key warning (Q2). Add the new env vars to `config.py`. Files: `auth.py`, `app.py`, `config.py`. Depends on 1.
3. `api/auth.py` (login, logout, me), plus the OpenAPI security scheme and the shared 401/403 responses. Set `_actor()` in `api/reports.py` and `api/batches.py`, and pass the actor in legacy `generate_report`. Files: `api/auth.py`, `api/__init__.py`, `api/reports.py`, `api/batches.py`, `app.py`. Depends on 2.
4. Worker actor normalization. Files: `db.py` (the three `worker_id` sites and the `sweep_stale_jobs` default), `worker.py`, `generation.py` (use `db.SYSTEM_WORKER`), `tests/test_worker.py`. Depends on 1. **Can run in parallel with 2 and 3** if step 1's `db.py` edits have landed first.
5. Test support and fixture migration: add `tests/auth_support.py` and update the existing client fixtures listed above. Add `tests/test_auth.py`, which covers:
   - the login, logout and me flows;
   - the session epoch;
   - CSRF;
   - the URL-map coverage test;
   - the parametrized permission matrix;
   - the CLI, via `app.test_cli_runner()`;
   - the bootstrap.

   Files: `tests/*`. Depends on 2 and 3.
6. Regenerate `frontend/openapi.json` and `frontend/src/api/schema.d.ts` with `npm run gen:api`. Depends on 3.
7. (Q1) `LoginPage.tsx`, `AuthProvider.tsx`, `auth/context.ts` and their vitest tests. Files: `frontend/src/pages/LoginPage.tsx`, `frontend/src/auth/*`, `frontend/src/App.test.tsx` or a new `LoginPage.test.tsx`. Depends on 6. **Can run in parallel with 5.**
8. Docs: the README "Authentication" section (replace the "comes with #12" text), the users CLI, the env vars, and an "Errors" list entry for `unauthorized`, `forbidden`, `invalid_credentials` and `csrf_failed`. Update `.env.example`. Files: `README.md`, `.env.example`. Can run in parallel with 5 and 7.
9. Screenshots (see above), then the PR.

## Done criteria
- [ ] `GET /api/v1/reports` with no session returns 401 with body `error.code == "unauthorized"`. The same holds for every non-public `/api/v1` operation (parametrized over the matrix).
- [ ] Anonymous `GET /files/<existing file>` and `GET /static/generated/<file>` return 401. Signed in as a viewer, they return 200.
- [ ] Anonymous `GET /` and `GET /report.pdf` return 302 to `/login?next=/` and `/login?next=%2Freport.pdf` respectively. Anonymous `POST /generate-report` returns 302 to `/login?next=%2F`. The view is not called.
- [ ] `GET /info`, `GET /api/v1/health`, `GET /api/v1/openapi.json`, the SPA shell routes and `/assets/*` return the same as today with no session.
- [ ] A viewer gets 200 from every GET in the matrix. A viewer gets 403 `forbidden` from `PATCH /reports/{id}`, `DELETE /reports/{id}`, `POST /reports/{id}/restore`, `POST /reports/regenerate`, `POST /reports/{id}/regenerate`, `POST /batches`, `POST /batches/{id}/sync|regenerate|retry-failed|summary`, and legacy `POST /sync|/generate-report|/export-report`, with no database or file side effects. An editor and an admin get past the policy (status other than 401 or 403) on all of them.
- [ ] Coverage test: every rule in `app.url_map` resolves to a policy in `PUBLIC_ENDPOINTS`, `ENDPOINT_ROLES` or the blueprint/method rule, and the resolved policy equals the matrix table in the test. A route registered in a test app with no policy returns 403 even for an admin.
- [ ] `POST /auth/login` with correct credentials returns 200 `{id, username, role}` and sets a cookie with `HttpOnly` and `SameSite=Lax` (`Secure` when `SESSION_COOKIE_SECURE=true`). A wrong password, unknown user and disabled user each return 401 `invalid_credentials` with the same message. The username match is case-insensitive.
- [ ] `GET /auth/me` returns the user after login and 401 after `POST /auth/logout`. Logout returns 204 even when no one is signed in.
- [ ] After `set-password`, `disable` or a direct epoch bump, an existing session gets 401 on its next request. After `set-role viewer`, an editor's next PATCH gets 403 without signing in again.
- [ ] CSRF: a POST, PATCH or DELETE with `Origin: https://evil.example`, or with only `Referer: https://evil.example/x`, returns 403 `csrf_failed` (including `/auth/login` and legacy `/sync`). The same request with a matching `Origin`, an origin listed in `CSRF_TRUSTED_ORIGINS`, or no `Origin` and no `Referer` succeeds. GET requests are never checked.
- [ ] Actor: after an editor `alice` PATCHes a report, the `override.set` events have `actor == "alice"`. The same holds for archive, restore, regenerate, batch create, sync, regenerate, retry-failed and summary, and for the legacy `/generate-report` `version.created` event. A client-sent `actor` is ignored.
- [ ] Worker: after a regeneration job succeeds, and after one fails, and after a stale sweep, every audit event written by the worker has `actor == "system:worker"`. None is NULL, and none is a bare `host:pid`.
- [ ] CLI (`test_cli_runner`):
  - `users create bob --role viewer --password-stdin` creates the user and writes a `user.created` event with actor `system:cli` and no hash in `details`;
  - a password shorter than 12 characters, a duplicate username, a name containing `:` or uppercase input that does not normalize, and an unknown role each exit non-zero;
  - `list` prints usernames and roles, never hashes.
- [ ] Bootstrap: with `BOOTSTRAP_ADMIN_USERNAME` and `BOOTSTRAP_ADMIN_PASSWORD` set, `create_app` creates an admin once (event actor `system:bootstrap`). A second `create_app` changes nothing. A user who already exists under that name keeps their role and password.
- [ ] Migration 3 applies cleanly on a fresh database and on top of a v2 database. `schema_version` is 3.
- [ ] `frontend/openapi.json` matches the live spec (`test_dump_openapi`). `npm run check:api-types`, the frontend lint and the vitest suite pass. With Q1: the LoginPage tests cover submitting good credentials (navigates to `next`), bad credentials (error shown), and an unsafe `next` (falls back to `/reports`).
- [ ] Existing tests pass with only their client fixtures changed and the actor assertions in `test_reports_api.py` updated from `None` to the test username. No test assertion is weakened in any other way.
- [ ] Full test suite and validation suite pass.
- [ ] No grounding thresholds loosened. No file under `templates/`, nor `report_builder.py`, `report_render.py`, `report_export.py` or `summary_sheet.py`, is modified.
- [ ] The PR description has `## Screenshots` per CLAUDE.md: login page before and after plus the redirect (Q1), or `No visual changes`.

## Risks
- **Locked out of staging.** If the staging `.env` lacks the bootstrap variables, no user exists and the database resets each deploy, so nobody can sign in. The smoke test hits public `/info`, so CI would still pass. Mitigation: the PR description tells the operator to add `BOOTSTRAP_ADMIN_*` and `FLASK_SECRET_KEY` to `/opt/wildfire-staging/.env` before merging. We would notice when we get a 401 on staging.
- **Forgeable sessions with the default secret (Q2).** We would notice through the startup warning in the container logs.
- **Missed fixture.** A test file builds its own client and now gets 401s. The failures are loud and immediate, and `TESTING` deliberately does not bypass auth.
- **Origin check behind a proxy.** A TLS-terminating proxy that rewrites `Host`, or a deployment that only sends `X-Forwarded-*`, makes the `Origin` look cross-site, so writes get 403 `csrf_failed`. Mitigations are `CSRF_TRUSTED_ORIGINS`, and #21 adding `ProxyFix` if needed. We would notice when writes start returning 403 after deploy.
- **Rule 4 (fail-closed) surprising other branches.** #15 to #19 branches in flight that add routes will get 403 until they add a policy. That is intended; the coverage test failure message names the endpoint.
- **scrypt cost in tests.** The tests use a precomputed hash, and only the real-login tests pay the hashing cost.
- **No login throttling.** Brute force is possible against weak passwords. The 12-character minimum and failure logging are the stopgap; throttling is a follow-up.
