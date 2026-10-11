"""JSON API, mounted at /api/v1. Conventions are documented in README.md ("JSON API")."""
from flask import Flask, request
from flask_smorest import Api as SmorestApi

from api import auth, batches, errors, health, jobs, properties, reports

API_PREFIX = "/api/v1"
API_PATH_PREFIX = "/api/"
BLUEPRINTS = (health.blp, auth.blp, properties.blp, reports.blp, jobs.blp, batches.blp)

DEFAULT_CONFIG = {
    "API_TITLE": "Wildfire Report Management API",
    "API_VERSION": "v1",
    "OPENAPI_VERSION": "3.0.3",
    "OPENAPI_URL_PREFIX": API_PREFIX,
    "OPENAPI_JSON_PATH": "openapi.json",
    "OPENAPI_SWAGGER_UI_PATH": "docs",
    "OPENAPI_SWAGGER_UI_URL": "https://cdn.jsdelivr.net/npm/swagger-ui-dist/",
    "OPENAPI_SWAGGER_UI_CONFIG": {"deepLinking": True},
}


class Api(SmorestApi):
    ERROR_SCHEMA = errors.ErrorSchema

    def handle_http_exception(self, error):
        # flask-smorest registers this for the whole app; keep HTML errors outside the API.
        if not request.path.startswith(API_PATH_PREFIX):
            return error
        data = getattr(error, "data", None) or {}
        # 500s raised by Flask for unhandled exceptions carry no safe message to expose.
        message = data.get("message") if error.code != 500 else None
        if message is None and error.code not in errors.DEFAULT_MESSAGES:
            message = error.description
        details = data.get("errors") or data.get("messages")
        headers = data.get("headers") or {}
        if error.code == 405 and hasattr(error, "valid_methods") and error.valid_methods:
            headers = {**headers, "Allow": ", ".join(error.valid_methods)}
        body = errors.error_body(error.code, error.name, message, data.get("error_code"), details)
        return body, error.code, headers

    def _register_pagination_header(self):
        # Lists return pagination in the body envelope (api.pagination), not flask-smorest's
        # X-Pagination header; skip registering its unused PaginationMetadata schema.
        pass


def init_app(app: Flask) -> Api:
    for key, value in DEFAULT_CONFIG.items():
        app.config.setdefault(key, value)
    # Keep JSON objects in definition order (e.g. report `fields` in registry display order).
    app.json.sort_keys = False
    api = Api(app)
    # Session cookie sign-in (api/auth.py). Public operations override this with `security: []`.
    api.spec.components.security_scheme(
        "sessionCookie", {"type": "apiKey", "in": "cookie", "name": "session"})
    api.spec.options["security"] = [{"sessionCookie": []}]
    for blp in BLUEPRINTS:
        api.register_blueprint(blp)
    return api
