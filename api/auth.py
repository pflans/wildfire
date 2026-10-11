"""Sign-in: session login, logout and the current user (README, "Authentication")."""
import logging

import marshmallow as ma
from flask import current_app, g, session

import auth as authz
import db
from api.blueprint import Blueprint
from api.errors import abort

log = logging.getLogger(__name__)

blp = Blueprint(
    "auth", __name__, url_prefix="/api/v1/auth",
    description="Sign in with a username and password. The session is a same-origin cookie.",
)

INVALID_CREDENTIALS = "Incorrect username or password."


class UserSchema(ma.Schema):
    id = ma.fields.Integer(required=True)
    username = ma.fields.String(required=True)
    role = ma.fields.String(required=True, metadata={"description": "viewer, editor or admin"})


class LoginSchema(ma.Schema):
    username = ma.fields.String(required=True)
    password = ma.fields.String(required=True)


@blp.route("/login", methods=["POST"])
@blp.doc(operationId="login")
@blp.arguments(LoginSchema)
@blp.response(200, UserSchema)
@blp.alt_response(401, description="Wrong username or password, or the user is disabled "
                                   "(code invalid_credentials)")
def login(body):
    username = authz.normalize_username(body["username"])
    path = current_app.config["DATABASE"]
    user = db.get_user_by_username(path, username)
    if user is None:
        authz.verify_dummy(body["password"])
        ok = False
    else:
        ok = authz.verify_password(user["password_hash"], body["password"]) and not user["disabled"]
    if not ok:
        log.warning("failed login for username %r", username[:64])
        abort(401, INVALID_CREDENTIALS, code="invalid_credentials")
    db.record_login(path, user["id"])
    authz.sign_in(user)
    return {"id": user["id"], "username": user["username"], "role": user["role"]}


@blp.route("/logout", methods=["POST"])
@blp.doc(operationId="logout")
@blp.response(204)
def logout():
    session.clear()
    return ""


@blp.route("/me", methods=["GET"])
@blp.doc(operationId="getCurrentUser")
@blp.response(200, UserSchema)
def me():
    return g.user
