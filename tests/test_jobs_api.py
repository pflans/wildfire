"""POST /api/v1/reports/{id}/regenerate and GET /api/v1/jobs/{id} (#9)."""
import json

import pytest

import app as app_module
from auth_support import signed_in_client
import db
from jobs_support import actions, report_status, seed_report, sql

JOB_KEYS = {
    "id", "type", "status", "report_id", "batch_id", "payload", "attempts", "max_attempts",
    "progress", "result", "error", "run_after", "heartbeat_at", "created_at", "started_at",
    "finished_at",
}


@pytest.fixture
def storage_dir(tmp_path):
    p = tmp_path / "storage"
    p.mkdir()
    return p


@pytest.fixture
def api_app(tmp_path, storage_dir):
    return app_module.create_app({
        "DATABASE": str(tmp_path / "reports.db"), "STORAGE_DIR": str(storage_dir), "TESTING": True})


@pytest.fixture
def client(api_app):
    return signed_in_client(api_app, role="editor")


@pytest.fixture
def path(api_app):
    return api_app.config["DATABASE"]


@pytest.fixture
def rid(path, storage_dir):
    return seed_report(path, str(storage_dir))


def err(resp, status, code):
    assert resp.status_code == status, resp.get_data(as_text=True)
    assert resp.mimetype == "application/json"
    body = resp.get_json()
    assert body["error"]["code"] == code
    return body["error"]


def post(client, rid, **kw):
    return client.post(f"/api/v1/reports/{rid}/regenerate", **kw)


# --- enqueue ---------------------------------------------------------------------------------

def test_regenerate_no_body_returns_202_queued_job(client, path, rid):
    resp = post(client, rid)
    assert resp.status_code == 202
    body = resp.get_json()
    assert resp.headers["Location"] == f"/api/v1/jobs/{body['id']}"
    assert set(body) == JOB_KEYS
    assert body["status"] == "queued" and body["type"] == "regenerate_report"
    assert body["payload"] == {"resync": False} and body["attempts"] == 0
    assert body["progress"] is None and body["result"] is None and body["error"] is None
    assert body["report_id"] == rid
    assert report_status(path, rid) == "queued"
    assert len(actions(path, rid, "job.enqueued")) == 1
    changed = [json.loads(e["details_json"]) for e in actions(path, rid, "report.status_changed")]
    assert changed[-1] == {"from": "ready", "to": "queued", "job_id": body["id"]}


def test_regenerate_empty_json_object_means_no_resync(client, rid):
    resp = post(client, rid, json={})
    assert resp.status_code == 202 and resp.get_json()["payload"] == {"resync": False}


def test_regenerate_resync_true_stored(client, rid):
    resp = post(client, rid, json={"resync": True})
    assert resp.status_code == 202 and resp.get_json()["payload"] == {"resync": True}


@pytest.mark.parametrize("body", [{"resync": "yes"}, {"bogus": 1}, {"resync": 1}, {"resync": None}])
def test_regenerate_bad_body_is_422_and_no_job(client, path, rid, body):
    e = err(post(client, rid, json=body), 422, "validation_error")
    assert "json" in e["details"]
    assert sql(path, "SELECT COUNT(*) FROM jobs")[0][0] == 0
    assert report_status(path, rid) == "ready"


def test_regenerate_missing_report_404(client):
    err(post(client, 4040), 404, "not_found")


def test_regenerate_archived_409_no_job(client, path, rid):
    db.archive_report(path, rid)
    err(post(client, rid), 409, "conflict")
    assert sql(path, "SELECT COUNT(*) FROM jobs")[0][0] == 0


def test_resync_on_eagle_cove_409_but_plain_regenerate_ok(client, path):
    batch = db.create_batch(path, "ec", profile="eagle_cove")
    db.upsert_features(path, "OBJECTID", [{"attributes": {"OBJECTID": 7}, "geometry": {"x": 1, "y": 2}}], "t")
    r = db.create_report(path, 7, batch_id=batch)
    err(post(client, r, json={"resync": True}), 409, "conflict")
    assert sql(path, "SELECT COUNT(*) FROM jobs")[0][0] == 0
    assert post(client, r).status_code == 202


def test_duplicate_while_queued_409_with_job_id(client, rid):
    first = post(client, rid).get_json()
    e = err(post(client, rid), 409, "conflict")
    assert e["details"]["job_id"] == first["id"]


def test_duplicate_while_running_409_then_ok_after_terminal(client, path, rid):
    first = post(client, rid).get_json()
    db.claim_next_job(path, "w1")
    e = err(post(client, rid), 409, "conflict")
    assert e["details"] == {"job_id": first["id"], "status": "running"}
    db.fail_job(path, first["id"], "w1", "x")
    assert post(client, rid).status_code == 202


def test_new_post_ok_after_succeeded(client, path, rid):
    first = post(client, rid).get_json()
    sql(path, "UPDATE jobs SET status='succeeded' WHERE id=?", (first["id"],))
    assert post(client, rid).status_code == 202


# --- GET /jobs/{id} --------------------------------------------------------------------------

def test_get_job_queued(client, rid):
    job = post(client, rid).get_json()
    resp = client.get(f"/api/v1/jobs/{job['id']}")
    assert resp.status_code == 200
    assert resp.headers["Cache-Control"] == "no-store"
    assert set(resp.get_json()) == JOB_KEYS
    assert resp.get_json() == job


def test_get_job_missing_404(client):
    e = err(client.get("/api/v1/jobs/999"), 404, "not_found")
    assert "999" in e["message"]


def test_get_job_non_integer_404(client):
    assert client.get("/api/v1/jobs/abc").status_code == 404


def test_get_job_running_progress_without_result(client, path, rid):
    job = post(client, rid).get_json()
    db.claim_next_job(path, "w-secret")
    db.heartbeat_job(path, job["id"], "w-secret", progress={"stage": "compute", "completed": 1, "total": 3})
    body = client.get(f"/api/v1/jobs/{job['id']}").get_json()
    assert body["status"] == "running" and body["attempts"] == 1
    assert body["progress"] == {"stage": "compute", "completed": 1, "total": 3}
    assert body["result"] is None and body["heartbeat_at"] and body["started_at"]
    assert "worker_id" not in body and "w-secret" not in json.dumps(body)


def test_get_job_succeeded_splits_result_out_of_progress(client, path, rid, storage_dir):
    import storage
    job = post(client, rid).get_json()
    db.claim_next_job(path, "w1")
    db.heartbeat_job(path, job["id"], "w1", progress={"stage": "save", "completed": 2, "total": 3})
    db.set_override(path, rid, "risk_rate", "High")
    staging = storage.staging_dir(str(storage_dir), rid, job["id"], 1)
    data = {c: None for c in db._DATA_COLS}
    data.update(parcel_acres=1.0, generated_at="g", streetview_status="OK")
    db.complete_regeneration(path, job["id"], "w1", 1, data,
                             lambda n: storage.promote(str(storage_dir), staging, rid, n),
                             notes=["a note"])
    body = client.get(f"/api/v1/jobs/{job['id']}").get_json()
    assert body["status"] == "succeeded" and body["error"] is None and body["finished_at"]
    assert body["progress"] == {"stage": "done", "completed": 3, "total": 3}
    assert body["result"] == {"version": 2, "storage_path": f"reports/{rid}/v2",
                              "notes": ["a note"], "overrides": ["risk_rate"]}


def test_get_job_failed_shows_error(client, path, rid):
    job = post(client, rid).get_json()
    db.claim_next_job(path, "w1")
    db.fail_job(path, job["id"], "w1", "locate: Could not find a parcel for this property.")
    body = client.get(f"/api/v1/jobs/{job['id']}").get_json()
    assert body["status"] == "failed" and body["result"] is None
    assert body["error"] == "locate: Could not find a parcel for this property."
    assert body["finished_at"]


# --- OpenAPI ---------------------------------------------------------------------------------

def test_openapi_documents_both_operations(client):
    spec = client.get("/api/v1/openapi.json").get_json()
    regen = spec["paths"]["/api/v1/reports/{report_id}/regenerate"]["post"]
    assert regen["operationId"] == "regenerateReport"
    assert {"202", "404", "409", "422"} <= set(regen["responses"])
    get = spec["paths"]["/api/v1/jobs/{job_id}"]["get"]
    assert get["operationId"] == "getJob"
    assert {"200", "404"} <= set(get["responses"])
