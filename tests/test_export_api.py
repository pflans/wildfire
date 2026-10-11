import io
import json
import os
import zipfile
from unittest.mock import patch

import pytest

import app as app_module
import config
import db
import pdf_export
from test_app import _full_attrs, _sync_display_record

OBJECTID = app_module.DISPLAY_OBJECTID


@pytest.fixture
def client(tmp_path, monkeypatch):
    db_path = str(tmp_path / "app_test.db")
    monkeypatch.setattr(config, "DATABASE", db_path)
    monkeypatch.setattr(app_module, "GENERATED_DIR", str(tmp_path / "generated"))
    monkeypatch.setattr(app_module, "EXPORT_DIR", str(tmp_path / "export"))
    db.init_db(db_path)
    return app_module.app.test_client()


def _generate_report(client, map_bytes=b"fake-map-bytes", acres=0.56):
    with patch("app.geometry") as mock_geometry, patch("app.mapping") as mock_mapping, \
            patch("app.elevation") as mock_elevation, patch("app.streetview") as mock_streetview, \
            patch("app.arcgis_public") as mock_arcgis_public:
        parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
        mock_geometry.find_containing_feature.return_value = parcel
        mock_geometry.find_largest_feature_within.return_value = None
        mock_geometry.acres.return_value = acres
        mock_mapping.fetch_static_map_image.return_value = map_bytes
        mock_elevation.render_elevation_image.return_value = b"fake-elevation-bytes"
        mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
        mock_arcgis_public.point_intersects_layer.return_value = True
        resp = client.post("/generate-report")
    assert resp.status_code == 302


def _zip_names(resp):
    return set(zipfile.ZipFile(io.BytesIO(resp.data)).namelist())


def _zip_read(resp, name):
    return zipfile.ZipFile(io.BytesIO(resp.data)).read(name)


def _write_batch(name, building_ids, summary=True):
    for building_id in building_ids:
        report_dir = os.path.join(app_module.EXPORT_DIR, name, building_id)
        os.makedirs(os.path.join(report_dir, "images"))
        with open(os.path.join(report_dir, "index.html"), "w") as f:
            f.write(f"<p>report {building_id}</p>")
        with open(os.path.join(report_dir, "images", "map.png"), "wb") as f:
            f.write(b"map " + building_id.encode())
    if summary:
        with open(os.path.join(app_module.EXPORT_DIR, f"{name}_summary.html"), "w") as f:
            f.write("<p>summary sheet</p>")


# --- report versions ---

def test_generate_report_records_a_version_per_generation(client):
    _sync_display_record()

    _generate_report(client)
    _generate_report(client)

    versions = db.list_report_versions(config.DATABASE, OBJECTID)
    assert [row["version"] for row in versions] == [1, 2]


def test_report_version_keeps_its_own_images_and_record(client):
    _sync_display_record(_full_attrs(UTAddPtID="PARK CITY | OLD ADDRESS"))
    _generate_report(client, map_bytes=b"first-map")
    _sync_display_record(_full_attrs(UTAddPtID="PARK CITY | NEW ADDRESS"))
    _generate_report(client, map_bytes=b"second-map")

    row = db.get_report_version(config.DATABASE, OBJECTID, 1)
    report = json.loads(row["report_json"])
    assert report["map_image_path"] == f"generated/versions/{OBJECTID}/1/map.png"
    with open(os.path.join(app_module.GENERATED_DIR, "versions", str(OBJECTID), "1", "map.png"), "rb") as f:
        assert f.read() == b"first-map"
    assert "OLD ADDRESS" in json.loads(row["attributes"])["UTAddPtID"]


def test_versions_endpoint_lists_versions_with_download_urls(client):
    _sync_display_record()
    _generate_report(client)
    _generate_report(client)

    resp = client.get(f"/api/reports/{OBJECTID}/versions")

    assert resp.status_code == 200
    body = resp.get_json()
    assert body["objectid"] == OBJECTID
    assert [v["version"] for v in body["versions"]] == [1, 2]
    assert body["versions"][0]["html_url"] == f"/api/reports/{OBJECTID}/export?version=1&format=html"
    assert body["versions"][0]["pdf_url"] == f"/api/reports/{OBJECTID}/export?version=1&format=pdf"


def test_versions_endpoint_empty_when_never_generated(client):
    resp = client.get(f"/api/reports/{OBJECTID}/versions")

    assert resp.status_code == 200
    assert resp.get_json()["versions"] == []


# --- single report export ---

def test_export_latest_report_as_html_zip(client):
    _sync_display_record()
    _generate_report(client)

    resp = client.get(f"/api/reports/{OBJECTID}/export?format=html")

    assert resp.status_code == 200
    assert resp.mimetype == "application/zip"
    assert f'filename=report-{OBJECTID}.zip' in resp.headers["Content-Disposition"]
    names = _zip_names(resp)
    assert f"report-{OBJECTID}/index.html" in names
    assert f"report-{OBJECTID}/images/map.png" in names
    assert f"report-{OBJECTID}/images/wildwood_logo.png" in names
    html = _zip_read(resp, f"report-{OBJECTID}/index.html").decode()
    assert "205 LOWER EVERGREEN DR" in html
    assert 'src="images/map.png"' in html
    assert "/static/" not in html
    assert "Sync Now" not in html


def test_export_defaults_to_html(client):
    _sync_display_record()
    _generate_report(client)

    resp = client.get(f"/api/reports/{OBJECTID}/export")

    assert resp.status_code == 200
    assert resp.mimetype == "application/zip"


def test_export_html_zip_matches_export_report_html(client):
    _sync_display_record()
    _generate_report(client)
    client.post("/export-report")

    resp = client.get(f"/api/reports/{OBJECTID}/export?format=html")

    with open(os.path.join(app_module.EXPORT_DIR, "index.html"), encoding="utf-8") as f:
        assert _zip_read(resp, f"report-{OBJECTID}/index.html").decode() == f.read()


def test_export_does_not_touch_export_dir(client):
    _sync_display_record()
    _generate_report(client)

    client.get(f"/api/reports/{OBJECTID}/export?format=html")

    assert not os.path.exists(os.path.join(app_module.EXPORT_DIR, "index.html"))


def test_export_specific_version_uses_that_versions_data_and_images(client):
    _sync_display_record()
    _generate_report(client, map_bytes=b"first-map", acres=1.11)
    _generate_report(client, map_bytes=b"second-map", acres=2.22)

    resp = client.get(f"/api/reports/{OBJECTID}/export?format=html&version=1")

    assert resp.status_code == 200
    assert f'filename=report-{OBJECTID}-v1.zip' in resp.headers["Content-Disposition"]
    assert _zip_read(resp, f"report-{OBJECTID}-v1/images/map.png") == b"first-map"
    html = _zip_read(resp, f"report-{OBJECTID}-v1/index.html").decode()
    assert "1.11" in html
    assert "2.22" not in html


def test_export_pdf_renders_the_bundle(client):
    _sync_display_record()
    _generate_report(client)
    rendered = {}

    def fake_render(html_path):
        rendered["html"] = open(html_path, encoding="utf-8").read()
        rendered["has_map"] = os.path.exists(os.path.join(os.path.dirname(html_path), "images", "map.png"))
        return b"%PDF-fake"

    with patch("app.pdf_export.render_pdf", side_effect=fake_render):
        resp = client.get(f"/api/reports/{OBJECTID}/export?format=pdf")

    assert resp.status_code == 200
    assert resp.mimetype == "application/pdf"
    assert resp.data == b"%PDF-fake"
    assert f'filename=report-{OBJECTID}.pdf' in resp.headers["Content-Disposition"]
    assert "205 LOWER EVERGREEN DR" in rendered["html"]
    assert rendered["has_map"]


def test_export_pdf_returns_503_when_renderer_unavailable(client):
    _sync_display_record()
    _generate_report(client)

    with patch("app.pdf_export.render_pdf", side_effect=pdf_export.PdfRenderError("no chromium")):
        resp = client.get(f"/api/reports/{OBJECTID}/export?format=pdf")

    assert resp.status_code == 503
    assert "no chromium" in resp.get_json()["error"]


def test_export_without_report_returns_404(client):
    _sync_display_record()

    resp = client.get(f"/api/reports/{OBJECTID}/export")

    assert resp.status_code == 404
    assert "No report generated" in resp.get_json()["error"]


def test_export_missing_version_returns_404(client):
    _sync_display_record()
    _generate_report(client)

    resp = client.get(f"/api/reports/{OBJECTID}/export?version=9")

    assert resp.status_code == 404


@pytest.mark.parametrize("query", ["format=docx", "version=abc", "version=-1"])
def test_export_rejects_bad_params(client, query):
    _sync_display_record()
    _generate_report(client)

    resp = client.get(f"/api/reports/{OBJECTID}/export?{query}")

    assert resp.status_code == 400
    assert "error" in resp.get_json()


def test_index_shows_download_links_when_report_exists(client):
    _sync_display_record()
    _generate_report(client)

    resp = client.get("/")

    assert f'href="/api/reports/{OBJECTID}/export?format=html"'.encode() in resp.data
    assert f'href="/api/reports/{OBJECTID}/export?format=pdf"'.encode() in resp.data


def test_index_hides_download_links_without_report(client):
    _sync_display_record()

    resp = client.get("/")

    assert b"Download PDF" not in resp.data


# --- batches ---

def test_batches_lists_report_folders_and_summaries(client):
    _write_batch("eagle_cove", ["1-2", "1-1"])
    _write_batch("reports_only", ["A"], summary=False)
    os.makedirs(os.path.join(app_module.EXPORT_DIR, "images"))

    resp = client.get("/api/batches")

    assert resp.status_code == 200
    assert resp.get_json()["batches"] == [
        {
            "name": "eagle_cove", "report_count": 2, "has_summary": True,
            "export_url": "/api/batches/eagle_cove/export",
            "summary_url": "/api/batches/eagle_cove/summary",
        },
        {
            "name": "reports_only", "report_count": 1, "has_summary": False,
            "export_url": "/api/batches/reports_only/export",
            "summary_url": None,
        },
    ]


def test_batch_export_zips_every_report_and_the_summary(client):
    _write_batch("eagle_cove", ["1-1", "2-3"])

    resp = client.get("/api/batches/eagle_cove/export")

    assert resp.status_code == 200
    assert resp.mimetype == "application/zip"
    assert "filename=eagle_cove.zip" in resp.headers["Content-Disposition"]
    assert _zip_names(resp) == {
        "eagle_cove/1-1/index.html", "eagle_cove/1-1/images/map.png",
        "eagle_cove/2-3/index.html", "eagle_cove/2-3/images/map.png",
        "eagle_cove/eagle_cove_summary.html",
    }
    assert _zip_read(resp, "eagle_cove/2-3/images/map.png") == b"map 2-3"


def test_batch_export_unknown_batch_returns_404(client):
    resp = client.get("/api/batches/nope/export")

    assert resp.status_code == 404


def test_batch_export_rejects_path_traversal(client):
    resp = client.get("/api/batches/..%2F..%2Fetc/export")

    assert resp.status_code in (400, 404)


def test_batch_summary_downloads_html(client):
    _write_batch("eagle_cove", ["1-1"])

    resp = client.get("/api/batches/eagle_cove/summary")

    assert resp.status_code == 200
    assert resp.mimetype == "text/html"
    assert "filename=eagle_cove_summary.html" in resp.headers["Content-Disposition"]
    assert resp.data == b"<p>summary sheet</p>"


def test_batch_summary_downloads_pdf(client):
    _write_batch("eagle_cove", ["1-1"])

    with patch("app.pdf_export.render_pdf", return_value=b"%PDF-summary") as render:
        resp = client.get("/api/batches/eagle_cove/summary?format=pdf")

    assert resp.status_code == 200
    assert resp.mimetype == "application/pdf"
    assert resp.data == b"%PDF-summary"
    assert render.call_args[0][0].endswith("eagle_cove_summary.html")


def test_batch_summary_missing_returns_404(client):
    _write_batch("eagle_cove", ["1-1"], summary=False)

    resp = client.get("/api/batches/eagle_cove/summary")

    assert resp.status_code == 404


def test_batch_summary_rejects_bad_format(client):
    _write_batch("eagle_cove", ["1-1"])

    resp = client.get("/api/batches/eagle_cove/summary?format=docx")

    assert resp.status_code == 400
