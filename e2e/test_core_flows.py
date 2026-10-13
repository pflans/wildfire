"""Core flows of the report management app in a real browser: list, edit, regenerate, export.

Each test drives the built frontend against Flask and the worker (see conftest.py). They share
one seeded database, so a test sets up what it needs instead of relying on another test.
"""
import io
import re
import zipfile

import pytest
from playwright.sync_api import expect

from conftest import DEMO_REPORTS, E2E_ADDRESS

RISK_LABEL = "Overall Ignition Vulnerability Rating"


@pytest.fixture
def report_id(stack):
    return stack["report_id"]


@pytest.fixture
def generated(api, report_id):
    """The e2e report with at least one generated version; returns the current version."""
    report = api.get(f"/reports/{report_id}")
    if report["current_version"] is None:
        job = api.wait_for_job(api.post(f"/reports/{report_id}/regenerate")["id"])
        assert job["status"] == "succeeded", job
        report = api.get(f"/reports/{report_id}")
    return report["current_version"]


def test_list_shows_seeded_reports_and_searches(page, api, report_id):
    page.goto("/reports")
    expect(page.get_by_role("heading", name="Reports", exact=True)).to_be_visible()
    # Archived reports are hidden by default; the totals row counts the rest.
    total = api.get("/reports/counts")["total"]
    assert 0 < total <= DEMO_REPORTS + 1
    expect(page.locator("tr.totals")).to_contain_text(f"{total} reports")

    search = page.get_by_role("searchbox", name="Search reports")
    search.fill("E2E Test")
    search.press("Enter")
    expect(page).to_have_url(re.compile(r"/reports\?.*q=E2E"))
    expect(page.locator("tr.totals")).to_contain_text("1 report")
    page.get_by_role("link", name=E2E_ADDRESS).click()

    expect(page).to_have_url(re.compile(rf"/reports/{report_id}$"))
    expect(page.get_by_role("heading", name=E2E_ADDRESS)).to_be_visible()


def test_edit_saves_an_override(page, api, report_id):
    page.goto(f"/reports/{report_id}/edit")
    field = page.get_by_role("textbox", name=RISK_LABEL)
    expect(field).to_have_value("Moderate")
    field.fill("High")
    expect(page.get_by_text("1 unsaved change")).to_be_visible()
    page.get_by_role("button", name="Save", exact=True).click()

    expect(page.get_by_role("status")).to_contain_text("Saved. Regenerate to update the report.")
    expect(page.get_by_text("No unsaved changes")).to_be_visible()
    expect(page.get_by_role("button", name=f"Reset {RISK_LABEL} to source")).to_be_visible()

    report = api.get(f"/reports/{report_id}")
    assert report["fields"]["risk_rate"]["value"] == "High"
    assert report["fields"]["risk_rate"]["source"] == "Moderate"

    # The edit survives a reload.
    page.reload()
    expect(page.get_by_role("textbox", name=RISK_LABEL)).to_have_value("High")


def test_regenerate_creates_a_version_with_a_preview(page, api, report_id):
    before = api.get(f"/reports/{report_id}")["version_count"]
    page.goto(f"/reports/{report_id}")
    page.get_by_role("button", name="Regenerate").click()
    dialog = page.get_by_role("dialog", name="Regenerate this report?")
    expect(dialog.get_by_role("checkbox")).not_to_be_checked()
    dialog.get_by_role("button", name="Regenerate").click()

    expect(page.get_by_text(f"Version {before + 1} generated.")).to_be_visible(timeout=60_000)
    report = api.get(f"/reports/{report_id}")
    assert report["status"] == "ready"
    assert report["current_version"] == before + 1

    # The preview frames the stored version's report page.
    preview = page.frame_locator(f'iframe[title="Report preview, version {before + 1}"]')
    expect(preview.get_by_text(E2E_ADDRESS).first).to_be_visible()
    expect(preview.locator("img").first).to_be_visible()


def test_export_downloads_pdf_and_html_zip(page, report_id, generated):
    page.goto(f"/reports/{report_id}")
    export = page.get_by_role("button", name="Export")

    export.click()
    with page.expect_download() as info:
        page.get_by_role("menuitem", name="Download PDF").click()
    download = info.value
    assert download.suggested_filename == f"report-{report_id}-v{generated}.pdf"
    with open(download.path(), "rb") as f:
        assert f.read(5) == b"%PDF-"

    export.click()
    with page.expect_download() as info:
        page.get_by_role("menuitem", name="HTML zip").click()
    download = info.value
    assert download.suggested_filename == f"report-{report_id}-v{generated}.zip"
    with open(download.path(), "rb") as f:
        names = zipfile.ZipFile(io.BytesIO(f.read())).namelist()
    folder = f"report-{report_id}-v{generated}"
    assert f"{folder}/index.html" in names
    assert f"{folder}/images/map.png" in names
