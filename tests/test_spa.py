import pytest

import app as app_module
from auth_support import signed_in_client
import spa

INDEX_HTML = '<!doctype html><div id="root"></div><script src="/assets/index-abc123.js"></script>'


@pytest.fixture
def dist(tmp_path):
    root = tmp_path / "dist"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text(INDEX_HTML)
    (root / "assets" / "index-abc123.js").write_text("console.log('app')")
    (root / "favicon.svg").write_text("<svg/>")
    return root


def _client(tmp_path, dist_dir):
    app = app_module.create_app({
        "DATABASE": str(tmp_path / "spa.db"),
        "STORAGE_DIR": str(tmp_path / "storage"),
        "FRONTEND_DIST": str(dist_dir),
        "TESTING": True,
    })
    return app.test_client()


@pytest.fixture
def client(tmp_path, dist):
    return _client(tmp_path, dist)


@pytest.mark.parametrize("path", [
    "/reports", "/reports/", "/reports/12", "/reports/12/history", "/batches", "/batches/3", "/jobs", "/login",
])
def test_client_routes_serve_index_html(client, path):
    resp = client.get(path)
    assert resp.status_code == 200
    assert resp.mimetype == "text/html"
    assert resp.get_data(as_text=True) == INDEX_HTML
    assert resp.headers["Cache-Control"] == "no-cache"


def test_query_string_is_kept_for_the_client(client):
    resp = client.get("/reports?status=failed&batch=3&q=elm")
    assert resp.status_code == 200
    assert resp.get_data(as_text=True) == INDEX_HTML


def test_hashed_assets_are_served_cacheable(client):
    resp = client.get("/assets/index-abc123.js")
    assert resp.status_code == 200
    assert resp.get_data(as_text=True) == "console.log('app')"
    assert "max-age=31536000" in resp.headers["Cache-Control"]


def test_favicon_is_served(client):
    resp = client.get("/favicon.svg")
    assert resp.status_code == 200
    assert resp.get_data(as_text=True) == "<svg/>"


@pytest.mark.parametrize("path", ["/assets/missing.js", "/assets/../index.html", "/assets/%2e%2e/index.html"])
def test_missing_or_escaping_asset_is_404(client, path):
    assert client.get(path).status_code == 404


def test_api_is_not_shadowed(tmp_path, dist):
    app = app_module.create_app({
        "DATABASE": str(tmp_path / "spa.db"),
        "STORAGE_DIR": str(tmp_path / "storage"),
        "FRONTEND_DIST": str(dist),
        "TESTING": True,
    })
    client = signed_in_client(app, role="viewer")
    resp = client.get("/api/v1/health")
    assert resp.mimetype == "application/json"
    assert resp.get_json()["status"] == "ok"

    resp = client.get("/api/v1/reports/999999")
    assert resp.status_code == 404
    assert resp.get_json()["error"]["code"] == "not_found"


def test_files_route_is_not_shadowed(tmp_path, dist):
    (tmp_path / "storage" / "reports").mkdir(parents=True)
    (tmp_path / "storage" / "reports" / "a.txt").write_text("file")
    app = app_module.create_app({
        "DATABASE": str(tmp_path / "spa.db"),
        "STORAGE_DIR": str(tmp_path / "storage"),
        "FRONTEND_DIST": str(dist),
        "TESTING": True,
    })
    resp = signed_in_client(app, role="viewer").get("/files/reports/a.txt")
    assert resp.status_code == 200
    assert resp.get_data(as_text=True) == "file"


def test_legacy_routes_keep_their_views():
    rules = {rule.rule: rule.endpoint for rule in app_module.app.url_map.iter_rules()}
    assert rules["/"] == "index"
    assert rules["/sync"] == "sync"
    assert rules["/files/<path:path>"] == "files"
    # Every SPA route is under one of its own prefixes.
    spa_rules = [rule for rule, endpoint in rules.items() if endpoint.startswith("spa_")]
    prefixes = tuple(f"/{name}" for name in (*spa.CLIENT_ROUTES, "assets", *spa.ROOT_FILES))
    assert spa_rules and all(rule.startswith(prefixes) for rule in spa_rules)


@pytest.mark.parametrize("path", ["/reports", "/reports/1", "/assets/index-abc123.js", "/favicon.svg"])
def test_without_a_build_spa_routes_are_404(tmp_path, path):
    client = _client(tmp_path, tmp_path / "no-dist")
    resp = client.get(path)
    assert resp.status_code == 404
    assert "npm run build" in resp.get_data(as_text=True)


def test_default_dist_dir_is_the_frontend_build():
    assert app_module.app.config["FRONTEND_DIST"].endswith("frontend/dist")
