import sqlite3

import marshmallow as ma
from flask import current_app

import db
from api.blueprint import Blueprint

blp = Blueprint("health", __name__, url_prefix="/api/v1/health", description="Service health")


class CheckSchema(ma.Schema):
    status = ma.fields.String(required=True, metadata={"description": "'ok' or 'error'"})
    schema_version = ma.fields.Integer(allow_none=True)
    error = ma.fields.String()


class HealthSchema(ma.Schema):
    status = ma.fields.String(required=True, metadata={"description": "'ok' if every check passed, else 'error'"})
    checks = ma.fields.Dict(keys=ma.fields.String(), values=ma.fields.Nested(CheckSchema), required=True)


def _database_check():
    try:
        return {"status": "ok", "schema_version": db.schema_version(current_app.config["DATABASE"])}
    except sqlite3.Error as exc:
        current_app.logger.warning("health check: database error: %s", exc)
        return {"status": "error", "error": "database unavailable"}


@blp.route("")
@blp.doc(operationId="getHealth")
@blp.response(200, HealthSchema)
@blp.alt_response(503, schema=HealthSchema, description="A check failed")
def health():
    checks = {"database": _database_check()}
    ok = all(c["status"] == "ok" for c in checks.values())
    return {"status": "ok" if ok else "error", "checks": checks}, 200 if ok else 503, {"Cache-Control": "no-store"}
