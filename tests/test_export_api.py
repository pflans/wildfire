"""Export and download endpoints (#11): single report (current or given version) as a zip or
PDF, project zip, and the project summary sheet. Chromium is faked except in the last test."""
import io
import json
import os
import re
import zipfile

import pytest

import db
import pdf_export
import report_builder
import report_export
import report_render
from projects_support import (  # noqa: F401  (fixtures)
    api_app, client, err, ha_feature, new_ec_project, path, root, seed_ec_features, storage_dir,
)
from jobs_support import fake_services, run, seed_report, sql
from scripts.generate_fixture_report import ATTRIBUTES as FIXTURE_ATTRS
from test_pdf_export import _chromium_available

REPORTS = "/api/v1/reports"
PROJECTS = "/api/v1/projects"
ASSETS = {f"images/{n}" for n in report_builder.REPORT_ASSET_FILENAMES}


def version_data(**overrides):
    data = {
        "parcel_acres": 0.62, "building_sqft": 2875.0, "map_image_path": "images/map.png",
        "streetview_image_path": "images/streetview.jpg", "streetview_status": "OK",
        "generated_at": "2026-10-05T12:00:00+00:00", "in_wui_zone": 1,
        "fire_station_distance_mi": 2.34, "fire_station_name": "Station 33",
        "historical_fires_json": None, "site_slope_building_deg": 6.2,
        "site_slope_parcel_deg": 11.8, "locations_of_concern_json": json.dumps([
            {"kind": "marker", "number": 1, "label": "1", "findings": "Firewood.", "recommendations": None,
             "photos": ["concern_1_1.jpg"]}]),
    }
    data.update(overrides)
    return data


def add_version(path, root, objectid, *, attrs=None, files=("map.png", "streetview.jpg",
                                                              "concern_1_1.jpg"), **overrides):
    """Write the version's files, then save it (as the worker would). Returns (report_id, n)."""
    if attrs is not None:
        db.upsert_features(path, "OBJECTID", [{"attributes": {**attrs, "OBJECTID": objectid},
                                               "geometry": {"x": -111.52, "y": 40.66}}],
                           "2026-10-01T00:00:00+00:00")
    found = sql(path, "SELECT id FROM reports WHERE objectid = ?", (objectid,))
    report_id = found[0][0] if found else db.create_report(path, objectid)
    n = len(db.list_versions(path, report_id)) + 1
    rel = f"reports/{report_id}/v{n}"
    os.makedirs(os.path.join(root, rel, "images"))
    for name in files:
        with open(os.path.join(root, rel, "images", name), "wb") as f:
            f.write(f"v{n}-{name}".encode())
    db.save_report(path, objectid, **version_data(**overrides), storage_path=rel)
    return report_id, n


def unzip(resp):
    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert resp.mimetype == "application/zip"
    return zipfile.ZipFile(io.BytesIO(resp.data))


def attachment(resp):
    return re.search(r'filename="?([^";]+)', resp.headers["Content-Disposition"]).group(1)


def referenced_images(html):
    return set(re.findall(r'(?:src="|url\(")(images/[^"]+)"', html))


@pytest.fixture
def fake_pdf(monkeypatch):
    """Replace Chromium: record the printed HTML and write a stub PDF."""
    printed = []

    def html_file_to_pdf(html_path, pdf_path):
        folder = os.path.dirname(html_path)
        with open(html_path, encoding="utf-8") as f:
            html = f.read()
        missing = [ref for ref in referenced_images(html)
                   if not os.path.isfile(os.path.join(folder, ref))]
        printed.append({"html": html, "missing": missing, "path": html_path})
        with open(pdf_path, "wb") as f:
            f.write(b"%PDF-1.7 stub")

    monkeypatch.setattr(pdf_export, "html_file_to_pdf", html_file_to_pdf)
    return printed


# --- Single report ----------------------------------------------------------------------------

def test_export_current_version_as_zip(client, path, root):
    add_version(path, root, 7, attrs=FIXTURE_ATTRS)
    report_id, _ = add_version(path, root, 7, files=("map.png",), streetview_status="ZERO_RESULTS",
                               streetview_image_path=None, locations_of_concern_json=None)

    resp = client.get(f"{REPORTS}/{report_id}/export")

    assert attachment(resp) == f"report-{report_id}-v2.zip"
    zf = unzip(resp)
    prefix = f"report-{report_id}-v2/"
    names = set(zf.namelist())
    assert names == {prefix + "index.html", prefix + "images/map.png",
                     *(prefix + a for a in ASSETS)}
    assert zf.read(prefix + "images/map.png") == b"v2-map.png"
    html = zf.read(prefix + "index.html").decode()
    assert "1234 FIXTURE RIDGE RD" in html
    assert 'class="toolbar"' not in html  # export branch: no buttons
    assert {prefix + ref for ref in referenced_images(html)} <= names
    # Same bytes as the render module produces for that version.
    assert html == report_render.version_bundle(path, root, report_id, 2).html


def test_export_specific_version(client, path, root):
    report_id, _ = add_version(path, root, 7, attrs=FIXTURE_ATTRS)
    add_version(path, root, 7, files=("map.png",))

    zf = unzip(client.get(f"{REPORTS}/{report_id}/versions/1/export?format=html"))
    prefix = f"report-{report_id}-v1/"
    assert zf.read(prefix + "images/map.png") == b"v1-map.png"
    assert zf.read(prefix + "images/concern_1_1.jpg") == b"v1-concern_1_1.jpg"


def test_export_is_audited_only_on_success(client, path, root, fake_pdf):
    report_id, _ = add_version(path, root, 7, attrs=FIXTURE_ATTRS)
    client.get(f"{REPORTS}/{report_id}/versions/1/export?format=html")
    client.get(f"{REPORTS}/{report_id}/export?format=pdf")
    client.get(f"{REPORTS}/{report_id}/versions/5/export")  # 404: not recorded

    exports = [e for e in db.list_audit_events(path, report_id=report_id)
               if e["action"] == "report.exported"]
    assert [json.loads(e["details_json"]) for e in exports] == [
        {"version": 1, "format": "zip"}, {"version": 1, "format": "pdf"},
    ]


def test_export_pdf(client, path, root, fake_pdf):
    report_id, _ = add_version(path, root, 7, attrs=FIXTURE_ATTRS)

    resp = client.get(f"{REPORTS}/{report_id}/export?format=pdf")

    assert resp.status_code == 200
    assert resp.mimetype == "application/pdf"
    assert attachment(resp) == f"report-{report_id}-v1.pdf"
    assert resp.data == b"%PDF-1.7 stub"
    (call,) = fake_pdf
    assert call["html"] == report_render.version_bundle(path, root, report_id, 1).html
    assert call["missing"] == []
    # Printed from a temp copy; the version directory is not written to.
    assert not call["path"].startswith(root)
    assert sorted(os.listdir(os.path.join(root, f"reports/{report_id}/v1"))) == ["images"]

    resp = client.get(f"{REPORTS}/{report_id}/versions/1/export?format=pdf")
    assert resp.status_code == 200 and len(fake_pdf) == 2


def test_export_pdf_inline_is_a_view_not_an_export(client, path, root, fake_pdf):
    report_id, _ = add_version(path, root, 7, attrs=FIXTURE_ATTRS)

    for url in (f"{REPORTS}/{report_id}/export?format=pdf&disposition=inline",
                f"{REPORTS}/{report_id}/versions/1/export?format=pdf&disposition=inline"):
        resp = client.get(url)
        assert resp.status_code == 200 and resp.mimetype == "application/pdf"
        assert resp.headers["Content-Disposition"].startswith("inline;")
        assert attachment(resp) == f"report-{report_id}-v1.pdf"

    assert not [e for e in db.list_audit_events(path, report_id=report_id)
                if e["action"] == "report.exported"]
    err(client.get(f"{REPORTS}/{report_id}/export?disposition=open"), 422, "validation_error")


def test_export_pdf_renderer_failure_is_503(client, path, root, monkeypatch):
    report_id, _ = add_version(path, root, 7, attrs=FIXTURE_ATTRS)

    def broken(html_path, pdf_path):
        raise RuntimeError("Executable doesn't exist")

    monkeypatch.setattr(pdf_export, "html_file_to_pdf", broken)
    body = err(client.get(f"{REPORTS}/{report_id}/export?format=pdf"), 503, "service_unavailable")
    assert "Executable doesn't exist" in body["message"]


def test_export_errors(client, path, root):
    report_id, _ = add_version(path, root, 7, attrs=FIXTURE_ATTRS)
    draft_id = seed_report(path, root, objectid=8, with_version=False)

    err(client.get(f"{REPORTS}/999/export"), 404, "not_found")
    err(client.get(f"{REPORTS}/999/versions/1/export"), 404, "not_found")
    err(client.get(f"{REPORTS}/{report_id}/versions/5/export"), 404, "not_found")
    err(client.get(f"{REPORTS}/{draft_id}/export"), 409, "conflict")
    body = err(client.get(f"{REPORTS}/{report_id}/export?format=docx"), 422, "validation_error")
    assert "format" in body["details"]["query"]
    err(client.get(f"{REPORTS}/{report_id}/export?fmt=pdf"), 422, "validation_error")


def test_export_legacy_version_without_files_is_409(client, path, root):
    add_version(path, root, 7, attrs=FIXTURE_ATTRS)
    db.save_report(path, 7, **version_data(map_image_path="generated/map.png"))  # legacy page
    report_id = db.get_report(path, 7)["report_id"]

    body = err(client.get(f"{REPORTS}/{report_id}/export"), 409, "conflict")
    assert "regenerate" in body["message"]
    # The earlier version with files still exports.
    assert unzip(client.get(f"{REPORTS}/{report_id}/versions/1/export"))


def test_export_after_worker_regeneration(client, path, root, monkeypatch):
    """End to end: queue a regeneration, run the worker, download the new version."""
    fake_services(monkeypatch)
    report_id = seed_report(path, root, objectid=11, attrs={"risk_rate": "High"},
                            with_version=False)
    assert client.post(f"{REPORTS}/{report_id}/regenerate").status_code == 202
    run(path, root)

    zf = unzip(client.get(f"{REPORTS}/{report_id}/export"))
    prefix = f"report-{report_id}-v1/"
    assert zf.read(prefix + "images/map.png") == b"MOCK-MAP-PNG-BYTES"
    assert zf.read(prefix + "images/streetview.jpg") == b"MOCK-STREETVIEW-JPG"
    html = zf.read(prefix + "index.html").decode()
    assert "ADDR 11" in html
    assert {prefix + ref for ref in referenced_images(html)} <= set(zf.namelist())


# --- Projects ----------------------------------------------------------------------------------

def add_summary(path, root, project_id, html="<html><body>summary</body></html>", job_id=None):
    """A succeeded project_summary job with its file on disk, as the worker leaves it."""
    job_id = job_id or (sql(path, "SELECT COALESCE(MAX(id), 0) + 1 FROM jobs")[0][0])
    rel = f"projects/{project_id}/summary/{job_id}"
    os.makedirs(os.path.join(root, rel))
    with open(os.path.join(root, rel, "summary.html"), "w", encoding="utf-8") as f:
        f.write(html)
    result = {"storage_path": rel, "file": "summary.html", "url": f"/files/{rel}/summary.html"}
    sql(path, "INSERT INTO jobs (id, type, project_id, status, progress_json, created_at) "
              "VALUES (?, 'project_summary', ?, 'succeeded', ?, '2026-10-01T00:00:00+00:00')",
        (job_id, project_id, json.dumps({"result": result})))
    return job_id


def test_project_export_zip(client, path, root):
    feats = [ha_feature(1, "2-1"), ha_feature(2, "2-2"), ha_feature(3, "2-1"),
             ha_feature(4, "../x y"), ha_feature(5, "2-5"), ha_feature(6, "2-6")]
    project_id = new_ec_project(client, path, features=feats)
    reports = dict(sql(path, "SELECT objectid, id FROM reports WHERE project_id = ?", (project_id,)))
    for oid in (1, 2, 3, 4):
        add_version(path, root, -oid)
    db.save_report(path, -5, **version_data())  # legacy-style version: no files
    # -6 stays a draft with no version.
    add_summary(path, root, project_id, html="<p>old</p>")
    add_summary(path, root, project_id, html="<p>latest</p>")

    resp = client.get(f"{PROJECTS}/{project_id}/export")

    assert attachment(resp) == f"project-{project_id}.zip"
    zf = unzip(resp)
    p = f"project-{project_id}/"
    manifest = json.loads(zf.read(p + "manifest.json"))
    assert manifest["project"] == {"id": project_id, "name": "Eagle Cove", "profile": "eagle_cove"}
    assert [(r["objectid"], r["folder"], r["building_id"], r["version"])
            for r in manifest["reports"]] == [
        (-1, "2-1", "2-1", 1), (-2, "2-2", "2-2", 1), (-3, f"2-1-{reports[-3]}", "2-1", 1),
        (-4, "x_y", "../x y", 1)]
    assert manifest["reports"][0]["address"] == "1 EAGLE COVE DR"
    assert [(s["objectid"], s["reason"]) for s in manifest["skipped"]] == [
        (-5, "no_files"), (-6, "no_version")]
    assert manifest["summary"] == "summary.html"
    assert zf.read(p + "summary.html") == b"<p>latest</p>"

    names = set(zf.namelist())
    for entry in manifest["reports"]:
        folder = p + entry["folder"] + "/"
        html = zf.read(folder + "index.html").decode()
        assert html == report_render.version_bundle(path, root, entry["report_id"], 1).html
        assert {folder + ref for ref in referenced_images(html)} <= names
    assert not any(n.startswith(p + "..") or "/../" in n for n in names)


def test_project_export_skips_archived_reports_and_works_without_summary(client, path, root):
    project_id = new_ec_project(client, path, oids=(1, 2))
    add_version(path, root, -1)
    report_id, _ = add_version(path, root, -2)
    assert client.delete(f"{REPORTS}/{report_id}").status_code == 200

    zf = unzip(client.get(f"{PROJECTS}/{project_id}/export"))
    manifest = json.loads(zf.read(f"project-{project_id}/manifest.json"))
    assert [r["objectid"] for r in manifest["reports"]] == [-1]
    assert manifest["skipped"] == [] and manifest["summary"] is None
    assert f"project-{project_id}/summary.html" not in zf.namelist()


def test_project_export_default_profile_folders(client, path, root):
    for oid in (21, 22):
        add_version(path, root, oid, attrs=FIXTURE_ATTRS)
    resp = client.post(PROJECTS, json={"name": "Default", "objectids": [21, 22]})
    assert resp.status_code == 201, resp.get_data(as_text=True)
    project_id = resp.get_json()["id"]

    zf = unzip(client.get(f"{PROJECTS}/{project_id}/export"))
    manifest = json.loads(zf.read(f"project-{project_id}/manifest.json"))
    assert [r["folder"] for r in manifest["reports"]] == [
        f"report-{r['report_id']}" for r in manifest["reports"]]


def test_project_export_unknown_project_404(client):
    err(client.get(f"{PROJECTS}/999/export"), 404, "not_found")


def test_download_summary_html_and_pdf(client, path, root, fake_pdf):
    project_id = new_ec_project(client, path, oids=(1,))
    add_summary(path, root, project_id, html="<p>first</p>")
    add_summary(path, root, project_id, html="<p>latest</p>")

    resp = client.get(f"{PROJECTS}/{project_id}/summary")
    assert resp.status_code == 200
    assert resp.mimetype == "text/html"
    assert attachment(resp) == f"project-{project_id}-summary.html"
    assert resp.data == b"<p>latest</p>"
    resp.close()

    resp = client.get(f"{PROJECTS}/{project_id}/summary?format=pdf")
    assert resp.status_code == 200 and resp.mimetype == "application/pdf"
    assert resp.headers["Content-Disposition"].startswith("attachment;")
    assert attachment(resp) == f"project-{project_id}-summary.pdf"
    (call,) = fake_pdf
    assert call["html"] == "<p>latest</p>"
    # The PDF goes to a temp dir; the summary directory is unchanged.
    summary_dir = os.path.dirname(call["path"])
    assert sorted(os.listdir(summary_dir)) == ["summary.html"]

    resp = client.get(f"{PROJECTS}/{project_id}/summary?format=pdf&disposition=inline")
    assert resp.status_code == 200 and resp.mimetype == "application/pdf"
    assert resp.headers["Content-Disposition"].startswith("inline;")


def test_download_summary_errors(client, path, root, monkeypatch):
    project_id = new_ec_project(client, path, oids=(1,))
    err(client.get(f"{PROJECTS}/999/summary"), 404, "not_found")
    body = err(client.get(f"{PROJECTS}/{project_id}/summary"), 404, "not_found")
    assert "no summary sheet" in body["message"]
    err(client.get(f"{PROJECTS}/{project_id}/summary?format=xml"), 422, "validation_error")

    add_summary(path, root, project_id)

    def broken(html_path, pdf_path):
        raise RuntimeError("boom")

    monkeypatch.setattr(pdf_export, "html_file_to_pdf", broken)
    err(client.get(f"{PROJECTS}/{project_id}/summary?format=pdf"), 503, "service_unavailable")


def test_summary_post_still_enqueues(client, path):
    project_id = new_ec_project(client, path, oids=(1,))
    assert client.post(f"{PROJECTS}/{project_id}/summary").status_code == 202


def test_openapi_documents_the_file_responses(client):
    spec = client.get("/api/v1/openapi.json").get_json()
    ops = {op["operationId"]: op for item in spec["paths"].values()
           for method, op in item.items() if method != "parameters"}
    assert set(ops["exportReport"]["responses"]["200"]["content"]) == {
        "application/zip", "application/pdf"}
    assert set(ops["exportReportVersion"]["responses"]["200"]["content"]) == {
        "application/zip", "application/pdf"}
    assert set(ops["exportProject"]["responses"]["200"]["content"]) == {"application/zip"}
    assert set(ops["downloadProjectSummary"]["responses"]["200"]["content"]) == {
        "text/html", "application/pdf"}


@pytest.mark.skipif(not _chromium_available(), reason="headless Chromium not installed")
def test_export_pdf_with_real_chromium(client, path, root):
    report_id, _ = add_version(path, root, 7, attrs=FIXTURE_ATTRS, files=())
    resp = client.get(f"{REPORTS}/{report_id}/export?format=pdf")
    assert resp.status_code == 200
    assert resp.data.startswith(b"%PDF")
    assert int(max(re.findall(rb"/Count (\d+)", resp.data), key=int)) > 1


# --- overrides (#89) ---------------------------------------------------------------------------

def test_edits_show_in_preview_and_exports_after_regeneration(client, path, root, fake_pdf,
                                                               monkeypatch):
    fake_services(monkeypatch)
    report_id, _ = add_version(path, root, 7, attrs=FIXTURE_ATTRS)
    resp = client.patch(f"{REPORTS}/{report_id}", json={"overrides": {
        "risk_rate": "High", "comments": "E2E-OVERRIDE-MARKER", "score_z2": 20}})
    assert resp.status_code == 200, resp.get_data(as_text=True)
    resp = client.post(f"{REPORTS}/{report_id}/regenerate")
    assert resp.status_code == 202
    assert run(path, root) == resp.get_json()["id"]

    preview = client.get(f"{REPORTS}/{report_id}/versions/2/preview/").get_data(as_text=True)
    zipped = unzip(client.get(f"{REPORTS}/{report_id}/export")).read(
        f"report-{report_id}-v2/index.html").decode()
    assert client.get(f"{REPORTS}/{report_id}/export?format=pdf").status_code == 200
    for html in (preview, zipped, fake_pdf[-1]["html"]):
        # 5 + 20 + 3 + 2 + 2: the total follows the edited score.
        assert "HAZARD RATING: 32<br>(High)" in html
        assert "E2E-OVERRIDE-MARKER" in html
    # Version 1 predates the edits.
    v1 = client.get(f"{REPORTS}/{report_id}/versions/1/preview/").get_data(as_text=True)
    assert "E2E-OVERRIDE-MARKER" not in v1 and "(Moderate)" in v1
