"""Authentication, roles and permissions (issue #12).

Sign-in is a Flask signed-cookie session holding {"uid", "epoch"}. Every request goes through
`before_request` hooks: an Origin check on unsafe methods (CSRF), `load_user`, then `enforce`.

The permission policy is fail-closed and lives in `policy_for`. It resolves an endpoint and
method to PUBLIC, DENIED, or the minimum role:
  1. PUBLIC_ENDPOINTS (and the SPA shell, `spa_*`, and the Swagger UI, `api-docs.*`): PUBLIC.
  2. ENDPOINT_ROLES: explicit per-endpoint minimum role.
  3. API blueprints, /files and /static: GET/HEAD/OPTIONS need viewer, other methods editor.
  4. Anything else: DENIED (403 for everyone), so a new route must be given a policy.
"""
import logging
import re
from datetime import timedelta
from urllib.parse import quote, urlsplit

import click
from flask import abort, current_app, g, redirect, request, session, url_for
from flask.cli import AppGroup
from werkzeug.security import check_password_hash, generate_password_hash

import config
import db

log = logging.getLogger(__name__)

ROLES = db.ROLES
PUBLIC = "public"
DENIED = "denied"

USERNAME_RE = re.compile(r"^[a-z0-9._-]{1,64}$")
MIN_PASSWORD_LENGTH = 12
SAFE_METHODS = ("GET", "HEAD", "OPTIONS")
UNSAFE_METHODS = ("POST", "PUT", "PATCH", "DELETE")

PUBLIC_ENDPOINTS = frozenset({"info", "health.health", "auth.login", "auth.logout"})
PUBLIC_ENDPOINT_PREFIXES = ("spa_", "api-docs.")
ENDPOINT_ROLES = {
    "index": "viewer",
    "report_pdf": "viewer",
    "sync": "editor",
    "generate_report": "editor",
    "export_report": "editor",
}
API_BLUEPRINTS = frozenset({"properties", "reports", "jobs", "batches", "auth"})
FILE_ENDPOINTS = frozenset({"files", "static"})
# Legacy HTML pages send anonymous users to the sign-in page; everything else gets a status.
LEGACY_PAGE_ENDPOINTS = frozenset(ENDPOINT_ROLES)


# --- Policy -----------------------------------------------------------------------------------

def has_role(user, minimum):
    return user is not None and ROLES.index(user["role"]) >= ROLES.index(minimum)


def policy_for(endpoint, method):
    if endpoint in PUBLIC_ENDPOINTS or endpoint.startswith(PUBLIC_ENDPOINT_PREFIXES):
        return PUBLIC
    if endpoint in ENDPOINT_ROLES:
        return ENDPOINT_ROLES[endpoint]
    blueprint = endpoint.split(".", 1)[0] if "." in endpoint else None
    if blueprint in API_BLUEPRINTS or endpoint in FILE_ENDPOINTS:
        return "viewer" if method.upper() in SAFE_METHODS else "editor"
    return DENIED


# --- Passwords --------------------------------------------------------------------------------

_dummy_hash = None


def hash_password(password):
    return generate_password_hash(password)


def verify_password(password_hash, password):
    return check_password_hash(password_hash, password)


def verify_dummy(password):
    """Spend the same time as a real check, so response timing does not reveal valid usernames."""
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = generate_password_hash("not-a-real-password")
    check_password_hash(_dummy_hash, password)


def normalize_username(raw):
    return (raw or "").strip().lower()


def valid_username(username):
    return bool(USERNAME_RE.match(username))


# --- Request hooks ----------------------------------------------------------------------------

def current_actor():
    user = getattr(g, "user", None)
    return user["username"] if user else None


def sign_in(user):
    """Start a session for `user` (a users row). Clearing first prevents session fixation."""
    session.clear()
    session["uid"] = user["id"]
    session["epoch"] = user["session_epoch"]
    session.permanent = True


def load_user():
    g.user = None
    uid = session.get("uid")
    if uid is None:
        return
    user = db.get_user(current_app.config["DATABASE"], uid)
    if user is None or user["disabled"] or user["session_epoch"] != session.get("epoch"):
        session.clear()
        return
    g.user = {"id": user["id"], "username": user["username"], "role": user["role"]}


def _is_api_request():
    return request.path.startswith("/api/")


def _fail(status, code, message):
    if _is_api_request():
        from api import errors
        errors.abort(status, message, code=code)
    abort(status, description=message)


def _origin(url):
    parts = urlsplit(url)
    if not parts.scheme or not parts.netloc:
        return None
    return f"{parts.scheme}://{parts.netloc}".lower()


def check_origin():
    """CSRF second layer (SameSite=Lax is the first): unsafe requests must come from this origin
    or a trusted one. Requests with neither Origin nor Referer (curl, test clients) pass."""
    if request.endpoint is None or request.method not in UNSAFE_METHODS:
        return
    claimed = request.headers.get("Origin")
    if claimed is None:
        referer = request.headers.get("Referer")
        if referer is None:
            return
        claimed = _origin(referer) or "null"
    claimed = claimed.rstrip("/").lower()
    allowed = {_origin(request.host_url)}
    allowed.update(o.lower() for o in current_app.config.get("CSRF_TRUSTED_ORIGINS", ()))
    if claimed not in allowed:
        log.warning("csrf: rejected %s %s from origin %s", request.method, request.path, claimed)
        _fail(403, "csrf_failed", "Cross-site request rejected.")


def enforce():
    if request.endpoint is None:  # 404/405: let the normal error handling answer
        return
    policy = policy_for(request.endpoint, request.method)
    if policy == PUBLIC:
        return
    if policy == DENIED:
        log.error("endpoint %s has no permission policy; denying (see auth.policy_for)",
                  request.endpoint)
        _fail(403, "forbidden", "Forbidden.")
    if g.user is None:
        if request.endpoint in LEGACY_PAGE_ENDPOINTS:
            nxt = request.full_path.rstrip("?") if request.method in SAFE_METHODS else "/"
            return redirect(f"{url_for('spa_login')}?next={quote(nxt, safe='')}")
        _fail(401, "unauthorized", "Sign in required.")
    if not has_role(g.user, policy):
        _fail(403, "forbidden", "You do not have permission to do that.")


def before_request():
    # Returning a value from a before_request hook short-circuits the request.
    check_origin()
    load_user()
    return enforce()


# --- Users CLI and bootstrap ------------------------------------------------------------------

users_cli = AppGroup("users", help="Manage sign-in accounts.")


def _db_path():
    return current_app.config["DATABASE"]


def _read_password(password_stdin):
    if password_stdin:
        password = click.get_text_stream("stdin").readline().rstrip("\r\n")
    else:
        password = click.prompt("Password", hide_input=True, confirmation_prompt=True)
    if len(password) < MIN_PASSWORD_LENGTH:
        raise click.ClickException(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")
    return password


def _cli_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except (db.ConflictError, LookupError, ValueError) as exc:
        raise click.ClickException(str(exc.args[0] if isinstance(exc, LookupError) else exc))


role_option = click.option("--role", type=click.Choice(ROLES), default="viewer", show_default=True)
stdin_option = click.option("--password-stdin", is_flag=True,
                            help="Read the password from the first line of stdin.")


@users_cli.command("create")
@click.argument("username")
@role_option
@stdin_option
def users_create(username, role, password_stdin):
    """Create a user; the password is prompted for or read from stdin."""
    if not valid_username(username):
        raise click.ClickException(
            "Username must be 1-64 characters of lowercase letters, digits, '.', '_' or '-'.")
    password = _read_password(password_stdin)
    _cli_call(db.create_user, _db_path(), username, hash_password(password), role,
              actor=db.SYSTEM_CLI)
    click.echo(f"Created {role} {username}.")


@users_cli.command("set-password")
@click.argument("username")
@stdin_option
def users_set_password(username, password_stdin):
    """Change a user's password and sign them out everywhere."""
    password = _read_password(password_stdin)
    _cli_call(db.set_user_password, _db_path(), username, hash_password(password),
              actor=db.SYSTEM_CLI)
    click.echo(f"Password changed for {username}.")


@users_cli.command("set-role")
@click.argument("username")
@click.argument("role", type=click.Choice(ROLES))
def users_set_role(username, role):
    """Change a user's role (effective on their next request)."""
    _cli_call(db.set_user_role, _db_path(), username, role, actor=db.SYSTEM_CLI)
    click.echo(f"{username} is now {role}.")


@users_cli.command("disable")
@click.argument("username")
def users_disable(username):
    """Disable a user and sign them out everywhere."""
    _cli_call(db.set_user_disabled, _db_path(), username, True, actor=db.SYSTEM_CLI)
    click.echo(f"Disabled {username}.")


@users_cli.command("enable")
@click.argument("username")
def users_enable(username):
    """Re-enable a disabled user."""
    _cli_call(db.set_user_disabled, _db_path(), username, False, actor=db.SYSTEM_CLI)
    click.echo(f"Enabled {username}.")


@users_cli.command("list")
def users_list():
    """List users (never shows password hashes)."""
    for user in db.list_users(_db_path()):
        state = "disabled" if user["disabled"] else "active"
        click.echo(f"{user['username']}\t{user['role']}\t{state}")


def bootstrap_admin(app):
    """Create the admin named by BOOTSTRAP_ADMIN_USERNAME/PASSWORD if no such user exists.
    Never changes an existing user, so it is safe to leave configured."""
    username = normalize_username(app.config.get("BOOTSTRAP_ADMIN_USERNAME"))
    password = app.config.get("BOOTSTRAP_ADMIN_PASSWORD")
    if not username or not password:
        return
    path = app.config["DATABASE"]
    if db.get_user_by_username(path, username) is not None:
        return
    if not valid_username(username):
        app.logger.error("BOOTSTRAP_ADMIN_USERNAME is not a valid username; no admin created")
        return
    if len(password) < MIN_PASSWORD_LENGTH:
        app.logger.warning("BOOTSTRAP_ADMIN_PASSWORD is shorter than %d characters",
                           MIN_PASSWORD_LENGTH)
    try:
        db.create_user(path, username, hash_password(password), "admin",
                       actor=db.SYSTEM_BOOTSTRAP)
    except db.ConflictError:
        return  # another process started at the same time and created it
    app.logger.info("created bootstrap admin %s", username)


def default_config():
    """Flask config for sessions and auth, from the environment (see config.auth_settings)."""
    settings = config.auth_settings()
    return {
        **settings,
        "SESSION_COOKIE_HTTPONLY": True,
        "SESSION_COOKIE_SAMESITE": "Lax",
        "PERMANENT_SESSION_LIFETIME": timedelta(hours=settings["SESSION_LIFETIME_HOURS"]),
    }


def init_app(app):
    if app.config["SECRET_KEY"] == config.DEFAULT_SECRET_KEY:
        app.logger.warning(
            "FLASK_SECRET_KEY is not set: using the default secret key, so anyone can forge a "
            "session cookie. Set FLASK_SECRET_KEY to a long random string.")
    app.before_request(before_request)
    app.cli.add_command(users_cli)
