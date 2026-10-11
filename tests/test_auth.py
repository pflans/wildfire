"""Smoke tests for sign-in and permissions (#12). The full matrix lives with the test-writer."""
import pytest

import app as app_module
import auth
import db
from auth_support import PASSWORD, make_user, signed_in_client


@pytest.fixture
def app(tmp_path):
    return app_module.create_app({"DATABASE": str(tmp_path / "auth.db"), "TESTING": True})


def test_anonymous_api_request_is_401(app):
    resp = app.test_client().get("/api/v1/reports")
    assert resp.status_code == 401
    assert resp.get_json()["error"]["code"] == "unauthorized"


def test_public_routes_need_no_session(app):
    client = app.test_client()
    assert client.get("/info").status_code == 200
    assert client.get("/api/v1/health").status_code == 200


def test_login_me_logout(app):
    make_user(app, "alice", "editor")
    client = app.test_client()
    resp = client.post("/api/v1/auth/login", json={"username": "ALICE", "password": PASSWORD})
    assert resp.status_code == 200
    assert resp.get_json()["role"] == "editor"
    assert client.get("/api/v1/auth/me").get_json()["username"] == "alice"
    assert client.post("/api/v1/auth/logout").status_code == 204
    assert client.get("/api/v1/auth/me").status_code == 401


def test_bad_password_is_401_invalid_credentials(app):
    make_user(app, "alice", "editor")
    resp = app.test_client().post("/api/v1/auth/login", json={"username": "alice", "password": "nope"})
    assert resp.status_code == 401
    assert resp.get_json()["error"]["code"] == "invalid_credentials"


def test_viewer_cannot_write(app):
    client = signed_in_client(app, role="viewer")
    assert client.get("/api/v1/reports").status_code == 200
    resp = client.post("/api/v1/batches", json={"name": "x"})
    assert resp.status_code == 403
    assert resp.get_json()["error"]["code"] == "forbidden"


def test_legacy_page_redirects_anonymous_to_login(app):
    resp = app.test_client().get("/")
    assert resp.status_code == 302
    assert resp.headers["Location"].startswith("/login?next=")


def test_cross_origin_post_is_rejected(app):
    resp = app.test_client().post(
        "/api/v1/auth/login", json={"username": "a", "password": "b"},
        headers={"Origin": "https://evil.example"})
    assert resp.status_code == 403
    assert resp.get_json()["error"]["code"] == "csrf_failed"


def test_every_route_has_a_policy(app):
    for rule in app.url_map.iter_rules():
        for method in rule.methods - {"OPTIONS", "HEAD"}:
            assert auth.policy_for(rule.endpoint, method) != auth.DENIED, rule.endpoint


def test_password_change_signs_out_existing_sessions(app):
    client = signed_in_client(app, role="editor")
    assert client.get("/api/v1/auth/me").status_code == 200
    db.set_user_password(app.config["DATABASE"], "tester", auth.hash_password("another long password"))
    assert client.get("/api/v1/auth/me").status_code == 401


def test_cli_create_user(app):
    runner = app.test_cli_runner()
    result = runner.invoke(args=["users", "create", "bob", "--role", "viewer", "--password-stdin"],
                           input="a very long password\n")
    assert result.exit_code == 0, result.output
    assert db.get_user_by_username(app.config["DATABASE"], "bob")["role"] == "viewer"
