"""Serve the frontend build (frontend/dist) from Flask (architecture D1).

Only the SPA's own top-level paths are registered, so `/` (a redirect to /reports), `/info`,
the API (`/api/`), and report files (`/files/`) are never shadowed. Keep CLIENT_ROUTES in
step with frontend/src/routes.tsx. Without a build, these routes are 404s that say how to
build it; in development use the Vite server instead (README, "Frontend").
"""
import os

from flask import abort, current_app, send_from_directory

DEFAULT_DIST_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "frontend", "dist")
# "batches" is the old name of "projects"; the client redirects it so old links still work.
CLIENT_ROUTES = ("reports", "projects", "batches", "login")
ROOT_FILES = (
    "favicon.svg", "favicon.ico", "apple-touch-icon.png", "site.webmanifest",
    "wildfire-shield-192.png", "wildfire-shield-512.png",
)


def _dist_dir():
    return current_app.config["FRONTEND_DIST"]


def _require_build():
    if not os.path.isfile(os.path.join(_dist_dir(), "index.html")):
        abort(404, description="Frontend not built. Run `npm run build` in frontend/.")


def index(path=None):
    _require_build()
    response = send_from_directory(_dist_dir(), "index.html")
    # index.html names the current hashed bundles, so browsers must revalidate it.
    response.headers["Cache-Control"] = "no-cache"
    return response


def asset(path):
    _require_build()
    # Vite puts a content hash in every asset filename, so they never change.
    return send_from_directory(os.path.join(_dist_dir(), "assets"), path, max_age=31536000)


def root_file(filename):
    _require_build()
    return send_from_directory(_dist_dir(), filename)


def register(app):
    app.config.setdefault("FRONTEND_DIST", DEFAULT_DIST_DIR)
    for name in CLIENT_ROUTES:
        app.add_url_rule(f"/{name}", endpoint=f"spa_{name}", view_func=index)
        app.add_url_rule(f"/{name}/", endpoint=f"spa_{name}_slash", view_func=index)
        app.add_url_rule(f"/{name}/<path:path>", endpoint=f"spa_{name}_path", view_func=index)
    app.add_url_rule("/assets/<path:path>", endpoint="spa_asset", view_func=asset)
    for filename in ROOT_FILES:
        app.add_url_rule(f"/{filename}", endpoint=f"spa_{filename}", view_func=root_file,
                         defaults={"filename": filename})
