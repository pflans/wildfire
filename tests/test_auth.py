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


# =================================================================================================
# Full coverage of the issue #12 done criteria (the matrix is in test_auth_matrix.py).
# =================================================================================================
import json
import logging
from unittest.mock import patch

import config
from batches_support import (  # noqa: F401  (fixtures)
    api_app, fakes, new_ec_batch, root, run_until_idle, seed_default_feature, storage_dir, wildwood,
)
from jobs_support import fake_services, run, seed_report, sql
import worker
from generation import GenerationError

LOGIN = "/api/v1/auth/login"
ME = "/api/v1/auth/me"
LOGOUT = "/api/v1/auth/logout"


def login(client, username="alice", password=PASSWORD, **headers):
    return client.post(LOGIN, json={"username": username, "password": password}, headers=headers)


def user_events(path):
    return sql(path, "SELECT * FROM audit_events WHERE entity_type='user' ORDER BY id")


def max_event_id(path):
    return sql(path, "SELECT COALESCE(MAX(id), 0) FROM audit_events")[0][0]


def events_since(path, mark):
    return sql(path, "SELECT * FROM audit_events WHERE id > ? ORDER BY id", (mark,))


# --- login, logout, me -------------------------------------------------------------------------

def test_login_success_body_and_cookie_flags(app):
    make_user(app, "alice", "admin")
    resp = login(app.test_client())
    assert resp.status_code == 200
    user = db.get_user_by_username(app.config["DATABASE"], "alice")
    assert resp.get_json() == {"id": user["id"], "username": "alice", "role": "admin"}
    cookie = resp.headers["Set-Cookie"]
    assert cookie.startswith("session=")
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie
    assert "Secure" not in cookie
    assert "Expires=" in cookie or "Max-Age" in cookie  # permanent session


def test_login_cookie_is_secure_when_configured(tmp_path, monkeypatch):
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "true")
    app = app_module.create_app({"DATABASE": str(tmp_path / "s.db"), "TESTING": True})
    make_user(app, "alice")
    resp = app.test_client().post(
        LOGIN, json={"username": "alice", "password": PASSWORD}, base_url="https://localhost")
    assert resp.status_code == 200
    assert "Secure" in resp.headers["Set-Cookie"]


def test_session_lifetime_comes_from_env(tmp_path, monkeypatch):
    monkeypatch.setenv("SESSION_LIFETIME_HOURS", "2")
    app = app_module.create_app({"DATABASE": str(tmp_path / "s.db"), "TESTING": True})
    assert app.config["PERMANENT_SESSION_LIFETIME"].total_seconds() == 7200


def test_session_lifetime_defaults_to_12_hours(app):
    assert app.config["PERMANENT_SESSION_LIFETIME"].total_seconds() == 12 * 3600


def test_login_failures_are_indistinguishable(app):
    make_user(app, "alice", "editor")
    make_user(app, "dave", "editor")
    db.set_user_disabled(app.config["DATABASE"], "dave", True)
    cases = [
        ("alice", "wrong password"),          # wrong password
        ("nobody", PASSWORD),                 # unknown user
        ("dave", PASSWORD),                   # disabled, correct password
        ("alice", PASSWORD.upper()),          # passwords are case-sensitive
        ("alice", ""),                        # empty password
    ]
    bodies = []
    for username, password in cases:
        client = app.test_client()
        resp = login(client, username, password)
        assert resp.status_code == 401, (username, password)
        assert "Set-Cookie" not in resp.headers
        assert client.get(ME).status_code == 401
        body = resp.get_json()
        assert body["error"]["code"] == "invalid_credentials"
        bodies.append(body)
    assert all(b == bodies[0] for b in bodies)


def test_username_match_is_case_insensitive_and_trimmed(app):
    make_user(app, "alice")
    for spelling in ("ALICE", "Alice", " alice "):
        client = app.test_client()
        resp = login(client, spelling)
        assert resp.status_code == 200, spelling
        assert resp.get_json()["username"] == "alice"


@pytest.mark.parametrize("body", [{}, {"username": "alice"}, {"password": PASSWORD},
                                  {"username": 1, "password": 2}])
def test_login_with_malformed_body_is_rejected_not_500(app, body):
    make_user(app, "alice")
    resp = app.test_client().post(LOGIN, json=body)
    assert resp.status_code in (400, 401, 422)
    assert resp.get_json()["error"]["code"] != "internal"


def test_login_records_last_login_only_on_success(app):
    make_user(app, "alice")
    path = app.config["DATABASE"]
    assert db.get_user_by_username(path, "alice")["last_login_at"] is None
    login(app.test_client(), "alice", "wrong")
    assert db.get_user_by_username(path, "alice")["last_login_at"] is None
    login(app.test_client())
    assert db.get_user_by_username(path, "alice")["last_login_at"] is not None


def test_login_replaces_an_existing_session(app):
    make_user(app, "alice", "viewer")
    make_user(app, "bob", "admin")
    client = app.test_client()
    with client.session_transaction() as s:
        s["planted"] = "fixation"
    login(client, "alice")
    with client.session_transaction() as s:
        assert "planted" not in s
    login(client, "bob")
    assert client.get(ME).get_json()["username"] == "bob"


def test_login_failure_is_logged_with_username_but_never_the_password(app, caplog):
    make_user(app, "alice")
    with caplog.at_level(logging.WARNING):
        login(app.test_client(), "alice", "hunter2-secret-guess")
    text = caplog.text
    assert "alice" in text
    assert "hunter2-secret-guess" not in text


def test_me_requires_login_and_returns_exactly_the_user(app):
    make_user(app, "alice", "viewer")
    client = app.test_client()
    resp = client.get(ME)
    assert resp.status_code == 401 and resp.get_json()["error"]["code"] == "unauthorized"
    login(client)
    body = client.get(ME).get_json()
    assert set(body) == {"id", "username", "role"} and body["role"] == "viewer"


def test_logout_is_204_even_when_nobody_is_signed_in(app):
    assert app.test_client().post(LOGOUT).status_code == 204


def test_logout_ends_the_session_for_every_route(app):
    make_user(app, "alice")
    client = app.test_client()
    login(client)
    assert client.get("/api/v1/reports").status_code == 200
    assert client.post(LOGOUT).status_code == 204
    assert client.get("/api/v1/reports").status_code == 401
    assert client.get("/").status_code == 302


def test_password_hash_is_never_exposed(app):
    make_user(app, "alice", "admin")
    client = app.test_client()
    resp = login(client)
    assert b"scrypt" not in resp.data and b"password" not in resp.data
    assert b"scrypt" not in client.get(ME).data
    assert db.get_user_by_username(app.config["DATABASE"], "alice")["password_hash"] != PASSWORD


def test_stored_password_is_hashed_and_verifies():
    hashed = auth.hash_password("a long enough password")
    assert hashed != "a long enough password"
    assert auth.verify_password(hashed, "a long enough password")
    assert not auth.verify_password(hashed, "a long enough passwore")


# --- session epoch and role changes ------------------------------------------------------------

def test_every_session_of_the_user_dies_on_password_change(app):
    make_user(app, "alice")
    first, second = app.test_client(), app.test_client()
    login(first), login(second)
    runner = app.test_cli_runner()
    result = runner.invoke(args=["users", "set-password", "alice", "--password-stdin"],
                           input="brand new long password\n")
    assert result.exit_code == 0, result.output
    assert first.get(ME).status_code == 401
    assert second.get(ME).status_code == 401
    assert login(app.test_client(), password=PASSWORD).status_code == 401
    assert login(app.test_client(), password="brand new long password").status_code == 200


def test_disable_signs_out_and_enable_does_not_revive_old_sessions(app):
    make_user(app, "alice")
    client = app.test_client()
    login(client)
    runner = app.test_cli_runner()
    assert runner.invoke(args=["users", "disable", "alice"]).exit_code == 0
    assert client.get(ME).status_code == 401
    assert login(app.test_client()).status_code == 401
    assert runner.invoke(args=["users", "enable", "alice"]).exit_code == 0
    assert client.get(ME).status_code == 401  # the old cookie stays dead
    assert login(app.test_client()).status_code == 200


def test_direct_epoch_bump_signs_out(app):
    client = signed_in_client(app, "editor")
    assert client.get(ME).status_code == 200
    sql(app.config["DATABASE"], "UPDATE users SET session_epoch = session_epoch + 1")
    assert client.get(ME).status_code == 401
    assert client.get("/api/v1/reports").status_code == 401


def test_deleted_user_session_is_anonymous(app):
    client = signed_in_client(app, "editor")
    sql(app.config["DATABASE"], "DELETE FROM users")
    assert client.get(ME).status_code == 401


def test_session_with_garbage_uid_is_anonymous_not_500(app):
    client = app.test_client()
    with client.session_transaction() as s:
        s["uid"], s["epoch"] = 99999, 0
    assert client.get(ME).status_code == 401


def test_tampered_cookie_is_anonymous(app):
    client = signed_in_client(app, "admin")
    cookie = client.get_cookie("session")
    client.set_cookie("session", cookie.value[:-3] + ("abc" if not cookie.value.endswith("abc") else "xyz"))
    assert client.get(ME).status_code == 401


def test_cookie_signed_with_another_secret_is_anonymous(tmp_path):
    a = app_module.create_app({"DATABASE": str(tmp_path / "a.db"), "TESTING": True, "SECRET_KEY": "one"})
    b = app_module.create_app({"DATABASE": str(tmp_path / "b.db"), "TESTING": True, "SECRET_KEY": "two"})
    make_user(b, "tester", "admin")
    ca = signed_in_client(a, "admin")
    cookie = ca.get_cookie("session")
    cb = b.test_client()
    cb.set_cookie("session", cookie.value)
    assert cb.get(ME).status_code == 401


def test_role_change_is_effective_on_next_request_without_signing_in_again(app):
    client = signed_in_client(app, "editor")
    path = app.config["DATABASE"]
    db.upsert_features(path, "OBJECTID", [{"attributes": {"OBJECTID": 1, "UTAddPtID": "A"},
                                           "geometry": {"x": 0, "y": 0}}], "2026-10-01T00:00:00+00:00")
    rid = db.create_report(path, 1)
    assert client.patch(f"/api/v1/reports/{rid}", json={"overrides": {"notes": "a"}}).status_code == 200
    result = app.test_cli_runner().invoke(args=["users", "set-role", "tester", "viewer"])
    assert result.exit_code == 0, result.output
    resp = client.patch(f"/api/v1/reports/{rid}", json={"overrides": {"notes": "b"}})
    assert resp.status_code == 403 and resp.get_json()["error"]["code"] == "forbidden"
    assert client.get(ME).get_json()["role"] == "viewer"


# --- CSRF --------------------------------------------------------------------------------------

@pytest.fixture
def csrf_world(tmp_path, monkeypatch):
    monkeypatch.setenv("CSRF_TRUSTED_ORIGINS", "https://app.example, https://other.example:8443/")
    app = app_module.create_app({"DATABASE": str(tmp_path / "c.db"),
                                 "STORAGE_DIR": str(tmp_path / "st"), "TESTING": True})
    path = app.config["DATABASE"]
    db.upsert_features(path, "OBJECTID", [{"attributes": {"OBJECTID": 1, "UTAddPtID": "A"},
                                           "geometry": {"x": 0, "y": 0}}], "2026-10-01T00:00:00+00:00")
    rid = db.create_report(path, 1)
    return app, rid


def unsafe_requests(rid):
    """(label, method, url, kwargs) for each kind of unsafe request."""
    return [
        ("patch", "PATCH", f"/api/v1/reports/{rid}", {"json": {"overrides": {"notes": "x"}}}),
        ("delete", "DELETE", f"/api/v1/reports/{rid}", {}),
        ("post", "POST", f"/api/v1/reports/{rid}/restore", {}),
        ("login", "POST", LOGIN, {"json": {"username": "tester", "password": PASSWORD}}),
        ("logout", "POST", LOGOUT, {}),
        ("legacy", "POST", "/sync", {}),
    ]


@pytest.mark.parametrize("headers", [
    {"Origin": "https://evil.example"},
    {"Origin": "null"},
    {"Origin": "http://localhost:8080"},      # different port
    {"Origin": "https://localhost"},          # different scheme
    {"Origin": "http://localhost.evil.example"},
    {"Referer": "https://evil.example/x"},
    {"Referer": "http://localhost.evil.example/reports"},
    {"Referer": "not a url"},
    {"Origin": "https://evil.example", "Referer": "http://localhost/reports"},  # Origin wins
])
def test_cross_origin_unsafe_requests_are_403_csrf_failed(csrf_world, headers):
    app, rid = csrf_world
    path = app.config["DATABASE"]
    for label, method, url, kwargs in unsafe_requests(rid):
        client = signed_in_client(app, "editor")
        before = sql(path, "SELECT COUNT(*) FROM audit_events")[0][0]
        resp = client.open(url, method=method, headers=headers, **kwargs)
        assert resp.status_code == 403, (label, headers)
        if url.startswith("/api/"):
            assert resp.get_json()["error"]["code"] == "csrf_failed", label
        else:
            assert resp.mimetype != "application/json" and b"Cross-site" in resp.data
        assert sql(path, "SELECT COUNT(*) FROM audit_events")[0][0] == before, label


def test_cross_origin_login_does_not_sign_in(csrf_world):
    app, _ = csrf_world
    client = app.test_client()
    resp = login(client, "tester", PASSWORD, Origin="https://evil.example")
    assert resp.status_code == 403
    assert "Set-Cookie" not in resp.headers


def test_cross_origin_is_rejected_before_the_login_check(csrf_world):
    app, rid = csrf_world
    resp = app.test_client().patch(f"/api/v1/reports/{rid}", json={"overrides": {}},
                                   headers={"Origin": "https://evil.example"})
    assert resp.status_code == 403
    assert resp.get_json()["error"]["code"] == "csrf_failed"


@pytest.mark.parametrize("headers", [
    {},                                                   # curl / test client
    {"Origin": "http://localhost"},                        # same origin
    {"Origin": "HTTP://LOCALHOST"},                        # case-insensitive
    {"Origin": "http://localhost/"},
    {"Referer": "http://localhost/reports/1"},             # no Origin, same-origin Referer
    {"Origin": "https://app.example"},                     # CSRF_TRUSTED_ORIGINS
    {"Origin": "https://other.example:8443"},              # trusted, with port and trailing slash
    {"Referer": "https://app.example/reports"},            # trusted via Referer
    {"Origin": "http://localhost", "Referer": "https://evil.example/x"},  # Origin wins
])
def test_same_origin_trusted_and_headerless_unsafe_requests_pass(csrf_world, headers):
    app, rid = csrf_world
    for label, method, url, kwargs in unsafe_requests(rid):
        if label == "legacy":
            continue  # would call ArcGIS; covered by the matrix with the network stubbed
        client = signed_in_client(app, "editor")
        resp = client.open(url, method=method, headers=headers, **kwargs)
        assert resp.status_code != 403, (label, headers, resp.get_data(as_text=True))
    resp = login(app.test_client(), "tester", PASSWORD, **headers)
    assert resp.status_code == 200


def test_untrusted_origin_not_listed_stays_blocked(csrf_world):
    app, rid = csrf_world
    resp = signed_in_client(app, "editor").delete(
        f"/api/v1/reports/{rid}", headers={"Origin": "https://app.example:9999"})
    assert resp.status_code == 403


def test_get_requests_are_never_origin_checked(csrf_world):
    app, rid = csrf_world
    client = signed_in_client(app, "viewer")
    evil = {"Origin": "https://evil.example", "Referer": "https://evil.example/x"}
    for url in (ME, "/api/v1/reports", f"/api/v1/reports/{rid}", "/info", "/api/v1/health"):
        assert client.get(url, headers=evil).status_code == 200, url


def test_options_is_a_safe_method(csrf_world):
    app, _ = csrf_world
    resp = app.test_client().options("/api/v1/reports", headers={"Origin": "https://evil.example"})
    assert resp.status_code != 403 or resp.get_json()["error"]["code"] != "csrf_failed"


def test_csrf_trusted_origins_default_is_empty(app):
    assert app.config["CSRF_TRUSTED_ORIGINS"] == ()


# --- `next` redirect handling (backend half) ---------------------------------------------------

@pytest.mark.parametrize("url, expected", [
    ("/", "/login?next=%2F"),
    ("/report.pdf", "/login?next=%2Freport.pdf"),
    ("/?q=a b&x=//evil.example", "/login?next=%2F%3Fq%3Da%2520b%26x%3D%2F%2Fevil.example"),
])
def test_login_redirect_percent_encodes_next(app, url, expected):
    resp = app.test_client().get(url)
    assert resp.status_code == 302
    location = resp.headers["Location"]
    assert location.startswith("/login?next=%2F")      # relative: never an absolute URL
    assert "://" not in location.split("?", 1)[0]
    assert "next=//" not in location and "next=/" not in location  # always encoded
    if "evil" not in url:
        assert location == expected


def test_login_redirect_target_is_the_spa_login_page_and_is_public(app):
    resp = app.test_client().get("/login?next=%2Freports")
    assert resp.status_code in (200, 404)  # 404 only when the frontend is not built
    assert resp.status_code != 401 and resp.status_code != 302


def test_legacy_post_redirect_next_is_root_not_the_post_path(app):
    for url in ("/sync", "/generate-report", "/export-report"):
        assert app.test_client().post(url).headers["Location"] == "/login?next=%2F"


# --- users CLI ---------------------------------------------------------------------------------

def invoke(app, *args, input=None):
    return app.test_cli_runner().invoke(args=["users", *args], input=input)


def test_cli_create_writes_user_and_event_without_hash(app):
    path = app.config["DATABASE"]
    result = invoke(app, "create", "bob", "--role", "viewer", "--password-stdin",
                    input="a very long password\n")
    assert result.exit_code == 0, result.output
    user = db.get_user_by_username(path, "bob")
    assert user["role"] == "viewer" and user["disabled"] == 0
    assert auth.verify_password(user["password_hash"], "a very long password")
    (event,) = [e for e in user_events(path) if e["action"] == "user.created"]
    assert event["actor"] == "system:cli"
    assert event["entity_id"] == user["id"] and event["report_id"] is None and event["batch_id"] is None
    assert user["password_hash"] not in event["details_json"]
    assert "a very long password" not in event["details_json"]
    assert "scrypt" not in event["details_json"]
    assert "a very long password" not in result.output


def test_cli_create_defaults_to_viewer_and_accepts_every_role(app):
    assert invoke(app, "create", "v1", "--password-stdin", input="a very long password\n").exit_code == 0
    assert db.get_user_by_username(app.config["DATABASE"], "v1")["role"] == "viewer"
    for role in ("viewer", "editor", "admin"):
        r = invoke(app, "create", f"u-{role}", "--role", role, "--password-stdin",
                   input="a very long password\n")
        assert r.exit_code == 0, r.output
        assert db.get_user_by_username(app.config["DATABASE"], f"u-{role}")["role"] == role


def test_cli_create_with_hidden_prompt_and_confirmation(app):
    r = invoke(app, "create", "carol", "--role", "editor", input="a very long password\na very long password\n")
    assert r.exit_code == 0, r.output
    assert db.get_user_by_username(app.config["DATABASE"], "carol") is not None
    r = invoke(app, "create", "dan", input="a very long password\nsomething else entirely\n")
    assert r.exit_code != 0
    assert db.get_user_by_username(app.config["DATABASE"], "dan") is None


@pytest.mark.parametrize("password", ["", "short", "elevenchars"])
def test_cli_create_rejects_short_password(app, password):
    assert len(password) < 12
    r = invoke(app, "create", "bob", "--password-stdin", input=password + "\n")
    assert r.exit_code != 0
    assert db.get_user_by_username(app.config["DATABASE"], "bob") is None
    assert user_events(app.config["DATABASE"]) == []


def test_cli_create_accepts_exactly_12_characters(app):
    assert invoke(app, "create", "bob", "--password-stdin", input="x" * 12 + "\n").exit_code == 0


def test_cli_create_rejects_duplicate_username(app):
    assert invoke(app, "create", "bob", "--password-stdin", input="a very long password\n").exit_code == 0
    r = invoke(app, "create", "bob", "--role", "admin", "--password-stdin", input="another long password\n")
    assert r.exit_code != 0
    user = db.get_user_by_username(app.config["DATABASE"], "bob")
    assert user["role"] == "viewer"
    assert auth.verify_password(user["password_hash"], "a very long password")


@pytest.mark.parametrize("name", ["a:b", "system:cli", "Bob", "BOB", "bo b", "", "x" * 65, "bob/../x"])
def test_cli_create_rejects_invalid_usernames(app, name):
    r = invoke(app, "create", name, "--password-stdin", input="a very long password\n")
    assert r.exit_code != 0
    assert sql(app.config["DATABASE"], "SELECT COUNT(*) FROM users")[0][0] == 0


def test_cli_create_rejects_unknown_role(app):
    r = invoke(app, "create", "bob", "--role", "superuser", "--password-stdin", input="a very long password\n")
    assert r.exit_code != 0
    assert db.get_user_by_username(app.config["DATABASE"], "bob") is None


def test_cli_list_shows_usernames_and_roles_but_never_hashes(app):
    make_user(app, "alice", "admin")
    make_user(app, "bob", "viewer")
    db.set_user_disabled(app.config["DATABASE"], "bob", True)
    r = invoke(app, "list")
    assert r.exit_code == 0
    lines = {line.split("\t")[0]: line for line in r.output.strip().splitlines()}
    assert "admin" in lines["alice"] and "viewer" in lines["bob"] and "disabled" in lines["bob"]
    for row in sql(app.config["DATABASE"], "SELECT password_hash FROM users"):
        assert row[0] not in r.output
    assert "scrypt" not in r.output and "pbkdf2" not in r.output


def test_cli_management_commands_record_system_cli_actor(app):
    path = app.config["DATABASE"]
    make_user(app, "alice", "editor")
    mark = max_event_id(path)
    assert invoke(app, "set-role", "alice", "admin").exit_code == 0
    assert invoke(app, "set-password", "alice", "--password-stdin", input="yet another long one\n").exit_code == 0
    assert invoke(app, "disable", "alice").exit_code == 0
    assert invoke(app, "enable", "alice").exit_code == 0
    new = events_since(path, mark)
    assert [e["action"] for e in new] == [
        "user.role_changed", "user.password_changed", "user.disabled", "user.enabled"]
    assert {e["actor"] for e in new} == {"system:cli"}
    stored_hash = db.get_user_by_username(path, "alice")["password_hash"]
    for e in new:
        assert stored_hash not in (e["details_json"] or "")
        assert "yet another long one" not in (e["details_json"] or "")


@pytest.mark.parametrize("args", [
    ("set-role", "ghost", "admin"), ("disable", "ghost"), ("enable", "ghost"),
])
def test_cli_unknown_user_exits_nonzero(app, args):
    assert invoke(app, *args).exit_code != 0


def test_cli_set_password_unknown_user_and_short_password(app):
    assert invoke(app, "set-password", "ghost", "--password-stdin", input="a very long password\n").exit_code != 0
    make_user(app, "alice")
    r = invoke(app, "set-password", "alice", "--password-stdin", input="short\n")
    assert r.exit_code != 0
    assert auth.verify_password(db.get_user_by_username(app.config["DATABASE"], "alice")["password_hash"], PASSWORD)


def test_cli_set_role_rejects_unknown_role(app):
    make_user(app, "alice", "editor")
    assert invoke(app, "set-role", "alice", "root").exit_code != 0
    assert db.get_user_by_username(app.config["DATABASE"], "alice")["role"] == "editor"


def test_cli_created_user_can_sign_in(app):
    invoke(app, "create", "bob", "--role", "editor", "--password-stdin", input="a very long password\n")
    resp = login(app.test_client(), "BOB", "a very long password")
    assert resp.status_code == 200 and resp.get_json()["role"] == "editor"


# --- bootstrap admin ---------------------------------------------------------------------------

def bootstrap_app(tmp_path, monkeypatch, username="Boss", password="bootstrap long password",
                  db_name="b.db"):
    if username is None:
        monkeypatch.delenv("BOOTSTRAP_ADMIN_USERNAME", raising=False)
    else:
        monkeypatch.setenv("BOOTSTRAP_ADMIN_USERNAME", username)
    if password is None:
        monkeypatch.delenv("BOOTSTRAP_ADMIN_PASSWORD", raising=False)
    else:
        monkeypatch.setenv("BOOTSTRAP_ADMIN_PASSWORD", password)
    return app_module.create_app({"DATABASE": str(tmp_path / db_name), "TESTING": True})


def test_bootstrap_creates_an_admin_once(tmp_path, monkeypatch):
    app = bootstrap_app(tmp_path, monkeypatch)
    path = app.config["DATABASE"]
    user = db.get_user_by_username(path, "boss")
    assert user["role"] == "admin" and user["disabled"] == 0
    (event,) = user_events(path)
    assert event["action"] == "user.created" and event["actor"] == "system:bootstrap"
    assert user["password_hash"] not in event["details_json"]
    assert "bootstrap long password" not in event["details_json"]
    assert login(app.test_client(), "boss", "bootstrap long password").status_code == 200

    again = bootstrap_app(tmp_path, monkeypatch)
    assert sql(path, "SELECT COUNT(*) FROM users")[0][0] == 1
    assert len(user_events(path)) == 1
    assert db.get_user_by_username(path, "boss")["password_hash"] == user["password_hash"]
    assert again.config["DATABASE"] == path


def test_bootstrap_never_overwrites_an_existing_user(tmp_path, monkeypatch):
    path = str(tmp_path / "b.db")
    first = app_module.create_app({"DATABASE": path, "TESTING": True})
    make_user(first, "boss", "viewer")
    before = db.get_user_by_username(path, "boss")
    bootstrap_app(tmp_path, monkeypatch, username="boss", password="a totally different password")
    after = db.get_user_by_username(path, "boss")
    assert after["role"] == "viewer"
    assert after["password_hash"] == before["password_hash"]
    assert after["session_epoch"] == before["session_epoch"]
    assert login(first.test_client(), "boss", PASSWORD).status_code == 200
    assert login(first.test_client(), "boss", "a totally different password").status_code == 401
    assert [e["actor"] for e in user_events(path)] == [None]  # only the fixture's own create


def test_bootstrap_does_not_resurrect_a_disabled_admin(tmp_path, monkeypatch):
    app = bootstrap_app(tmp_path, monkeypatch)
    db.set_user_disabled(app.config["DATABASE"], "boss", True)
    bootstrap_app(tmp_path, monkeypatch)
    assert db.get_user_by_username(app.config["DATABASE"], "boss")["disabled"] == 1


@pytest.mark.parametrize("username, password", [
    (None, "bootstrap long password"), ("boss", None), (None, None), ("", "bootstrap long password"),
    ("boss", ""),
])
def test_bootstrap_needs_both_variables(tmp_path, monkeypatch, username, password):
    app = bootstrap_app(tmp_path, monkeypatch, username=username, password=password)
    assert sql(app.config["DATABASE"], "SELECT COUNT(*) FROM users")[0][0] == 0


def test_bootstrap_with_invalid_username_creates_nothing(tmp_path, monkeypatch):
    app = bootstrap_app(tmp_path, monkeypatch, username="bad:name")
    assert sql(app.config["DATABASE"], "SELECT COUNT(*) FROM users")[0][0] == 0


def test_bootstrap_with_short_password_only_warns(tmp_path, monkeypatch, caplog):
    with caplog.at_level(logging.WARNING):
        app = bootstrap_app(tmp_path, monkeypatch, password="short")
    assert db.get_user_by_username(app.config["DATABASE"], "boss")["role"] == "admin"
    assert "BOOTSTRAP_ADMIN_PASSWORD" in caplog.text
    assert "short" not in caplog.text.replace("shorter", "")


# --- default secret key warning ----------------------------------------------------------------

def test_default_secret_key_logs_a_warning_and_does_not_fail(tmp_path, caplog):
    with caplog.at_level(logging.WARNING):
        app = app_module.create_app({"DATABASE": str(tmp_path / "k.db"), "TESTING": True,
                                     "SECRET_KEY": config.DEFAULT_SECRET_KEY})
    assert "FLASK_SECRET_KEY" in caplog.text
    assert app.test_client().get("/info").status_code == 200


def test_custom_secret_key_logs_no_warning(tmp_path, caplog):
    with caplog.at_level(logging.WARNING):
        app_module.create_app({"DATABASE": str(tmp_path / "k.db"), "TESTING": True,
                               "SECRET_KEY": "a-real-random-secret"})
    assert "FLASK_SECRET_KEY" not in caplog.text


def test_default_secret_key_constant_matches_config_fallback():
    assert config.DEFAULT_SECRET_KEY == "dev-secret-change-me"


# --- audit-log actor: web ----------------------------------------------------------------------

def test_testing_flag_does_not_bypass_auth(app):
    assert app.config["TESTING"] is True
    assert app.test_client().get("/api/v1/reports").status_code == 401


def test_every_web_write_records_the_username_as_actor(api_app, root):
    path = api_app.config["DATABASE"]
    client = signed_in_client(api_app, "editor", "alice")
    seed_default_feature(path, 3)
    rid1 = seed_report(path, root, objectid=1)
    rid2 = seed_report(path, root, objectid=2)

    def check(label, fn, expect=(200, 201, 202)):
        mark = max_event_id(path)
        resp = fn()
        assert resp.status_code in expect, (label, resp.status_code, resp.get_data(as_text=True))
        new = events_since(path, mark)
        assert new, f"{label} wrote no audit event"
        assert {e["actor"] for e in new} == {"alice"}, (label, [(e["action"], e["actor"]) for e in new])

    check("patch", lambda: client.patch(
        f"/api/v1/reports/{rid1}", json={"overrides": {"notes": "n"}},
        headers={"X-Actor": "mallory"}))
    resp = client.patch(f"/api/v1/reports/{rid1}",
                        json={"overrides": {"notes": "m"}, "actor": "mallory"})
    assert resp.status_code in (200, 400, 422)  # unknown field rejected or ignored, never obeyed
    check("archive", lambda: client.delete(f"/api/v1/reports/{rid1}"))
    check("restore", lambda: client.post(f"/api/v1/reports/{rid1}/restore"))
    check("regenerate", lambda: client.post(f"/api/v1/reports/{rid1}/regenerate"))
    check("regenerate many", lambda: client.post("/api/v1/reports/regenerate", json={"report_ids": [rid2]}))
    check("batch create", lambda: client.post("/api/v1/batches", json={"name": "B", "objectids": [3]}))
    for label, suffix, oids in (("sync", "sync", (21, 22)), ("summary", "summary", (41, 42))):
        ec_batch = new_ec_batch(client, path, oids=oids, name=f"EC-{suffix}")
        check(label, lambda s=suffix, b=ec_batch: client.post(f"/api/v1/batches/{b}/{s}"))
    other = new_ec_batch(client, path, oids=(31, 32), name="EC2")
    check("batch regenerate", lambda: client.post(f"/api/v1/batches/{other}/regenerate", json={}))
    # retry-failed needs a failed report
    failed_rid = sql(path, "SELECT id FROM reports WHERE batch_id=? ORDER BY id", (other,))[0][0]
    job = sql(path, "SELECT id FROM jobs WHERE report_id=? ORDER BY id DESC", (failed_rid,))[0][0]
    db.claim_next_job(path, "w1")
    sql(path, "UPDATE jobs SET status='running', worker_id='w1' WHERE id=?", (job,))
    db.fail_job(path, job, "w1", "boom", actor=db.SYSTEM_WORKER)
    sql(path, "UPDATE reports SET status='failed' WHERE id=?", (failed_rid,))
    check("retry-failed", lambda: client.post(f"/api/v1/batches/{other}/retry-failed"))
    assert not [e for e in sql(path, "SELECT actor FROM audit_events") if e["actor"] == "mallory"]


def test_actor_follows_the_signed_in_user_not_a_previous_one(api_app, root):
    path = api_app.config["DATABASE"]
    rid = seed_report(path, root, objectid=1)
    alice = signed_in_client(api_app, "editor", "alice")
    bob = signed_in_client(api_app, "admin", "bob")
    alice.patch(f"/api/v1/reports/{rid}", json={"overrides": {"notes": "a"}})
    bob.patch(f"/api/v1/reports/{rid}", json={"overrides": {"notes": "b"}})
    actors = [e["actor"] for e in db.list_audit_events(path, report_id=rid) if e["action"] == "override.set"]
    assert actors == ["alice", "bob"]


def test_current_actor_is_none_outside_a_signed_in_request(app):
    with app.test_request_context("/"):
        assert auth.current_actor() is None


@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_legacy_generate_report_version_event_actor_is_the_username(
        mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public,
        tmp_path, monkeypatch):
    path = str(tmp_path / "legacy.db")
    monkeypatch.setattr(config, "DATABASE", path)
    monkeypatch.setattr(app_module, "GENERATED_DIR", str(tmp_path / "generated"))
    monkeypatch.setattr(app_module.locations_of_concern, "fetch_locations_of_concern",
                        lambda *a, **k: ([], []))
    app = app_module.create_app({"DATABASE": path, "TESTING": True})
    db.upsert_features(path, "OBJECTID", [{"attributes": {"OBJECTID": app_module.DISPLAY_OBJECTID,
                                                          "UTAddPtID": "X | 1 Y ST"},
                                           "geometry": {"x": -111.6, "y": 40.7}}], "2026-08-14T00:00:00")
    poly = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = poly
    mock_geometry.find_largest_feature_within.return_value = poly
    mock_geometry.acres.return_value = 0.56
    mock_geometry.square_feet.return_value = 2781.6
    mock_mapping.fetch_static_map_image.return_value = b"map"
    mock_streetview.fetch_streetview_image.return_value = (b"sv", "OK")
    mock_arcgis_public.point_intersects_layer.return_value = True
    client = signed_in_client(app, "editor", "alice")

    resp = client.post("/generate-report", follow_redirects=True)

    assert resp.status_code == 200 and b"Report generated" in resp.data
    created = sql(path, "SELECT * FROM audit_events WHERE action='version.created'")
    assert len(created) == 1 and created[0]["actor"] == "alice"
    report_events = sql(path, "SELECT action, actor FROM audit_events WHERE entity_type != 'user'")
    assert [e["action"] for e in report_events] == ["report.created", "version.created"]
    assert {e["actor"] for e in report_events} == {"alice"}


# --- audit-log actor: worker, CLI, bootstrap ---------------------------------------------------

@pytest.fixture
def wpath(tmp_path):
    p = str(tmp_path / "w.db")
    db.init_db(p)
    return p


@pytest.fixture
def wroot(tmp_path):
    r = tmp_path / "wstorage"
    r.mkdir()
    return str(r)


def assert_all_system_worker(path, mark, minimum=1):
    new = events_since(path, mark)
    assert len(new) >= minimum
    for e in new:
        assert e["actor"] == "system:worker", (e["action"], e["actor"])


def test_worker_success_events_are_system_worker(wpath, wroot, monkeypatch):
    fake_services(monkeypatch)
    rid = seed_report(wpath, wroot)
    db.enqueue_regeneration(wpath, rid, actor="alice")
    mark = max_event_id(wpath)
    assert run(wpath, wroot, worker_id="host-1:4242") is not None
    assert_all_system_worker(wpath, mark, minimum=2)  # claim/start, version.created, completion
    assert not any(":4242" in (e["actor"] or "") for e in events_since(wpath, mark))


def test_worker_failure_events_are_system_worker(wpath, wroot, monkeypatch):
    fake_services(monkeypatch)
    monkeypatch.setitem(worker.HANDLERS, "regenerate_report",
                        lambda job, ctx: (_ for _ in ()).throw(GenerationError("stop")))
    rid = seed_report(wpath, wroot)
    jid = db.enqueue_regeneration(wpath, rid, actor="alice")["id"]
    sql(wpath, "UPDATE jobs SET max_attempts = 1 WHERE id = ?", (jid,))
    mark = max_event_id(wpath)
    run(wpath, wroot, worker_id="host-1:4242")
    assert db.get_job(wpath, jid)["status"] == "failed"
    assert_all_system_worker(wpath, mark, minimum=2)


def test_worker_retry_after_transient_failure_events_are_system_worker(wpath, wroot, monkeypatch):
    import requests
    fake_services(monkeypatch)
    monkeypatch.setitem(worker.HANDLERS, "regenerate_report",
                        lambda job, ctx: (_ for _ in ()).throw(requests.ConnectionError("down")))
    rid = seed_report(wpath, wroot)
    jid = db.enqueue_regeneration(wpath, rid, actor="alice")["id"]
    mark = max_event_id(wpath)
    run(wpath, wroot, worker_id="host-1:4242")
    assert db.get_job(wpath, jid)["status"] == "queued"  # requeued for retry
    assert_all_system_worker(wpath, mark)


def test_unknown_job_type_failure_event_is_system_worker(wpath, wroot):
    rid = seed_report(wpath, wroot)
    jid = db.enqueue_regeneration(wpath, rid)["id"]
    sql(wpath, "UPDATE jobs SET type='nonsense', max_attempts=1 WHERE id=?", (jid,))
    mark = max_event_id(wpath)
    run(wpath, wroot, worker_id="host-1:4242")
    assert_all_system_worker(wpath, mark)


def test_stale_sweep_events_are_system_worker(wpath, wroot):
    rid = seed_report(wpath, wroot)
    jid = db.enqueue_regeneration(wpath, rid, actor="alice")["id"]
    db.claim_next_job(wpath, "dead-host:99")
    mark = max_event_id(wpath)
    assert db.sweep_stale_jobs(wpath, "9999-01-01T00:00:00+00:00") == [jid]
    assert_all_system_worker(wpath, mark)
    # a job that is out of attempts fails (instead of requeueing) and is also attributed
    jid2 = db.enqueue_regeneration(wpath, seed_report(wpath, wroot, objectid=2))["id"]
    sql(wpath, "UPDATE jobs SET max_attempts = 1 WHERE id = ?", (jid2,))
    while db.claim_next_job(wpath, "dead-host:99") is not None:
        pass
    mark = max_event_id(wpath)
    db.sweep_stale_jobs(wpath, "9999-01-01T00:00:00+00:00")
    assert_all_system_worker(wpath, mark)


def test_worker_main_sweep_events_are_system_worker(wpath, wroot, monkeypatch):
    monkeypatch.setattr(worker.config, "DATABASE", wpath)
    monkeypatch.setattr(worker.config, "STORAGE_DIR", wroot)
    monkeypatch.setitem(worker.HANDLERS, "regenerate_report",
                        lambda job, ctx: (_ for _ in ()).throw(GenerationError("stop")))
    rid = seed_report(wpath, wroot)
    jid = db.enqueue_regeneration(wpath, rid)["id"]
    db.claim_next_job(wpath, "dead-worker:1")
    sql(wpath, "UPDATE jobs SET heartbeat_at = '2000-01-01T00:00:00+00:00' WHERE id = ?", (jid,))
    mark = max_event_id(wpath)
    worker.main(["--once"])
    assert_all_system_worker(wpath, mark, minimum=2)


def test_worker_batch_jobs_are_system_worker(api_app, root, fakes):
    path = api_app.config["DATABASE"]
    client = signed_in_client(api_app, "editor", "alice")
    batch_id = new_ec_batch(client, path)
    assert client.post(f"/api/v1/batches/{batch_id}/sync").status_code == 202
    mark = max_event_id(path)
    run_until_idle(path, root)
    assert_all_system_worker(path, mark)
    assert client.post(f"/api/v1/batches/{batch_id}/regenerate", json={}).status_code == 202
    mark = max_event_id(path)
    run_until_idle(path, root)
    assert_all_system_worker(path, mark)


def test_no_audit_event_written_through_the_app_has_a_null_actor(api_app, root, tmp_path, monkeypatch):
    path = api_app.config["DATABASE"]
    fake_services(monkeypatch)
    client = signed_in_client(api_app, "editor", "alice")
    mark = max_event_id(path)
    rid = seed_report(path, root, objectid=1)
    # seed_report writes through db directly with no actor (db defaults stay None); ignore those
    mark = max_event_id(path)
    client.patch(f"/api/v1/reports/{rid}", json={"overrides": {"notes": "x"}})
    client.post(f"/api/v1/reports/{rid}/regenerate")
    run(path, root)
    new = events_since(path, mark)
    assert new and all(e["actor"] for e in new)
    assert {e["actor"] for e in new} <= {"alice", "system:worker"}


def test_system_actor_names_cannot_collide_with_usernames():
    assert not auth.valid_username(db.SYSTEM_WORKER)
    assert not auth.valid_username(db.SYSTEM_CLI)
    assert not auth.valid_username(db.SYSTEM_BOOTSTRAP)
    assert (db.SYSTEM_WORKER, db.SYSTEM_CLI, db.SYSTEM_BOOTSTRAP) == (
        "system:worker", "system:cli", "system:bootstrap")


@pytest.mark.parametrize("name, ok", [
    ("alice", True), ("a.b_c-d9", True), ("x" * 64, True), ("x" * 65, False), ("", False),
    ("Alice", False), ("a b", False), ("a:b", False), ("é", False), ("a\n", False),
])
def test_valid_username(name, ok):
    assert auth.valid_username(name) is ok
