import os

from flask import Flask, redirect

import api
import config
import db
import spa
import storage


def info():
    body = (
        f"deployed commit: {os.environ.get('GIT_SHA', 'unknown')}\n"
        f"deployed at: {os.environ.get('DEPLOY_TIME', 'unknown')}\n"
    )
    return body, 200, {"Content-Type": "text/plain"}


def index():
    return redirect("/reports")


def create_app(test_config=None):
    app = Flask(__name__)
    app.config.from_mapping(
        SECRET_KEY=config.FLASK_SECRET_KEY,
        DATABASE=config.DATABASE,
        STORAGE_DIR=config.STORAGE_DIR,
        DEFAULT_PROJECTS=config.DEFAULT_PROJECTS,
    )
    if test_config:
        app.config.update(test_config)

    db.init_db(app.config["DATABASE"])
    db.ensure_default_projects(app.config["DATABASE"], app.config["DEFAULT_PROJECTS"])

    # The old single-property page lived here; the report management app replaces it.
    app.add_url_rule("/", view_func=index)
    app.add_url_rule("/info", view_func=info)

    # Report files (maps, photos) under STORAGE_DIR. Unauthenticated until #12.
    app.add_url_rule("/files/<path:path>", endpoint="files", view_func=storage.serve_file,
                     merge_slashes=False)

    api.init_app(app)
    # The report management app's frontend build, at /reports, /projects, /login.
    spa.register(app)
    return app


# Module-level instance for `python app.py`, gunicorn (`app:app`), scripts and tests.
app = create_app()


if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=5050)
