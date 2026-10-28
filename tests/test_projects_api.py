"""/api/v1/projects and POST /api/v1/reports/regenerate (#10)."""
import json

import pytest

import db
from projects_support import (  # noqa: F401  (fixtures)
    api_app, project_reports, client, err, fakes, ha_feature, job_row, new_ec_project, path,
    post_project, root, run_until_idle, seed_default_feature, seed_ec_features, storage_dir,
    wildwood,
)
from jobs_support import actions, report_status, seed_report, sql

PROJECTS = "/api/v1/projects"


def audit(path, project_id, action):
    return [e for e in db.list_audit_events(path, project_id=project_id) if e["action"] == action]


def default_features(path, *oids):
    for oid in oids:
        seed_default_feature(path, oid)


# --- create ------------------------------------------------------------------------------------

def test_create_from_objectids_201_location_and_drafts(client, path):
    default_features(path, 1, 2)
    resp = post_project(client, name="B", objectids=[1, 2])
    assert resp.status_code == 201, resp.get_data(as_text=True)
    body = resp.get_json()
    assert resp.headers["Location"] == f"{PROJECTS}/{body['id']}"
    assert body["name"] == "B" and body["profile"] == "default" and body["template"] == "home"
    assert body["report_count"] == 2 and body["counts"]["draft"] == 2
    assert set(body["counts"]) == set(db.STATUSES)
    assert body["active_job"] is None and body["summary_url"] is None
    reports = project_reports(path, body["id"])
    assert [(r["objectid"], r["status"]) for r in reports] == [(1, "draft"), (2, "draft")]
    assert len(audit(path, body["id"], "project.created")) == 1
    assert len(audit(path, body["id"], "project.reports_added")) == 1
    assert client.get(resp.headers["Location"]).get_json() == body


def test_create_attaches_existing_projectless_report(client, path, root):
    rid = seed_report(path, root, objectid=7)
    body = post_project(client, name="B", objectids=[7]).get_json()
    assert [r["id"] for r in project_reports(path, body["id"])] == [rid]
    assert sql(path, "SELECT COUNT(*) FROM reports WHERE objectid=7")[0][0] == 1


def test_unknown_objectid_422_lists_it_and_creates_no_project(client, path):
    default_features(path, 1)
    e = err(post_project(client, name="B", objectids=[1, 404]), 422)
    assert e["details"]["objectids"] == [404]
    assert sql(path, "SELECT COUNT(*) FROM projects")[0][0] == 0


def test_duplicate_name_409(client, path):
    default_features(path, 1, 2)
    assert post_project(client, name="B", objectids=[1]).status_code == 201
    err(post_project(client, name="B", objectids=[2]), 409, "conflict")
    assert sql(path, "SELECT COUNT(*) FROM reports")[0][0] == 1


def test_report_in_another_project_409_with_report_ids_and_nothing_moved(client, path):
    default_features(path, 1, 2)
    first = post_project(client, name="A", objectids=[1]).get_json()["id"]
    rid = project_reports(path, first)[0]["id"]
    e = err(post_project(client, name="B", objectids=[1, 2]), 409, "conflict")
    assert e["details"]["report_ids"] == [rid]
    assert project_reports(path, first)[0]["id"] == rid
    assert sql(path, "SELECT COUNT(*) FROM projects")[0][0] == 1
    assert sql(path, "SELECT COUNT(*) FROM reports")[0][0] == 1


def test_archived_report_409(client, path, root):
    rid = seed_report(path, root, objectid=3)
    db.archive_report(path, rid)
    err(post_project(client, name="B", objectids=[3]), 409, "conflict")
    assert sql(path, "SELECT COUNT(*) FROM projects")[0][0] == 0


@pytest.mark.parametrize("extra", [
    {"objectids": [1], "filter": {"risk_rate": "High"}},
    {"objectids": [1], "source": "eagle_cove_ha"},
    {"filter": {"risk_rate": "High"}, "source": "eagle_cove_ha"},
    {},
])
def test_not_exactly_one_selector_422(client, path, extra):
    default_features(path, 1)
    err(post_project(client, name="B", **extra), 422)
    assert sql(path, "SELECT COUNT(*) FROM projects")[0][0] == 0


@pytest.mark.parametrize("body", [
    {"name": "", "objectids": [1]},
    {"name": "x" * 201, "objectids": [1]},
    {"name": "B", "objectids": []},
    {"name": "B", "objectids": [1, 1]},
    {"name": "B", "objectids": [1], "bogus": 1},
    {"name": "B", "objectids": [1], "profile": "weird"},
    {"name": "B", "objectids": [1], "template": "weird"},
    {"objectids": [1]},
])
def test_invalid_bodies_422(client, path, body):
    default_features(path, 1)
    err(client.post(PROJECTS, json=body), 422)


def test_more_than_1000_objectids_422(client):
    err(post_project(client, name="B", objectids=list(range(1, 1002))), 422)


def test_wrong_sign_objectids_for_profile_422(client, path):
    default_features(path, 1)
    seed_ec_features(path, [ha_feature(4, "1-1")])
    err(post_project(client, name="A", profile="eagle_cove", objectids=[1]), 422)
    err(post_project(client, name="B", profile="default", objectids=[-4]), 422)


def test_profile_inferred_from_objectids(client, path):
    default_features(path, 1)
    seed_ec_features(path, [ha_feature(4, "1-1")])
    assert post_project(client, name="A", objectids=[-4]).get_json()["profile"] == "eagle_cove"
    assert post_project(client, name="B", objectids=[1]).get_json()["profile"] == "default"
    e = err(post_project(client, name="C", objectids=[1, -4]), 422)
    assert e["details"]["objectids"] == [-4]


def test_template_is_stored_and_returned_on_the_project_and_its_reports(client, path):
    default_features(path, 1)
    body = post_project(client, name="Lots", objectids=[1], template="vacant_land").get_json()
    assert body["template"] == "vacant_land"
    assert audit(path, body["id"], "project.created")[0]["details_json"].count("vacant_land") == 1
    report = project_reports(path, body["id"])[0]
    assert client.get(f"/api/v1/reports/{report['id']}").get_json()["template"] == "vacant_land"


def test_create_with_prepared_for_trims_and_blank_is_null(client, path):
    default_features(path, 1, 2)
    body = post_project(client, name="A", objectids=[1], prepared_for="  Deer Crest HOA ").get_json()
    assert body["prepared_for"] == "Deer Crest HOA"
    assert post_project(client, name="B", objectids=[2], prepared_for=" ").get_json()[
        "prepared_for"] is None
    report = project_reports(path, body["id"])[0]
    assert db.get_report_summary(path, report["id"])["prepared_for"] == "Deer Crest HOA"


# --- update ------------------------------------------------------------------------------------

def test_patch_sets_template_and_prepared_for_with_an_audit_event(client, path):
    default_features(path, 1)
    project_id = post_project(client, name="Lots", objectids=[1]).get_json()["id"]
    resp = client.patch(f"{PROJECTS}/{project_id}", json={
        "template": "vacant_land", "prepared_for": "Deer Crest Master Association"})
    assert resp.status_code == 200
    body = resp.get_json()
    assert (body["template"], body["prepared_for"]) == (
        "vacant_land", "Deer Crest Master Association")
    assert client.get(f"{PROJECTS}/{project_id}").get_json()["template"] == "vacant_land"
    [event] = audit(path, project_id, "project.updated")
    assert json.loads(event["details_json"]) == {
        "template": {"from": "home", "to": "vacant_land"},
        "prepared_for": {"from": None, "to": "Deer Crest Master Association"},
    }

    # Only changed fields are recorded; an unchanged PATCH records nothing.
    client.patch(f"{PROJECTS}/{project_id}", json={"template": "vacant_land", "prepared_for": ""})
    client.patch(f"{PROJECTS}/{project_id}", json={"prepared_for": None})
    events = audit(path, project_id, "project.updated")
    assert len(events) == 2
    assert json.loads(events[1]["details_json"]) == {
        "prepared_for": {"from": "Deer Crest Master Association", "to": None}}
    assert client.get(f"{PROJECTS}/{project_id}").get_json()["prepared_for"] is None


@pytest.mark.parametrize("body", [
    {}, {"template": "mansion"}, {"template": None}, {"prepared_for": "x" * 201},
    {"name": "Renamed"},
])
def test_patch_invalid_bodies_422(client, path, body):
    default_features(path, 1)
    project_id = post_project(client, name="Lots", objectids=[1]).get_json()["id"]
    err(client.patch(f"{PROJECTS}/{project_id}", json=body), 422)
    assert client.get(f"{PROJECTS}/{project_id}").get_json()["template"] == "home"
    assert audit(path, project_id, "project.updated") == []


def test_patch_unknown_project_404(client):
    err(client.patch(f"{PROJECTS}/999", json={"template": "home"}), 404)


def seed_risk_reports(path, root):
    ids = {}
    for oid, risk in [(1, "High"), (2, "Low"), (3, "High"), (4, "Moderate")]:
        ids[oid] = seed_report(path, root, objectid=oid, attrs={"risk_rate": risk})
    return ids


def test_filter_selects_exactly_the_reports_the_list_endpoint_returns(client, path, root):
    seed_risk_reports(path, root)
    listed = client.get("/api/v1/reports?risk_rate=High").get_json()["data"]
    assert len(listed) == 2
    resp = post_project(client, name="B", filter={"risk_rate": "High"})
    assert resp.status_code == 201, resp.get_data(as_text=True)
    members = {r["id"] for r in project_reports(path, resp.get_json()["id"])}
    assert members == {item["id"] for item in listed}


def test_filter_with_no_matches_422(client, path, root):
    seed_risk_reports(path, root)
    err(post_project(client, name="B", filter={"risk_rate": "Extreme"}), 422)
    assert sql(path, "SELECT COUNT(*) FROM projects")[0][0] == 0


def test_filter_matching_reports_in_another_project_409_moves_nothing(client, path, root):
    ids = seed_risk_reports(path, root)
    first = post_project(client, name="A", objectids=[1]).get_json()["id"]
    e = err(post_project(client, name="B", filter={"risk_rate": "High"}), 409)
    assert e["details"]["report_ids"] == [ids[1]]
    assert [r["id"] for r in project_reports(path, first)] == [ids[1]]
    assert sql(path, "SELECT project_id FROM reports WHERE id=?", (ids[3],))[0][0] is None


def test_filter_unknown_status_422(client):
    err(post_project(client, name="B", filter={"status": "bogus"}), 422)


def test_source_with_default_profile_422(client, path):
    err(post_project(client, name="B", source="eagle_cove_ha", profile="default"), 422)
    assert sql(path, "SELECT COUNT(*) FROM projects")[0][0] == 0


def test_source_without_profile_is_eagle_cove_with_sync_job(client, path):
    resp = post_project(client, name="EC", source="eagle_cove_ha")
    assert resp.status_code == 201
    body = resp.get_json()
    assert body["profile"] == "eagle_cove" and body["report_count"] == 0
    assert body["active_job"]["type"] == "sync_project_source"
    assert body["active_job"]["status"] == "queued" and body["active_job"]["report_id"] is None
    assert body["active_job"]["project_id"] == body["id"]
    assert client.get(f"/api/v1/jobs/{body['active_job']['id']}").status_code == 200
    ok = post_project(client, name="EC2", source="eagle_cove_ha", profile="eagle_cove")
    assert ok.status_code == 201


# --- list / get ----------------------------------------------------------------------------------

def test_list_and_get_projects(client, path):
    default_features(path, 1, 2)
    a = post_project(client, name="A", objectids=[1]).get_json()
    b = post_project(client, name="B", objectids=[2]).get_json()
    page = client.get(PROJECTS + "?sort=name").get_json()
    assert [i["name"] for i in page["data"]] == ["A", "B"]
    assert page["data"][0] == a
    assert client.get(f"{PROJECTS}/{b['id']}").get_json() == b
    err(client.get(f"{PROJECTS}/9999"), 404, "not_found")


# --- bulk regenerate -----------------------------------------------------------------------------

def test_regenerate_project_reports_active_job_skip_and_archived_skip(client, path):
    project_id = new_ec_project(client, path, oids=(1, 2, 3, 4))
    r = project_reports(path, project_id)
    db.archive_report(path, r[3]["id"])
    active = client.post(f"/api/v1/reports/{r[0]['id']}/regenerate").get_json()
    resp = client.post(f"{PROJECTS}/{project_id}/regenerate", json={})
    assert resp.status_code == 202, resp.get_data(as_text=True)
    body = resp.get_json()
    assert body["project_id"] == project_id
    assert [e["report_id"] for e in body["enqueued"]] == [r[1]["id"], r[2]["id"]]
    assert body["skipped"] == [{"report_id": r[0]["id"], "reason": "active_job",
                                "job_id": active["id"]}]
    for entry in body["enqueued"]:
        assert job_row(path, entry["job_id"])["report_id"] == entry["report_id"]
        assert report_status(path, entry["report_id"]) == "queued"
    # empty body behaves like {}
    assert client.post(f"{PROJECTS}/{project_id}/regenerate").status_code == 202


def test_regenerate_statuses_draft_limits_the_set(client, path, root):
    default_features(path, 1, 2)
    project_id = post_project(client, name="B", objectids=[1, 2]).get_json()["id"]
    r = project_reports(path, project_id)
    sql(path, "UPDATE reports SET status='ready' WHERE id=?", (r[0]["id"],))
    body = client.post(f"{PROJECTS}/{project_id}/regenerate", json={"statuses": ["draft"]}).get_json()
    assert [e["report_id"] for e in body["enqueued"]] == [r[1]["id"]]
    err(client.post(f"{PROJECTS}/{project_id}/regenerate", json={"statuses": ["failed"]}), 422)
    err(client.post(f"{PROJECTS}/{project_id}/regenerate", json={"statuses": ["nope"]}), 422)


def test_regenerate_report_ids_outside_project_422(client, path):
    default_features(path, 1, 2)
    a = post_project(client, name="A", objectids=[1]).get_json()["id"]
    b = post_project(client, name="B", objectids=[2]).get_json()["id"]
    foreign = project_reports(path, b)[0]["id"]
    e = err(client.post(f"{PROJECTS}/{a}/regenerate", json={"report_ids": [foreign]}), 422)
    assert e["details"]["report_ids"] == [foreign]
    assert sql(path, "SELECT COUNT(*) FROM jobs")[0][0] == 0


def test_regenerate_subset_and_unknown_project(client, path):
    project_id = new_ec_project(client, path)
    r = project_reports(path, project_id)
    body = client.post(f"{PROJECTS}/{project_id}/regenerate",
                       json={"report_ids": [r[2]["id"]]}).get_json()
    assert [e["report_id"] for e in body["enqueued"]] == [r[2]["id"]]
    err(client.post(f"{PROJECTS}/9999/regenerate", json={}), 404, "not_found")


def test_regenerate_resync_on_eagle_cove_project_skips_every_report(client, path):
    project_id = new_ec_project(client, path)
    body = client.post(f"{PROJECTS}/{project_id}/regenerate", json={"resync": True}).get_json()
    assert body["enqueued"] == []
    assert {s["reason"] for s in body["skipped"]} == {"resync_unsupported"}


def test_regenerate_while_sync_active_skips_project_sync_active(client, path):
    project_id = new_ec_project(client, path)
    assert client.post(f"{PROJECTS}/{project_id}/sync").status_code == 202
    body = client.post(f"{PROJECTS}/{project_id}/regenerate", json={}).get_json()
    assert body["enqueued"] == []
    assert {s["reason"] for s in body["skipped"]} == {"project_sync_active"}


def test_cross_project_regenerate_enqueues_both_projects(client, path):
    default_features(path, 1, 2)
    a = post_project(client, name="A", objectids=[1]).get_json()["id"]
    b = post_project(client, name="B", objectids=[2]).get_json()["id"]
    ids = [project_reports(path, a)[0]["id"], project_reports(path, b)[0]["id"]]
    resp = client.post("/api/v1/reports/regenerate", json={"report_ids": ids})
    assert resp.status_code == 202, resp.get_data(as_text=True)
    body = resp.get_json()
    assert [e["report_id"] for e in body["enqueued"]] == ids and body["skipped"] == []
    assert "project_id" not in body
    assert len(audit(path, a, "project.regenerate_requested")) == 1
    assert len(audit(path, b, "project.regenerate_requested")) == 1


@pytest.mark.parametrize("body", [{}, {"report_ids": []}, {"report_ids": list(range(1, 1002))},
                                  {"report_ids": [1], "extra": 1}])
def test_cross_project_regenerate_validation_422(client, body):
    err(client.post("/api/v1/reports/regenerate", json=body), 422)


def test_cross_project_regenerate_unknown_ids_are_skipped_not_found(client, path):
    body = client.post("/api/v1/reports/regenerate", json={"report_ids": [4242]}).get_json()
    assert body["skipped"] == [{"report_id": 4242, "reason": "not_found"}]


def test_single_resync_on_negative_objectid_report_409_without_job(client, path):
    project_id = new_ec_project(client, path, oids=(1,))
    rid = project_reports(path, project_id)[0]["id"]
    err(client.post(f"/api/v1/reports/{rid}/regenerate", json={"resync": True}), 409, "conflict")
    assert sql(path, "SELECT COUNT(*) FROM jobs")[0][0] == 0


def test_single_regenerate_during_sync_409(client, path):
    project_id = new_ec_project(client, path, oids=(1,))
    rid = project_reports(path, project_id)[0]["id"]
    assert client.post(f"{PROJECTS}/{project_id}/sync").status_code == 202
    err(client.post(f"/api/v1/reports/{rid}/regenerate"), 409, "conflict")
    assert sql(path, "SELECT COUNT(*) FROM jobs WHERE report_id IS NOT NULL")[0][0] == 0


# --- sync / summary enqueue ----------------------------------------------------------------------

def test_sync_enqueue_202_and_second_sync_409_with_job_id(client, path):
    project_id = new_ec_project(client, path)
    resp = client.post(f"{PROJECTS}/{project_id}/sync")
    assert resp.status_code == 202
    job = resp.get_json()
    assert resp.headers["Location"] == f"/api/v1/jobs/{job['id']}"
    assert job["type"] == "sync_project_source" and job["report_id"] is None
    assert job["payload"] == {"where": "1=1"}
    e = err(client.post(f"{PROJECTS}/{project_id}/sync"), 409, "conflict")
    assert e["details"]["job_id"] == job["id"]
    assert client.get(f"{PROJECTS}/{project_id}").get_json()["active_job"]["id"] == job["id"]


def test_sync_409_while_a_report_job_is_active(client, path):
    project_id = new_ec_project(client, path)
    rid = project_reports(path, project_id)[0]["id"]
    client.post(f"/api/v1/reports/{rid}/regenerate")
    err(client.post(f"{PROJECTS}/{project_id}/sync"), 409, "conflict")
    assert sql(path, "SELECT COUNT(*) FROM jobs WHERE type='sync_project_source'")[0][0] == 0


def test_sync_default_profile_409_and_unknown_project_404(client, path):
    default_features(path, 1)
    project_id = post_project(client, name="D", objectids=[1]).get_json()["id"]
    err(client.post(f"{PROJECTS}/{project_id}/sync"), 409, "conflict")
    err(client.post(f"{PROJECTS}/777/sync"), 404, "not_found")


def test_summary_enqueue_202_then_409_with_job_id_while_queued(client, path):
    project_id = new_ec_project(client, path)
    resp = client.post(f"{PROJECTS}/{project_id}/summary")
    assert resp.status_code == 202
    job = resp.get_json()
    assert job["type"] == "project_summary" and job["report_id"] is None
    assert job["project_id"] == project_id
    assert resp.headers["Location"] == f"/api/v1/jobs/{job['id']}"
    e = err(client.post(f"{PROJECTS}/{project_id}/summary"), 409, "conflict")
    assert e["details"]["job_id"] == job["id"]


def test_summary_on_default_profile_409(client, path):
    default_features(path, 1)
    project_id = post_project(client, name="D", objectids=[1]).get_json()["id"]
    err(client.post(f"{PROJECTS}/{project_id}/summary"), 409, "conflict")
    assert sql(path, "SELECT COUNT(*) FROM jobs")[0][0] == 0
    err(client.post(f"{PROJECTS}/9999/summary"), 404, "not_found")


def test_summary_allowed_while_report_jobs_are_running(client, path):
    project_id = new_ec_project(client, path)
    client.post(f"{PROJECTS}/{project_id}/regenerate", json={})
    assert client.post(f"{PROJECTS}/{project_id}/summary").status_code == 202


# --- progress / retry ------------------------------------------------------------------------------

def test_progress_after_enqueue_and_headers(client, path):
    project_id = new_ec_project(client, path)
    client.post(f"{PROJECTS}/{project_id}/regenerate", json={})
    resp = client.get(f"{PROJECTS}/{project_id}/progress")
    assert resp.status_code == 200
    assert resp.headers["Cache-Control"] == "no-store"
    p = resp.get_json()
    assert set(p) == {"counts", "total", "done", "failures", "active_jobs", "project_jobs"}
    assert set(p["counts"]) == {"draft", "queued", "generating", "ready", "failed", "archived"}
    assert p["counts"]["queued"] == 3 and p["done"] is False and p["total"] == 3
    assert p["active_jobs"] == 3 and p["failures"] == []
    assert set(p["project_jobs"]) == {"sync_project_source", "project_summary"}
    err(client.get(f"{PROJECTS}/9999/progress"), 404, "not_found")


def test_progress_failure_and_retry_failed_only_flow(client, path, root, fakes):
    project_id = new_ec_project(client, path)
    r = project_reports(path, project_id)
    # permanent failure for the second report only (ParcelID PARCEL-2), once
    state = {"fail": True}

    def by_parcel(_path, _key, value):
        if value == "PARCEL-2" and state["fail"]:
            raise RuntimeError("injected permanent failure")
        return {"geometry": fakes.geometry.find_feature_by_property.return_value["geometry"]}

    fakes.geometry.find_feature_by_property.side_effect = by_parcel
    client.post(f"{PROJECTS}/{project_id}/regenerate", json={})
    run_until_idle(path, root)
    p = client.get(f"{PROJECTS}/{project_id}/progress").get_json()
    assert p["counts"]["ready"] == 2 and p["counts"]["failed"] == 1 and p["done"] is True
    (failure,) = p["failures"]
    last_job = sql(path, "SELECT id, error FROM jobs WHERE report_id=? ORDER BY id DESC LIMIT 1",
                   (r[1]["id"],))[0]
    assert failure["report_id"] == r[1]["id"] and failure["job_id"] == last_job["id"]
    assert failure["building_id"] == "2-2" and failure["error"] == last_job["error"]
    assert "injected permanent failure" in failure["error"]

    state["fail"] = False
    resp = client.post(f"{PROJECTS}/{project_id}/retry-failed")
    assert resp.status_code == 202
    body = resp.get_json()
    assert [e["report_id"] for e in body["enqueued"]] == [r[1]["id"]] and body["skipped"] == []
    run_until_idle(path, root)
    p = client.get(f"{PROJECTS}/{project_id}/progress").get_json()
    assert p["counts"]["ready"] == 3 and p["counts"]["failed"] == 0 and p["failures"] == []
    err(client.post(f"{PROJECTS}/{project_id}/retry-failed"), 409, "conflict")


def test_retry_failed_with_nothing_failed_409_and_unknown_404(client, path):
    project_id = new_ec_project(client, path)
    err(client.post(f"{PROJECTS}/{project_id}/retry-failed"), 409, "conflict")
    err(client.post("/api/v1/projects/9999/retry-failed"), 404, "not_found")


def test_retry_failed_reuses_resync_flag_of_last_job(client, path):
    default_features(path, 1)
    project_id = post_project(client, name="D", objectids=[1]).get_json()["id"]
    rid = project_reports(path, project_id)[0]["id"]
    job = client.post(f"/api/v1/reports/{rid}/regenerate", json={"resync": True}).get_json()
    db.claim_next_job(path, "w1")
    db.fail_job(path, job["id"], "w1", "boom")
    body = client.post(f"{PROJECTS}/{project_id}/retry-failed").get_json()
    new = client.get(f"/api/v1/jobs/{body['enqueued'][0]['job_id']}").get_json()
    assert new["payload"] == {"resync": True}


# --- OpenAPI -----------------------------------------------------------------------------------------

EXPECTED_OPERATIONS = {
    ("post", "/api/v1/projects"): ("createProject", {"201", "409", "422"}),
    ("get", "/api/v1/projects"): ("listProjects", {"200"}),
    ("get", "/api/v1/projects/{project_id}"): ("getProject", {"200", "404"}),
    ("patch", "/api/v1/projects/{project_id}"): ("updateProject", {"200", "404", "422"}),
    ("post", "/api/v1/projects/{project_id}/sync"): ("syncProject", {"202", "404", "409"}),
    ("post", "/api/v1/projects/{project_id}/regenerate"): ("regenerateProject", {"202", "404", "422"}),
    ("post", "/api/v1/projects/{project_id}/retry-failed"): (
        "retryFailedProjectReports", {"202", "404", "409"}),
    ("get", "/api/v1/projects/{project_id}/progress"): ("getProjectProgress", {"200", "404"}),
    ("post", "/api/v1/projects/{project_id}/summary"): ("generateProjectSummary", {"202", "404", "409"}),
    ("post", "/api/v1/reports/regenerate"): ("regenerateReports", {"202", "422"}),
}


def test_openapi_documents_every_project_operation_and_status(client):
    spec = client.get("/api/v1/openapi.json").get_json()
    for (method, route), (operation_id, statuses) in EXPECTED_OPERATIONS.items():
        op = spec["paths"][route][method]
        assert op["operationId"] == operation_id
        assert statuses <= set(op["responses"]), (route, set(op["responses"]))
