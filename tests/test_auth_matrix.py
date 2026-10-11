"""Permission matrix for issue #12: every registered route, every role.

The MATRIX below is written from docs/plans/issue-12.md ("Permission matrix"), not derived from
auth.py. `test_matrix_covers_url_map` fails when a route is added without a row here.
"""
import pytest

import app as app_module
import auth
import config
import db
from auth_support import make_user, signed_in_client
from batches_support import (  # noqa: F401  (fixtures)
    api_app, new_ec_batch, path, root, storage_dir,
)
from jobs_support import seed_report, sql

PUBLIC, VIEWER, EDITOR = "public", "viewer", "editor"
API, LEGACY, FILE = "api", "legacy", "file"

# (method, URL template, endpoint, minimum role, kind)
MATRIX = [
    ("GET", "/info", "info", PUBLIC, "plain"),
    ("GET", "/api/v1/health", "health.health", PUBLIC, API),
    ("GET", "/api/v1/openapi.json", "api-docs.openapi_json", PUBLIC, API),
    ("GET", "/api/v1/docs", "api-docs.openapi_swagger_ui", PUBLIC, API),
    ("POST", "/api/v1/auth/login", "auth.login", PUBLIC, API),
    ("POST", "/api/v1/auth/logout", "auth.logout", PUBLIC, API),
    ("GET", "/api/v1/auth/me", "auth.me", VIEWER, API),
    ("GET", "/api/v1/properties", "properties.list_properties", VIEWER, API),
    ("GET", "/api/v1/properties/1", "properties.get_property", VIEWER, API),
    ("GET", "/api/v1/reports", "reports.list_reports", VIEWER, API),
    ("GET", "/api/v1/reports/{rid}", "reports.get_report", VIEWER, API),
    ("GET", "/api/v1/reports/{rid}/versions", "reports.list_report_versions", VIEWER, API),
    ("GET", "/api/v1/reports/{rid}/versions/1", "reports.get_report_version", VIEWER, API),
    ("GET", "/api/v1/reports/{rid}/audit-events", "reports.list_report_audit_events", VIEWER, API),
    ("GET", "/api/v1/reports/{rid}/export", "reports.export_report", VIEWER, API),
    ("GET", "/api/v1/reports/{rid}/versions/1/export", "reports.export_report_version", VIEWER, API),
    ("PATCH", "/api/v1/reports/{rid}", "reports.update_report", EDITOR, API),
    ("DELETE", "/api/v1/reports/{rid}", "reports.archive_report", EDITOR, API),
    ("POST", "/api/v1/reports/{rid}/restore", "reports.restore_report", EDITOR, API),
    ("POST", "/api/v1/reports/regenerate", "reports.regenerate_reports", EDITOR, API),
    ("POST", "/api/v1/reports/{rid}/regenerate", "reports.regenerate_report", EDITOR, API),
    ("GET", "/api/v1/jobs/{jid}", "jobs.get_job", VIEWER, API),
    ("GET", "/api/v1/batches", "batches.list_batches", VIEWER, API),
    ("GET", "/api/v1/batches/{bid}", "batches.get_batch", VIEWER, API),
    ("GET", "/api/v1/batches/{bid}/progress", "batches.get_batch_progress", VIEWER, API),
    ("GET", "/api/v1/batches/{bid}/summary", "batches.download_batch_summary", VIEWER, API),
    ("GET", "/api/v1/batches/{bid}/export", "batches.export_batch", VIEWER, API),
    ("POST", "/api/v1/batches", "batches.create_batch", EDITOR, API),
    ("POST", "/api/v1/batches/{bid}/sync", "batches.sync_batch", EDITOR, API),
    ("POST", "/api/v1/batches/{bid}/regenerate", "batches.regenerate_batch", EDITOR, API),
    ("POST", "/api/v1/batches/{bid}/retry-failed", "batches.retry_failed", EDITOR, API),
    ("POST", "/api/v1/batches/{bid}/summary", "batches.generate_batch_summary", EDITOR, API),
    ("GET", "/files/reports/hello.txt", "files", VIEWER, FILE),
    ("GET", "/static/report_assets/montserrat_OFL.txt", "static", VIEWER, FILE),
    ("GET", "/", "index", VIEWER, LEGACY),
    ("GET", "/report.pdf", "report_pdf", VIEWER, LEGACY),
    ("POST", "/sync", "sync", EDITOR, LEGACY),
    ("POST", "/generate-report", "generate_report", EDITOR, LEGACY),
    ("POST", "/export-report", "export_report", EDITOR, LEGACY),
]

# SPA shell routes (public) are matched by endpoint name, not requested one by one here.
SPA_ENDPOINTS = {
    "spa_asset", "spa_favicon.svg", "spa_login", "spa_login_slash", "spa_login_path",
    "spa_reports", "spa_reports_slash", "spa_reports_path",
    "spa_batches", "spa_batches_slash", "spa_batches_path",
    "spa_jobs", "spa_jobs_slash", "spa_jobs_path",
}

# A viewer's GET that is allowed but is not a 200 with the data this fixture seeds.
VIEWER_GET_STATUS = {
    "report_pdf": 302,  # no legacy report generated: flashes and redirects home
    "batches.download_batch_summary": 404,  # no summary sheet generated in this fixture
}

WRITES = [row for row in MATRIX if row[3] == EDITOR]
PROTECTED = [row for row in MATRIX if row[3] != PUBLIC]
VIEWER_GETS = [row for row in MATRIX if row[3] == VIEWER]
PUBLIC_ROWS = [row for row in MATRIX if row[3] == PUBLIC and row[0] == "GET"]


def row_id(row):
    return f"{row[0]} {row[1]}"


# --- Coverage ----------------------------------------------------------------------------------

def test_matrix_covers_url_map(api_app):
    actual = {(r.endpoint, m) for r in api_app.url_map.iter_rules()
              for m in r.methods - {"OPTIONS", "HEAD"}}
    expected = {(row[2], row[0]) for row in MATRIX} | {(e, "GET") for e in SPA_ENDPOINTS}
    assert actual - expected == set(), "route(s) without a row in the permission matrix"
    assert expected - actual == set(), "matrix row(s) for routes that no longer exist"


def test_policy_for_equals_matrix():
    for method, _url, endpoint, minimum, _kind in MATRIX:
        assert auth.policy_for(endpoint, method) == minimum, (method, endpoint)
    for endpoint in SPA_ENDPOINTS:
        assert auth.policy_for(endpoint, "GET") == PUBLIC, endpoint


def test_policy_for_is_hierarchical_and_safe_methods_are_viewer():
    assert auth.ROLES == ("viewer", "editor", "admin")
    user = lambda role: {"role": role}  # noqa: E731
    assert auth.has_role(user("admin"), "editor") and auth.has_role(user("editor"), "viewer")
    assert not auth.has_role(user("viewer"), "editor") and not auth.has_role(None, "viewer")
    assert auth.policy_for("reports.get_report", "OPTIONS") == VIEWER
    assert auth.policy_for("reports.get_report", "HEAD") == VIEWER
    assert auth.policy_for("files", "POST") == EDITOR
    assert auth.policy_for("static", "DELETE") == EDITOR


def test_unknown_endpoint_is_denied():
    assert auth.policy_for("somewhere.new_thing", "GET") == auth.DENIED
    assert auth.policy_for("new_thing", "POST") == auth.DENIED


def test_route_registered_without_policy_is_403_even_for_admin(api_app):
    api_app.add_url_rule("/unlisted", "unlisted", lambda: "secret", methods=["GET", "POST"])
    admin = signed_in_client(api_app, "admin", "root")
    for method in ("get", "post"):
        resp = getattr(admin, method)("/unlisted")
        assert resp.status_code == 403
        assert b"secret" not in resp.data
    # Anonymous callers do not get a login redirect or a 401 hint that signing in would help.
    assert api_app.test_client().get("/unlisted").status_code == 403


def test_unmatched_paths_still_404_and_405(api_app):
    client = signed_in_client(api_app, "viewer")
    assert client.get("/no/such/path").status_code == 404
    assert api_app.test_client().get("/no/such/path").status_code == 404
    assert client.post("/info").status_code == 405


def test_public_endpoints_constant_is_the_short_allowlist():
    assert auth.PUBLIC_ENDPOINTS == {"info", "health.health", "auth.login", "auth.logout"}


# --- World fixture -----------------------------------------------------------------------------

@pytest.fixture
def world(api_app, path, root, storage_dir, tmp_path, monkeypatch):
    """An app with one report (with a version and files), one batch and one job."""
    monkeypatch.setattr(config, "DATABASE", path)
    monkeypatch.setattr(app_module, "GENERATED_DIR", str(tmp_path / "generated"))
    monkeypatch.setattr(app_module, "EXPORT_DIR", str(tmp_path / "export"))
    (storage_dir / "reports").mkdir(exist_ok=True)
    (storage_dir / "reports" / "hello.txt").write_text("hello")
    rid = seed_report(path, root, objectid=1)
    seeder = signed_in_client(api_app, "admin", "seeder")
    bid = new_ec_batch(seeder, path, oids=(11, 12))
    jid = db.enqueue_regeneration(path, rid)["id"]
    return {"app": api_app, "path": path, "ids": {"rid": rid, "bid": bid, "jid": jid},
            "tmp": tmp_path}


def request(client, world, row):
    method, url = row[0], row[1].format(**world["ids"])
    kwargs = {"json": {}} if method in ("POST", "PATCH") and row[4] == API else {}
    return client.open(url, method=method, **kwargs)


def snapshot(world):
    """Every row of every table plus the storage and output file listings."""
    import os
    conn = db.get_connection(world["path"])
    try:
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        rows = {t: [tuple(r) for r in conn.execute(f"SELECT * FROM {t} ORDER BY 1")]
                for t in tables}
    finally:
        conn.close()
    files = sorted(os.path.join(b, f)
                   for d in (world["app"].config["STORAGE_DIR"], app_module.GENERATED_DIR,
                             app_module.EXPORT_DIR)
                   if os.path.isdir(d) for b, _dirs, fs in os.walk(d) for f in fs)
    return rows, files


def stub_legacy_views(monkeypatch):
    """Replace the legacy view bodies with call recorders, before create_app binds them."""
    calls = []

    def make(name):
        def view():
            calls.append(name)
            return "called"
        view.__name__ = name
        return view

    for name in ("index", "sync", "generate_report", "export_report", "report_pdf"):
        monkeypatch.setattr(app_module, name, make(name))
    return calls


# --- Anonymous ---------------------------------------------------------------------------------

@pytest.mark.parametrize("row", [r for r in PROTECTED if r[4] == API], ids=row_id)
def test_anonymous_api_is_401_unauthorized(world, row):
    before = snapshot(world)
    resp = request(world["app"].test_client(), world, row)
    assert resp.status_code == 401
    assert resp.mimetype == "application/json"
    assert resp.get_json()["error"]["code"] == "unauthorized"
    assert snapshot(world) == before


@pytest.mark.parametrize("row", [r for r in PROTECTED if r[4] == FILE], ids=row_id)
def test_anonymous_files_and_static_are_plain_401(world, row):
    resp = request(world["app"].test_client(), world, row)
    assert resp.status_code == 401
    assert "Location" not in resp.headers
    assert b"hello" not in resp.data


@pytest.mark.parametrize("row, location", [
    (("GET", "/", "index"), "/login?next=%2F"),
    (("GET", "/report.pdf", "report_pdf"), "/login?next=%2Freport.pdf"),
    (("POST", "/sync", "sync"), "/login?next=%2F"),
    (("POST", "/generate-report", "generate_report"), "/login?next=%2F"),
    (("POST", "/export-report", "export_report"), "/login?next=%2F"),
], ids=lambda v: v if isinstance(v, str) else v[1])
def test_anonymous_legacy_redirects_to_login_and_view_not_called(tmp_path, monkeypatch, row,
                                                                  location):
    calls = stub_legacy_views(monkeypatch)
    app = app_module.create_app({"DATABASE": str(tmp_path / "l.db"), "TESTING": True})
    resp = app.test_client().open(row[1], method=row[0])
    assert resp.status_code == 302
    assert resp.headers["Location"] == location
    assert calls == []


def test_anonymous_legacy_get_keeps_query_string_in_next(tmp_path, monkeypatch):
    stub_legacy_views(monkeypatch)
    app = app_module.create_app({"DATABASE": str(tmp_path / "l.db"), "TESTING": True})
    resp = app.test_client().get("/?a=1&b=2")
    assert resp.headers["Location"] == "/login?next=%2F%3Fa%3D1%26b%3D2"


@pytest.mark.parametrize("row", PUBLIC_ROWS, ids=row_id)
def test_public_get_routes_need_no_session(world, row):
    assert request(world["app"].test_client(), world, row).status_code == 200


def test_public_info_and_openapi_content_unchanged(world):
    client = world["app"].test_client()
    assert b"deployed commit:" in client.get("/info").data
    spec = client.get("/api/v1/openapi.json").get_json()
    assert "/api/v1/reports" in spec["paths"]


def test_spa_shell_and_assets_are_public(tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>shell</html>")
    (dist / "assets" / "a.js").write_text("js")
    (dist / "favicon.svg").write_text("<svg/>")
    app = app_module.create_app({"DATABASE": str(tmp_path / "s.db"), "TESTING": True,
                                 "FRONTEND_DIST": str(dist)})
    client = app.test_client()
    for url in ("/reports", "/reports/3", "/batches", "/batches/2", "/jobs", "/jobs/4",
                "/login", "/login?next=%2Freports", "/assets/a.js", "/favicon.svg"):
        assert client.get(url).status_code == 200, url


# --- Viewer ------------------------------------------------------------------------------------

@pytest.mark.parametrize("row", VIEWER_GETS, ids=row_id)
def test_viewer_can_get(world, row):
    client = signed_in_client(world["app"], "viewer", "vera")
    resp = request(client, world, row)
    expected = VIEWER_GET_STATUS.get(row[2], 200)
    assert resp.status_code == expected, resp.get_data(as_text=True)[:300]


@pytest.mark.parametrize("row", WRITES, ids=row_id)
def test_viewer_write_is_403_with_no_side_effects(world, row):
    client = signed_in_client(world["app"], "viewer", "vera")
    before = snapshot(world)
    resp = request(client, world, row)
    assert resp.status_code == 403
    if row[4] == API:
        assert resp.get_json()["error"]["code"] == "forbidden"
    assert snapshot(world) == before


def test_viewer_legacy_write_never_runs_the_view(tmp_path, monkeypatch):
    calls = stub_legacy_views(monkeypatch)
    app = app_module.create_app({"DATABASE": str(tmp_path / "l.db"), "TESTING": True})
    client = signed_in_client(app, "viewer")
    for url in ("/sync", "/generate-report", "/export-report"):
        assert client.post(url).status_code == 403
    assert calls == []
    assert client.get("/").data == b"called"


# --- Editor and admin --------------------------------------------------------------------------

@pytest.fixture
def offline_legacy(monkeypatch):
    """Legacy sync would call ArcGIS; make it fail fast offline (the view flashes the error)."""
    def boom(*a, **k):
        raise RuntimeError("offline in tests")
    monkeypatch.setattr(app_module.arcgis_client, "get_access_token", boom)


@pytest.mark.parametrize("role", ["editor", "admin"])
@pytest.mark.parametrize("row", PROTECTED, ids=row_id)
def test_editor_and_admin_pass_the_policy_everywhere(world, offline_legacy, role, row):
    client = signed_in_client(world["app"], role, f"{role}-user")
    resp = request(client, world, row)
    assert resp.status_code not in (401, 403), (
        f"{role} {row_id(row)} -> {resp.status_code}: {resp.get_data(as_text=True)[:200]}")


@pytest.mark.parametrize("role", ["editor", "admin"])
@pytest.mark.parametrize("row", VIEWER_GETS, ids=row_id)
def test_editor_and_admin_get_what_viewers_get(world, role, row):
    client = signed_in_client(world["app"], role, f"{role}-user")
    assert request(client, world, row).status_code == VIEWER_GET_STATUS.get(row[2], 200)


def test_files_content_is_served_to_viewer(world):
    client = signed_in_client(world["app"], "viewer")
    resp = client.get("/files/reports/hello.txt")
    assert resp.get_data(as_text=True) == "hello"


def test_generated_static_image_needs_login(world):
    import os
    gen_dir = os.path.join(world["app"].static_folder, "generated")
    os.makedirs(gen_dir, exist_ok=True)
    name = "auth-test-map.png"
    full = os.path.join(gen_dir, name)
    with open(full, "wb") as f:
        f.write(b"PNG")
    try:
        assert world["app"].test_client().get(f"/static/generated/{name}").status_code == 401
        viewer = signed_in_client(world["app"], "viewer")
        resp = viewer.get(f"/static/generated/{name}")
        assert resp.status_code == 200 and resp.data == b"PNG"
    finally:
        os.remove(full)


def test_role_change_applies_to_every_write_on_next_request(world):
    client = signed_in_client(world["app"], "editor", "ed")
    rid = world["ids"]["rid"]
    assert client.patch(f"/api/v1/reports/{rid}", json={"overrides": {"notes": "x"}}).status_code == 200
    db.set_user_role(world["path"], "ed", "viewer")
    assert client.patch(f"/api/v1/reports/{rid}", json={"overrides": {"notes": "y"}}).status_code == 403
    db.set_user_role(world["path"], "ed", "admin")
    assert client.patch(f"/api/v1/reports/{rid}", json={"overrides": {"notes": "z"}}).status_code == 200


def test_make_user_helper_is_used(world):
    assert make_user(world["app"], "ed2", "editor")["role"] == "editor"
    assert sql(world["path"], "SELECT COUNT(*) FROM users WHERE username='ed2'")[0][0] == 1
