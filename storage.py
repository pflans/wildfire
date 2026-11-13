"""Report file storage (D5): the STORAGE_DIR root, asset URLs, and the /files route.

Version directories are immutable, so asset URLs carry no cache-busting query. Versions
with a NULL storage_path (made by the retired single-property page, whose images lived in
static/generated/) have no attributable files and get null URLs.
"""
import json
import os
import shutil
import uuid
from urllib.parse import quote

from flask import current_app, send_from_directory


def root():
    return os.path.abspath(current_app.config["STORAGE_DIR"])


def asset_url(storage_path, relpath):
    if not storage_path or not relpath:
        return None
    segments = [*str(storage_path).split("/"), *str(relpath).split("/")]
    return "/files/" + "/".join(quote(s, safe="") for s in segments if s)


# --- Write side (Flask-free: used by the worker, which has no app context) ---------------------

def version_relpath(report_id, version):
    return f"reports/{report_id}/v{version}"


def live_photos_relpath(report_id):
    """Where the Photos tab keeps the photos it fetched for a report with no version yet."""
    return f"reports/{report_id}/photos"


def staging_dir(root_dir, report_id, job_id, attempt):
    """A fresh working directory (with images/) next to the report's version directories."""
    path = os.path.join(
        os.path.abspath(root_dir), "reports", str(report_id), f".staging-{job_id}-{attempt}"
    )
    shutil.rmtree(path, ignore_errors=True)
    os.makedirs(os.path.join(path, "images"))
    return path


def promote(root_dir, staging, report_id, version):
    """Move a staging directory to its version directory; returns the version's relpath.

    Any existing target is an orphan from a crashed attempt (no row references a version
    that is still being created) and is replaced.
    """
    relpath = version_relpath(report_id, version)
    target = os.path.join(os.path.abspath(root_dir), relpath)
    shutil.rmtree(target, ignore_errors=True)
    os.replace(staging, target)
    return relpath


def summary_relpath(project_id, job_id):
    return f"projects/{project_id}/summary/{job_id}"


def project_staging_dir(root_dir, project_id, job_id, attempt):
    """A fresh working directory for a project-level job, next to the project's outputs."""
    path = os.path.join(
        os.path.abspath(root_dir), "projects", str(project_id), f".staging-{job_id}-{attempt}"
    )
    shutil.rmtree(path, ignore_errors=True)
    os.makedirs(path)
    return path


def promote_summary(root_dir, staging, project_id, job_id):
    """Move a staging directory to the job's summary directory; returns its relpath.

    As promote(): an existing target is an orphan from a crashed attempt and is replaced.
    """
    relpath = summary_relpath(project_id, job_id)
    target = os.path.join(os.path.abspath(root_dir), relpath)
    shutil.rmtree(target, ignore_errors=True)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    os.replace(staging, target)
    return relpath


def save_cover_upload(root_dir, report_id, data, ext):
    """Write an uploaded cover image next to the report's versions; returns its relpath.

    Each upload gets a new name, so a version being generated never sees a half-written file.
    """
    relpath = f"reports/{report_id}/cover/{uuid.uuid4().hex}.{ext}"
    target = os.path.join(os.path.abspath(root_dir), relpath)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "wb") as f:
        f.write(data)
    return relpath


def remove_file(root_dir, relpath):
    if relpath:
        try:
            os.remove(os.path.join(os.path.abspath(root_dir), relpath))
        except FileNotFoundError:
            pass


def stage_cover(root_dir, staging, upload_relpath):
    """Copy the report's uploaded cover into a staging directory; returns its version relpath."""
    ext = os.path.splitext(upload_relpath)[1]
    relpath = f"images/cover{ext}"
    shutil.copyfile(os.path.join(os.path.abspath(root_dir), upload_relpath),
                    os.path.join(staging, relpath))
    return relpath


def discard(path):
    shutil.rmtree(path, ignore_errors=True)


def serve_file(path):
    # send_from_directory uses safe_join: ".." and absolute paths are a 404.
    return send_from_directory(root(), path)


def version_assets(version_row):
    """URLs for a version's map, street view and cover images (null without a storage_path).

    The cover is the version's uploaded cover if it has one, else its street view photo.
    """
    storage_path = version_row["storage_path"]
    streetview = None
    if version_row["streetview_status"] == "OK":
        streetview = asset_url(storage_path, version_row["streetview_image_path"])
    return {
        "map_image": asset_url(storage_path, version_row["map_image_path"]),
        "streetview_image": streetview,
        "cover_image": asset_url(storage_path, version_row["cover_image_path"]) or streetview,
    }


def cover_upload_url(upload_relpath):
    """URL of a report's uploaded cover image (under STORAGE_DIR), or None."""
    if not upload_relpath:
        return None
    directory, name = upload_relpath.rsplit("/", 1)
    return asset_url(directory, name)


def version_locations(version_row):
    """Parsed locations of concern, each with `photo_urls` added."""
    storage_path = version_row["storage_path"]
    locations = json.loads(version_row["locations_of_concern_json"] or "[]")
    for loc in locations:
        loc["photo_urls"] = [
            asset_url(storage_path, f"images/{name}") for name in loc.get("photos") or []
        ]
    return locations
