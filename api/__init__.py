"""JSON API, mounted at /api/v1. Conventions are documented in README.md ("JSON API")."""
from flask import Flask

from api import health, properties
from api.errors import Api

API_PREFIX = "/api/v1"
BLUEPRINTS = (health.blp, properties.blp)

DEFAULT_CONFIG = {
    "API_TITLE": "Wildfire Report Management API",
    "API_VERSION": "v1",
    "OPENAPI_VERSION": "3.0.3",
    "OPENAPI_URL_PREFIX": API_PREFIX,
    "OPENAPI_JSON_PATH": "openapi.json",
    "OPENAPI_SWAGGER_UI_PATH": "docs",
    "OPENAPI_SWAGGER_UI_URL": "https://cdn.jsdelivr.net/npm/swagger-ui-dist/",
}


def init_app(app: Flask) -> Api:
    for key, value in DEFAULT_CONFIG.items():
        app.config.setdefault(key, value)
    api = Api(app)
    for blp in BLUEPRINTS:
        api.register_blueprint(blp)
    return api
