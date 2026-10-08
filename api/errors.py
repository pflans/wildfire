"""One JSON error format for every response under /api/.

    {"error": {"code": "not_found", "message": "...", "details": {...}}}

`code` is a stable snake_case string clients can switch on; `details` is optional
(validation errors put field messages there, keyed by location then field).
"""
import re

import marshmallow as ma
from flask_smorest import abort as smorest_abort

ERROR_CODES = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    422: "validation_error",
    500: "internal_error",
    503: "service_unavailable",
}

DEFAULT_MESSAGES = {
    422: "Request validation failed.",
    500: "An unexpected error occurred.",
}


class ErrorBodySchema(ma.Schema):
    code = ma.fields.String(required=True, metadata={"description": "Stable machine-readable error code"})
    message = ma.fields.String(required=True, metadata={"description": "Human-readable message"})
    details = ma.fields.Dict(metadata={"description": "Extra context, e.g. field validation messages"})


class ErrorSchema(ma.Schema):
    error = ma.fields.Nested(ErrorBodySchema, required=True)


def abort(status, message=None, code=None, details=None):
    """Raise an HTTP error that the API handler renders in the standard format."""
    kwargs = {}
    if message is not None:
        kwargs["message"] = message
    if code is not None:
        kwargs["error_code"] = code
    if details is not None:
        kwargs["errors"] = details
    smorest_abort(status, **kwargs)


def error_code(status, name):
    return ERROR_CODES.get(status) or re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def error_body(status, name, message=None, code=None, details=None):
    body = {
        "code": code or error_code(status, name),
        "message": message or DEFAULT_MESSAGES.get(status) or name,
    }
    if details:
        body["details"] = details
    return {"error": body}

