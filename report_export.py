"""Downloadable exports (#11): a report version as a zipped HTML bundle or a PDF, a project as
one zip, and the project summary sheet as a PDF. Flask-free; never imports `app`.

Everything is built in memory or a temporary directory; version directories stay immutable
(D5). PDFs are the bundle's index.html printed by pdf_export.
"""
import io
import json
import os
import re
import tempfile
import zipfile

import db
import pdf_export
import report_render

MANIFEST_NAME = "manifest.json"


class PdfError(Exception):
    """The PDF renderer (headless Chromium) failed."""


def report_basename(report_id, version):
    return f"report-{report_id}-v{version}"


def _print_pdf(html_path, out_dir):
    pdf_path = os.path.join(out_dir, "export.pdf")
    try:
        pdf_export.html_file_to_pdf(html_path, pdf_path)
        with open(pdf_path, "rb") as f:
            return f.read()
    except Exception as exc:
        raise PdfError(f"PDF rendering failed: {exc}") from exc


def report_zip(db_path, storage_root, report_id, version):
    """The version as zip bytes: report-<id>-v<n>/index.html plus images/."""
    bundle = report_render.version_bundle(db_path, storage_root, report_id, version)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        report_render.write_zip(bundle, zf, report_basename(report_id, version))
    return buf.getvalue()


def report_pdf(db_path, storage_root, report_id, version):
    """The version as PDF bytes. Raises PdfError if the renderer fails."""
    bundle = report_render.version_bundle(db_path, storage_root, report_id, version)
    with tempfile.TemporaryDirectory() as tmp:
        return _print_pdf(report_render.write_dir(bundle, tmp), tmp)


def summary_pdf(html_path):
    """A summary sheet (self-contained HTML, thumbnails inlined) as PDF bytes."""
    with tempfile.TemporaryDirectory() as tmp:
        return _print_pdf(html_path, tmp)


def _folder_name(row, profile, taken):
    """BuildingID for Eagle Cove (as the project script names folders; else the address, else the
    OBJECTID, see db.building_key), else report-<id>."""
    name = None
    if profile == "eagle_cove":
        name = re.sub(r"[^A-Za-z0-9._-]+", "_", db.building_key(row["attrs"]) or "").strip("._")
    name = name or f"report-{row['report_id']}"
    if name in taken:
        name = f"{name}-{row['report_id']}"
    taken.add(name)
    return name


def _address(attrs):
    raw = attrs.get("UTAddPtID") or ""
    return (raw.split("|", 1)[1] if "|" in raw else raw).strip() or None


def project_zip(db_path, storage_root, project_id, fileobj):
    """Write the project as a zip to fileobj. Raises db.NotFoundError.

    project-<id>/<folder>/ per report with a stored version, project-<id>/summary.html when a
    summary sheet exists, and project-<id>/manifest.json listing what was included and skipped.
    """
    project, rows = db.list_project_export_rows(db_path, project_id)
    summary = summary_path(db_path, storage_root, project_id)
    prefix = f"project-{project_id}"
    manifest = {
        "project": {"id": project["id"], "name": project["name"], "profile": project["profile"]},
        "summary": None, "reports": [], "skipped": [],
    }
    taken = {"summary.html", MANIFEST_NAME}
    with zipfile.ZipFile(fileobj, "w", zipfile.ZIP_DEFLATED) as zf:
        for row in rows:
            entry = {"report_id": row["report_id"], "objectid": row["objectid"]}
            if row["version"] is None:
                manifest["skipped"].append({**entry, "reason": "no_version"})
                continue
            if not row["storage_path"]:
                manifest["skipped"].append({**entry, "reason": "no_files"})
                continue
            bundle = report_render.version_bundle(
                db_path, storage_root, row["report_id"], row["version"])
            folder = _folder_name(row, project["profile"], taken)
            report_render.write_zip(bundle, zf, f"{prefix}/{folder}")
            manifest["reports"].append({
                **entry, "building_id": row["attrs"].get("BuildingID"),
                "address": _address(row["attrs"]), "version": row["version"], "folder": folder,
            })
        if summary is not None:
            zf.write(summary, f"{prefix}/summary.html")
            manifest["summary"] = "summary.html"
        zf.writestr(f"{prefix}/{MANIFEST_NAME}", json.dumps(manifest, indent=2))
    return manifest


def summary_path(db_path, storage_root, project_id):
    """Absolute path of the project's latest summary sheet, or None. Raises db.NotFoundError."""
    summary = db.latest_project_summary(db_path, project_id)
    if summary is None:
        return None
    storage_path, filename = summary
    return os.path.join(os.path.abspath(storage_root), storage_path, filename)
