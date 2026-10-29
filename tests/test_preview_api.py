"""Report preview (#16): a version's export bundle served over HTTP, so the preview in the
app is the same page as the HTML and PDF exports."""
import report_render
from projects_support import (  # noqa: F401  (fixtures)
    api_app, client, err, path, root, storage_dir,
)
from jobs_support import sql
from scripts.generate_fixture_report import ATTRIBUTES as FIXTURE_ATTRS
from test_export_api import ASSETS, add_version, referenced_images

REPORTS = "/api/v1/reports"


def preview_url(report_id, version):
    return f"{REPORTS}/{report_id}/versions/{version}/preview/"


def test_preview_is_the_export_bundle_html(client, path, root):
    add_version(path, root, 7, attrs=FIXTURE_ATTRS)
    report_id, _ = add_version(path, root, 7, files=("map.png",), streetview_status="ZERO_RESULTS",
                               streetview_image_path=None, locations_of_concern_json=None)

    resp = client.get(preview_url(report_id, 2))

    assert resp.status_code == 200
    assert resp.mimetype == "text/html"
    assert resp.headers["Cache-Control"] == "no-cache"
    html = resp.get_data(as_text=True)
    assert "1234 FIXTURE RIDGE RD" in html
    assert html == report_render.version_bundle(path, root, report_id, 2).html


def test_preview_serves_every_image_the_page_references(client, path, root):
    report_id, n = add_version(path, root, 7, attrs=FIXTURE_ATTRS)
    html = client.get(preview_url(report_id, n)).get_data(as_text=True)
    refs = referenced_images(html)
    assert "images/map.png" in refs and ASSETS & refs

    for ref in refs:
        resp = client.get(preview_url(report_id, n) + ref)
        assert resp.status_code == 200, ref
        if ref == "images/map.png":
            assert resp.data == b"v1-map.png"


def test_preview_serves_the_files_of_the_version_asked_for(client, path, root):
    report_id, _ = add_version(path, root, 7, attrs=FIXTURE_ATTRS)
    add_version(path, root, 7)

    assert client.get(preview_url(report_id, 1) + "images/map.png").data == b"v1-map.png"
    assert client.get(preview_url(report_id, 2) + "images/map.png").data == b"v2-map.png"


def test_preview_file_outside_the_bundle_is_404(client, path, root):
    report_id, n = add_version(path, root, 7, attrs=FIXTURE_ATTRS)
    base = preview_url(report_id, n)

    assert client.get(base + "images/nope.png").status_code == 404
    assert client.get(base + "images/..%2Findex.html").status_code == 404
    assert client.get(base + "images/../../v1/images/map.png").status_code == 404


def test_preview_unknown_report_or_version_is_404(client, path, root):
    report_id, n = add_version(path, root, 7, attrs=FIXTURE_ATTRS)

    err(client.get(preview_url(999, 1)), 404, "not_found")
    err(client.get(preview_url(report_id, n + 1)), 404, "not_found")
    err(client.get(preview_url(report_id, n + 1) + "images/map.png"), 404, "not_found")


def test_preview_of_a_legacy_version_is_409(client, path, root):
    report_id, n = add_version(path, root, 7, attrs=FIXTURE_ATTRS)
    sql(path, "UPDATE report_versions SET storage_path = NULL WHERE report_id = ?", (report_id,))

    body = err(client.get(preview_url(report_id, n)), 409, "conflict")

    assert "regenerate" in body["message"]
    err(client.get(preview_url(report_id, n) + "images/map.png"), 409, "conflict")


def test_preview_without_trailing_slash_redirects(client, path, root):
    report_id, n = add_version(path, root, 7, attrs=FIXTURE_ATTRS)

    resp = client.get(preview_url(report_id, n).rstrip("/"))

    # Relative images/... URLs need the trailing slash, so Flask redirects to it.
    assert resp.status_code == 308
    assert resp.headers["Location"].endswith(preview_url(report_id, n))
