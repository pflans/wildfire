"""Acceptance (#10): the whole Eagle Cove flow through the HTTP API and worker.run_once, with all
network calls mocked and no import of scripts.*; plus the compatibility criteria."""
import ast
import os
import shutil
import subprocess

import pytest
import requests

import db
import summary_sheet
from batches_support import (  # noqa: F401  (fixtures)
    api_app, client, fakes, ha_feature, ha_response, job_result, job_row, path, post_batch, root,
    run_until_idle, seed_default_feature, storage_dir, wildwood,
)
from jobs_support import run, sql, staging_dirs, versions
from test_summary_sheet import install, make_services

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BATCHES = "/api/v1/batches"


def test_this_module_does_not_import_scripts():
    tree = ast.parse(open(__file__).read())
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add((node.module or "").split(".")[0])
    assert "scripts" not in imported


def test_full_eagle_cove_flow_through_api_and_worker(
        client, path, root, fakes, monkeypatch):
    # A default-layer property whose objectid collides with HA OBJECTID 2.
    seed_default_feature(path, 2, risk_rate="DEFAULT-LAYER")
    default_rid = db.create_report(path, 2)
    default_feature = [tuple(r) for r in sql(path, "SELECT * FROM features WHERE objectid=2")]

    ha = [ha_feature(i, f"2-{i}", risk_rate="High") for i in (1, 2, 3, 4)]
    fakes.arcgis_client.fetch_all_features.return_value = ha_response(ha)
    install(monkeypatch, summary_sheet, make_services(ha))

    # transient-then-permanent failure for the property with ParcelID PARCEL-3
    calls = {"PARCEL-3": 0, "retry_phase": False}

    def find_parcel(_path, _key, value):
        if value == "PARCEL-3" and not calls["retry_phase"]:
            calls[value] += 1
            if calls[value] == 1:
                raise requests.ConnectionError("transient")
            raise RuntimeError("permanent failure")
        return {"geometry": {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}}

    fakes.geometry.find_feature_by_property.side_effect = find_parcel

    # 1. create from source; sync
    resp = post_batch(client, name="Eagle Cove", source="eagle_cove_ha")
    assert resp.status_code == 201
    batch_id = resp.get_json()["id"]
    sync_id = resp.get_json()["active_job"]["id"]
    assert run(path, root) == sync_id
    sync = client.get(f"/api/v1/jobs/{sync_id}").get_json()
    assert sync["status"] == "succeeded" and sync["result"]["created"] == 4
    batch = client.get(f"{BATCHES}/{batch_id}").get_json()
    assert batch["counts"]["draft"] == 4 and batch["active_job"] is None

    # 2. bulk regenerate; one report fails (transient, then permanent)
    body = client.post(f"{BATCHES}/{batch_id}/regenerate", json={}).get_json()
    assert len(body["enqueued"]) == 4 and body["skipped"] == []
    run_until_idle(path, root)
    progress = client.get(f"{BATCHES}/{batch_id}/progress").get_json()
    assert progress["done"] is True
    assert progress["counts"]["ready"] == 3 and progress["counts"]["failed"] == 1
    (failure,) = progress["failures"]
    assert failure["building_id"] == "2-3" and "permanent failure" in failure["error"]
    failed_job = client.get(f"/api/v1/jobs/{failure['job_id']}").get_json()
    assert failed_job["attempts"] == 2  # one transient retry, then the permanent failure

    # 3. retry only the failed report
    calls["retry_phase"] = True
    retry = client.post(f"{BATCHES}/{batch_id}/retry-failed").get_json()
    assert [e["report_id"] for e in retry["enqueued"]] == [failure["report_id"]]
    run_until_idle(path, root)
    progress = client.get(f"{BATCHES}/{batch_id}/progress").get_json()
    assert progress["counts"]["ready"] == 4 and progress["counts"]["failed"] == 0
    assert progress["done"] is True and progress["failures"] == []

    reports = sql(path, "SELECT id, objectid, status FROM reports WHERE batch_id=? ORDER BY id",
                  (batch_id,))
    assert len(reports) == 4 and all(r["status"] == "ready" and r["objectid"] < 0 for r in reports)
    for r in reports:
        (v,) = versions(path, r["id"])
        assert v["storage_path"] == f"reports/{r['id']}/v1"
        assert os.path.isfile(os.path.join(root, v["storage_path"], "images", "map.png"))

    # the colliding default report and feature were never touched
    assert [tuple(r) for r in sql(path, "SELECT * FROM features WHERE objectid=2")] == default_feature
    assert sql(path, "SELECT status, batch_id FROM reports WHERE id=?", (default_rid,))[0][:] == (
        "draft", None)

    # 4. summary sheet; download through /files
    resp = client.post(f"{BATCHES}/{batch_id}/summary")
    assert resp.status_code == 202
    summary_id = resp.get_json()["id"]
    assert run(path, root) == summary_id
    summary = client.get(f"/api/v1/jobs/{summary_id}").get_json()
    assert summary["status"] == "succeeded" and summary["result"]["rows"] == 4
    assert summary["result"]["pending"] == 0
    page = client.get(summary["result"]["url"])
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert all(f">2-{i}<" in html for i in (1, 2, 3, 4))
    assert client.get(f"{BATCHES}/{batch_id}").get_json()["summary_url"] == summary["result"]["url"]
    assert staging_dirs(root) == []
    assert run(path, root) is None


# --- compatibility ---------------------------------------------------------------------------------

def git(*args):
    if shutil.which("git") is None:
        pytest.skip("git not available")
    proc = subprocess.run(["git", *args], capture_output=True, text=True, cwd=REPO)
    if proc.returncode != 0:
        pytest.skip(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout


def test_protected_files_have_no_diff_against_origin_main():
    git("rev-parse", "--verify", "origin/main")
    diff = git("diff", "origin/main", "--stat", "--", "report_builder.py", "templates/", "app.py",
               "scripts/", "migrations.py", "requirements.txt")
    assert diff.strip() == ""


def test_existing_tests_are_not_modified():
    git("rev-parse", "--verify", "origin/main")
    changes = git("diff", "origin/main", "--name-status", "--", "tests/").splitlines()
    assert [c for c in changes if not c.startswith("A")] == []


def test_schema_migrations_has_exactly_versions_1_and_2(path):
    assert [r[0] for r in sql(path, "SELECT version FROM schema_migrations ORDER BY version")] == [1, 2]
