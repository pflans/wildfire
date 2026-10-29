"""The project_summary job (#10): parity with the live-layer sheet of
scripts/generate_eagle_cove_summary, storage layout,
snapshot semantics, errors and import hygiene."""
import json
import os
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import config
import db
import summary_sheet
from arcgis_public import ImageryFetchError
from projects_support import (  # noqa: F401  (fixtures)
    HA_LAYER_URL, api_app, project_reports, client, fakes, ha_feature, ha_response, job_result,
    job_row, new_ec_project, path, root, run_until_idle, seed_ec_features, storage_dir, wildwood,
)
from jobs_support import run, sql, staging_dirs, versions

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROJECTS = "/api/v1/projects"


def make_services(ha_features, failing_related=(1,)):
    """Fakes for summary_sheet's services (the script calls summary_sheet too)."""
    related_urls = [url for _, url in config.EAGLE_COVE_RELATED_LAYERS]

    def fetch_all_features(token, url, **kw):
        if url == HA_LAYER_URL:
            return ha_response(ha_features)
        index = related_urls.index(url)
        if index in failing_related:
            raise RuntimeError("related layer down")
        # layer 0: two entries for 2-1, one for 1-3; other layers: one for 2-2
        buildings = ["2-1", "2-1", "1-3", " "] if index == 0 else ["2-2"]
        return {"features": [{"attributes": {"BuildingID": b}} for b in buildings]}

    def find_feature_by_property(path_, key, value):
        assert key == "PARCEL_ID"
        return None if value == "NOPARCEL" else {"geometry": {"parcel": value}}

    def find_nearest_feature_within(parcel_geom, lat, lon, path_):
        if parcel_geom["parcel"] == "NOFOOTPRINT":
            return None
        return {"geometry": {"building": parcel_geom["parcel"], "at": [lat, lon]}}

    def bbox_with_padding(geom, pad_m=0):
        return (json.dumps(geom, sort_keys=True), pad_m)

    def fetch_world_imagery_crop(url, bbox, size=None):
        if "IMGFAIL" in bbox[0]:
            raise ImageryFetchError("imagery down", status_code=500)
        return b"PNG:" + repr((bbox, size)).encode()

    return SimpleNamespace(
        geometry=SimpleNamespace(
            find_feature_by_property=find_feature_by_property,
            find_containing_feature=lambda lat, lon, p: None,
            find_nearest_feature=lambda lat, lon, p: None,
            find_nearest_feature_within=find_nearest_feature_within,
            bbox_with_padding=bbox_with_padding),
        arcgis_public=SimpleNamespace(fetch_world_imagery_crop=fetch_world_imagery_crop),
        arcgis_client=SimpleNamespace(
            get_access_token=lambda cid, secret: "tok", fetch_all_features=fetch_all_features),
    )


def install(monkeypatch, module, svc):
    for name in ("geometry", "arcgis_public", "arcgis_client"):
        monkeypatch.setattr(module, name, getattr(svc, name))


def parity_features():
    return [
        ha_feature(1, "2-23", risk_rate=0),
        ha_feature(2, "1-3", risk_rate="High"),
        ha_feature(3, "2-2", parcel_id="NOPARCEL", risk_rate="Low"),
        ha_feature(4, "2-1", parcel_id="IMGFAIL-1", risk_rate=None),
        ha_feature(5, "2-10", parcel_id="NOFOOTPRINT", risk_rate="Moderate"),
        ha_feature(6, "weird", risk_rate="Low"),
    ]


def enqueue_summary(client, project_id):
    resp = client.post(f"{PROJECTS}/{project_id}/summary")
    assert resp.status_code == 202, resp.get_data(as_text=True)
    return resp.get_json()["id"]


def run_summary(client, path, root, project_id):
    jid = enqueue_summary(client, project_id)
    assert run(path, root) == jid
    return jid


def summary_file(root, project_id, jid):
    return os.path.join(root, "projects", str(project_id), "summary", str(jid), "summary.html")


# --- parity with the live-layer sheet ---------------------------------------------------------------------

def test_summary_html_is_byte_identical_to_script_output(
        client, path, root, tmp_path, monkeypatch, wildwood):
    import scripts.generate_eagle_cove_summary as script

    features = parity_features()
    svc = make_services(features)
    install(monkeypatch, summary_sheet, svc)
    monkeypatch.setattr("time.sleep", lambda s: None)

    expected_path = str(tmp_path / "script.html")
    script.generate_summary(output_path=expected_path)

    project_id = new_ec_project(client, path, features=features)
    jid = run_summary(client, path, root, project_id)
    assert job_row(path, jid)["status"] == "succeeded", job_row(path, jid)["error"]

    actual = open(summary_file(root, project_id, jid), "rb").read()
    expected = open(expected_path, "rb").read()
    assert actual == expected

    html = actual.decode("utf-8")
    # row order is numeric by (phase, unit), malformed ids last
    positions = [html.index(f">{b}<") for b in ("1-3", "2-1", "2-2", "2-10", "2-23", "weird")]
    assert positions == sorted(positions)
    assert "Nov 14, 2023" in html                      # formatted assess_date
    assert "<td>0</td>" in html                        # risk rate 0 shown as 0, not a dash
    assert "No parcel found" in html and "Imagery unavailable" in html
    assert "—" in html                                 # failed related layer and null risk rate
    assert "data:image/png;base64," in html
    result = job_result(path, jid)
    assert result["rows"] == 6 and result["thumbnails_missing"] == 2


# --- storage layout ------------------------------------------------------------------------------

@pytest.fixture
def world(monkeypatch, fakes):
    """A project of 3 Eagle Cove drafts with the summary services faked."""
    svc = make_services([ha_feature(i, f"2-{i}") for i in (1, 2, 3)])
    install(monkeypatch, summary_sheet, svc)
    return svc


def test_summary_written_to_immutable_job_directory_and_served(client, path, root, world):
    project_id = new_ec_project(client, path)
    jid = run_summary(client, path, root, project_id)
    job = client.get(f"/api/v1/jobs/{jid}").get_json()
    assert job["status"] == "succeeded"
    result = job["result"]
    rel = f"projects/{project_id}/summary/{jid}"
    assert result["storage_path"] == rel and result["file"] == "summary.html"
    assert result["url"] == f"/files/{rel}/summary.html"
    assert result["rows"] == 3 and result["pending"] == 3
    file_bytes = open(summary_file(root, project_id, jid), "rb").read()
    resp = client.get(result["url"])
    assert resp.status_code == 200 and resp.get_data() == file_bytes
    assert client.get(f"{PROJECTS}/{project_id}").get_json()["summary_url"] == result["url"]
    assert staging_dirs(root) == []
    assert [e["action"] for e in db.list_audit_events(path, project_id=project_id)
            if e["action"] == "project.summary_generated"] == ["project.summary_generated"]


def test_second_summary_writes_a_new_directory_and_leaves_first_unchanged(
        client, path, root, world):
    project_id = new_ec_project(client, path)
    first = run_summary(client, path, root, project_id)
    first_bytes = open(summary_file(root, project_id, first), "rb").read()
    seed_ec_features(path, [ha_feature(1, "9-9")])
    second = run_summary(client, path, root, project_id)
    assert second != first
    assert open(summary_file(root, project_id, first), "rb").read() == first_bytes
    second_bytes = open(summary_file(root, project_id, second), "rb").read()
    assert second_bytes != first_bytes and b"9-9" in second_bytes
    assert client.get(f"{PROJECTS}/{project_id}").get_json()["summary_url"].endswith(
        f"/{second}/summary.html")
    assert staging_dirs(root) == []


def test_failed_attempt_leaves_no_staging_directory_or_output(
        client, path, root, world, monkeypatch):
    project_id = new_ec_project(client, path)
    monkeypatch.setattr(summary_sheet, "_build_row",
                        lambda *a: (_ for _ in ()).throw(RuntimeError("boom")))
    jid = enqueue_summary(client, project_id)
    run_until_idle(path, root)
    job = job_row(path, jid)
    assert job["status"] == "failed" and "boom" in job["error"]
    assert staging_dirs(root) == []
    assert not os.path.exists(os.path.join(root, "projects", str(project_id), "summary"))
    assert client.get(f"{PROJECTS}/{project_id}").get_json()["summary_url"] is None


def test_summary_without_wildwood_credentials_fails_with_related_error(
        client, path, root, world, monkeypatch):
    project_id = new_ec_project(client, path)
    monkeypatch.setattr(config, "ARCGIS_CLIENT_ID", None)
    jid = enqueue_summary(client, project_id)
    run_until_idle(path, root)
    job = job_row(path, jid)
    assert job["status"] == "failed" and job["attempts"] == 1
    assert job["error"].startswith("related: ")
    assert staging_dirs(root) == []


def test_progress_stages_are_related_rows_render_done(client, path, root, world, monkeypatch):
    project_id = new_ec_project(client, path)
    stages = []
    real = db.heartbeat_job

    def spy(db_path, job_id, worker_id, progress=None):
        if progress:
            stages.append(progress["stage"])
        return real(db_path, job_id, worker_id, progress=progress)

    monkeypatch.setattr(db, "heartbeat_job", spy)
    jid = run_summary(client, path, root, project_id)
    seen = list(dict.fromkeys(stages))
    assert seen == ["related", "rows", "render"]
    final = client.get(f"/api/v1/jobs/{jid}").get_json()["progress"]
    assert final["stage"] == "done"
    assert stages.count("rows") == 4  # 0/3 then one per row


# --- row source semantics ---------------------------------------------------------------------------

def test_rows_use_version_snapshot_else_live_attrs_and_count_pending(
        client, path, root, world, fakes):
    project_id = new_ec_project(client, path)
    r = project_reports(path, project_id)
    jid = client.post(f"/api/v1/reports/{r[0]['id']}/regenerate").get_json()["id"]
    assert run(path, root) == jid and job_row(path, jid)["status"] == "succeeded"
    # attributes change in the layer after report 1 was generated
    seed_ec_features(path, [ha_feature(1, "CHANGED-1"), ha_feature(2, "CHANGED-2")])

    sid = run_summary(client, path, root, project_id)
    html = open(summary_file(root, project_id, sid), encoding="utf-8").read()
    assert ">2-1<" in html and "CHANGED-1" not in html     # snapshot, not the changed feature
    assert ">CHANGED-2<" in html and ">2-2<" not in html   # no version: live attributes
    assert job_result(path, sid)["pending"] == 2


def test_archived_reports_are_excluded(client, path, root, world):
    project_id = new_ec_project(client, path)
    db.archive_report(path, project_reports(path, project_id)[1]["id"])
    sid = run_summary(client, path, root, project_id)
    html = open(summary_file(root, project_id, sid), encoding="utf-8").read()
    assert ">2-1<" in html and ">2-3<" in html and ">2-2<" not in html
    assert job_result(path, sid)["rows"] == 2


def test_overrides_apply_from_the_next_version(client, path, root, world, fakes):
    project_id = new_ec_project(client, path)
    rid = project_reports(path, project_id)[0]["id"]
    resp = client.patch(f"/api/v1/reports/{rid}", json={"overrides": {"risk_rate": "OVERRIDDEN"}})
    assert resp.status_code == 200, resp.get_data(as_text=True)
    # Saved but not regenerated: the sheet shows what the report shows, the source value.
    sid = run_summary(client, path, root, project_id)
    assert b"OVERRIDDEN" not in open(summary_file(root, project_id, sid), "rb").read()

    jid = client.post(f"/api/v1/reports/{rid}/regenerate").get_json()["id"]
    assert run(path, root) == jid and job_row(path, jid)["status"] == "succeeded"
    sid = run_summary(client, path, root, project_id)
    html = open(summary_file(root, project_id, sid), encoding="utf-8").read()
    assert html.count(">OVERRIDDEN<") == 1


def test_html_in_attributes_is_escaped(client, path, root, world):
    project_id = new_ec_project(client, path, features=[
        ha_feature(1, "2-1", assessor="<script>alert(1)</script>")])
    sid = run_summary(client, path, root, project_id)
    html = open(summary_file(root, project_id, sid), encoding="utf-8").read()
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


# --- import hygiene ------------------------------------------------------------------------------------

@pytest.mark.parametrize("module", ["summary_sheet", "generation", "worker"])
def test_module_does_not_import_app(module):
    env = {**os.environ, "ARCGIS_FEATURE_LAYER_URL": "https://example.com/FeatureServer/0"}
    code = f"import sys, {module}; sys.exit(1 if 'app' in sys.modules else 0)"
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                          cwd=REPO, env=env)
    assert proc.returncode == 0, proc.stdout + proc.stderr
