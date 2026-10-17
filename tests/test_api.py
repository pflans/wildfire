import sqlite3

import pytest

import app as app_module
import db


def _feature(objectid, address, synced_at="2026-10-01T00:00:00+00:00", lat=40.6, lon=-111.5):
    return {"attributes": {"OBJECTID": objectid, "UTAddPtID": address}, "geometry": {"x": lon, "y": lat}}


@pytest.fixture
def api_app(tmp_path):
    return app_module.create_app({"DATABASE": str(tmp_path / "api.db"), "TESTING": True})


@pytest.fixture
def client(api_app):
    return api_app.test_client()


@pytest.fixture
def seeded(api_app):
    """Five properties; addresses sort in a different order than objectids."""
    path = api_app.config["DATABASE"]
    db.upsert_features(path, "OBJECTID", [
        _feature(1, "PARK CITY | 30 PINE DR"),
        _feature(2, "PARK CITY | 10 ASPEN WAY"),
        _feature(3, "HEBER | 50 MAIN ST"),
    ], "2026-10-01T00:00:00+00:00")
    db.upsert_features(path, "OBJECTID", [
        _feature(4, "PARK CITY | 20 EVERGREEN DR"),
        _feature(5, "PARK CITY | 40 LOWER EVERGREEN DR"),
    ], "2026-10-02T00:00:00+00:00")
    return path


def _ids(resp):
    return [item["objectid"] for item in resp.get_json()["data"]]


def _assert_error(resp, status, code):
    assert resp.status_code == status
    assert resp.mimetype == "application/json"
    body = resp.get_json()
    assert set(body) == {"error"}
    assert body["error"]["code"] == code
    assert isinstance(body["error"]["message"], str) and body["error"]["message"]
    return body["error"]


# --- app factory -------------------------------------------------------------

def test_create_app_uses_its_own_database(tmp_path):
    path = str(tmp_path / "factory.db")

    flask_app = app_module.create_app({"DATABASE": path})

    assert flask_app.config["DATABASE"] == path
    assert db.schema_version(path) is not None


def test_legacy_page_routes_are_gone(api_app):
    rules = {rule.rule for rule in api_app.url_map.iter_rules()}
    assert not rules & {"/sync", "/generate-report", "/export-report", "/report.pdf"}


def test_root_redirects_to_the_reports_app(api_app):
    resp = api_app.test_client().get("/")
    assert resp.status_code == 302
    assert resp.headers["Location"] == "/reports"


def test_info_route_reports_commit_and_deploy_time(api_app, monkeypatch):
    monkeypatch.setenv("GIT_SHA", "abc123")
    monkeypatch.setenv("DEPLOY_TIME", "2026-10-10T12:00:00Z")

    resp = api_app.test_client().get("/info")

    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "deployed commit: abc123" in body
    assert "deployed at: 2026-10-10T12:00:00Z" in body


def test_info_route_defaults_to_unknown(api_app, monkeypatch):
    monkeypatch.delenv("GIT_SHA", raising=False)
    monkeypatch.delenv("DEPLOY_TIME", raising=False)

    body = api_app.test_client().get("/info").get_data(as_text=True)

    assert "deployed commit: unknown" in body
    assert "deployed at: unknown" in body


# --- health ------------------------------------------------------------------

def test_health_ok(client):
    resp = client.get("/api/v1/health")

    assert resp.status_code == 200
    assert resp.headers["Cache-Control"] == "no-store"
    body = resp.get_json()
    assert body["status"] == "ok"
    assert body["checks"]["database"]["status"] == "ok"
    assert body["checks"]["database"]["schema_version"] >= 2


def test_health_reports_503_when_database_fails(client, monkeypatch):
    def broken(_path):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(db, "schema_version", broken)

    resp = client.get("/api/v1/health")

    assert resp.status_code == 503
    body = resp.get_json()
    assert body["status"] == "error"
    assert body["checks"]["database"]["status"] == "error"
    assert "disk I/O" not in resp.get_data(as_text=True)


# --- info --------------------------------------------------------------------

def test_info_returns_deployed_commit(client, monkeypatch):
    monkeypatch.setenv("GIT_SHA", "0123456789abcdef")
    monkeypatch.setenv("DEPLOY_TIME", "2026-10-17T00:00:00Z")

    resp = client.get("/api/v1/info")

    assert resp.status_code == 200
    assert resp.get_json() == {"commit": "0123456789abcdef", "deployed_at": "2026-10-17T00:00:00Z"}


def test_info_is_null_when_unset(client, monkeypatch):
    monkeypatch.delenv("GIT_SHA", raising=False)
    monkeypatch.delenv("DEPLOY_TIME", raising=False)

    resp = client.get("/api/v1/info")

    assert resp.get_json() == {"commit": None, "deployed_at": None}


# --- pagination --------------------------------------------------------------

def test_list_defaults(client, seeded):
    resp = client.get("/api/v1/properties")

    assert resp.status_code == 200
    body = resp.get_json()
    assert _ids(resp) == [1, 2, 3, 4, 5]
    assert body["meta"] == {"page": 1, "per_page": 25, "total": 5, "total_pages": 1}
    assert body["data"][0] == {
        "objectid": 1, "address": "PARK CITY | 30 PINE DR", "lat": 40.6, "lon": -111.5,
        "synced_at": "2026-10-01T00:00:00+00:00",
    }


def test_list_paginates(client, seeded):
    first = client.get("/api/v1/properties?per_page=2")
    last = client.get("/api/v1/properties?per_page=2&page=3")

    assert _ids(first) == [1, 2]
    assert first.get_json()["meta"] == {"page": 1, "per_page": 2, "total": 5, "total_pages": 3}
    assert _ids(last) == [5]


def test_page_past_end_is_empty_not_404(client, seeded):
    resp = client.get("/api/v1/properties?per_page=2&page=9")

    assert resp.status_code == 200
    assert resp.get_json() == {"data": [], "meta": {"page": 9, "per_page": 2, "total": 5, "total_pages": 3}}


def test_empty_list(client):
    resp = client.get("/api/v1/properties")

    assert resp.get_json() == {"data": [], "meta": {"page": 1, "per_page": 25, "total": 0, "total_pages": 0}}


@pytest.mark.parametrize("query", ["page=0", "per_page=0", "per_page=101", "page=abc"])
def test_out_of_range_pagination_is_422(client, query):
    error = _assert_error(client.get(f"/api/v1/properties?{query}"), 422, "validation_error")

    field = query.split("=")[0]
    assert field in error["details"]["query"]


# --- sorting -----------------------------------------------------------------

@pytest.mark.parametrize("sort,expected", [
    ("objectid", [1, 2, 3, 4, 5]),
    ("-objectid", [5, 4, 3, 2, 1]),
    ("address", [3, 2, 4, 1, 5]),
    ("-address", [5, 1, 4, 2, 3]),
    # Ties on synced_at fall back to objectid ascending.
    ("synced_at", [1, 2, 3, 4, 5]),
    ("-synced_at", [4, 5, 1, 2, 3]),
    ("-synced_at,-objectid", [5, 4, 3, 2, 1]),
])
def test_sort(client, seeded, sort, expected):
    resp = client.get(f"/api/v1/properties?sort={sort}")

    assert resp.status_code == 200
    assert _ids(resp) == expected


def test_unknown_sort_field_is_422(client):
    error = _assert_error(client.get("/api/v1/properties?sort=address,attributes"), 422, "validation_error")

    assert "attributes" in error["details"]["query"]["sort"][0]


# --- filtering ---------------------------------------------------------------

def test_filter_q_is_case_insensitive_substring(client, seeded):
    resp = client.get("/api/v1/properties?q=evergreen")

    assert _ids(resp) == [4, 5]
    assert resp.get_json()["meta"]["total"] == 2


def test_filter_q_treats_like_wildcards_literally(client, seeded):
    assert _ids(client.get("/api/v1/properties?q=%25")) == []
    assert _ids(client.get("/api/v1/properties?q=_")) == []


def test_filter_combines_with_sort_and_pagination(client, seeded):
    resp = client.get("/api/v1/properties?q=park%20city&sort=-address&per_page=2&page=2")

    assert _ids(resp) == [4, 2]
    assert resp.get_json()["meta"]["total"] == 4


def test_unknown_query_parameter_is_422(client):
    error = _assert_error(client.get("/api/v1/properties?sort_by=address"), 422, "validation_error")

    assert error["details"] == {"query": {"sort_by": ["Unknown field."]}}


# --- single item and errors --------------------------------------------------

def test_get_property(client, seeded):
    resp = client.get("/api/v1/properties/4")

    assert resp.status_code == 200
    assert resp.get_json()["address"] == "PARK CITY | 20 EVERGREEN DR"


def test_get_missing_property_is_404(client):
    error = _assert_error(client.get("/api/v1/properties/999"), 404, "not_found")

    assert error["message"] == "Property 999 not found."
    assert "details" not in error


def test_unknown_api_route_is_json_404(client):
    _assert_error(client.get("/api/v1/does-not-exist"), 404, "not_found")


def test_wrong_method_is_json_405(client):
    resp = client.post("/api/v1/health")

    _assert_error(resp, 405, "method_not_allowed")
    assert "GET" in resp.headers["Allow"]


def test_unhandled_exception_is_json_500_without_internals(tmp_path, monkeypatch):
    flask_app = app_module.create_app({"DATABASE": str(tmp_path / "api.db"), "PROPAGATE_EXCEPTIONS": False})

    def boom(*args, **kwargs):
        raise RuntimeError("secret internal detail")

    monkeypatch.setattr(db, "get_feature_summary", boom)

    resp = flask_app.test_client().get("/api/v1/properties/1")

    error = _assert_error(resp, 500, "internal_error")
    assert "secret" not in resp.get_data(as_text=True)
    assert "details" not in error


def test_non_api_errors_stay_html(client):
    resp = client.get("/does-not-exist")

    assert resp.status_code == 404
    assert resp.mimetype == "text/html"


# --- OpenAPI -----------------------------------------------------------------

def test_openapi_spec_documents_conventions(client):
    resp = client.get("/api/v1/openapi.json")

    assert resp.status_code == 200
    spec = resp.get_json()
    assert spec["openapi"].startswith("3.")
    assert spec["info"]["version"] == "v1"
    assert {"/api/v1/health", "/api/v1/properties", "/api/v1/properties/{objectid}"} <= set(spec["paths"])

    list_op = spec["paths"]["/api/v1/properties"]["get"]
    assert list_op["operationId"] == "listProperties"
    params = {p["name"] for p in list_op["parameters"]}
    assert {"page", "per_page", "sort", "q"} <= params
    assert "422" in list_op["responses"]
    assert "404" in spec["paths"]["/api/v1/properties/{objectid}"]["get"]["responses"]

    schemas = spec["components"]["schemas"]
    assert schemas["Error"]["properties"]["error"]["$ref"].endswith("/ErrorBody")
    assert set(schemas["ErrorBody"]["properties"]) == {"code", "message", "details"}
    assert set(schemas["PropertyPage"]["properties"]) == {"data", "meta"}
    assert "PaginationMetadata" not in schemas


def test_swagger_ui_is_served(client):
    resp = client.get("/api/v1/docs")

    assert resp.status_code == 200
    assert b"swagger-ui" in resp.data
