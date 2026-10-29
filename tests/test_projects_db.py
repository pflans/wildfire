"""db-level project operations (#10): source helpers, project creation, bulk enqueue, project jobs,
progress and summary rows."""
import json
import subprocess
import sys
import os
import threading

import pytest

import db
from projects_support import ha_feature, seed_default_feature, seed_ec_features
from jobs_support import actions, report_status, seed_report, sql

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture
def path(tmp_path):
    p = str(tmp_path / "reports.db")
    db.init_db(p)
    return p


def project_events(path, project_id, action=None):
    return [e for e in db.list_audit_events(path, project_id=project_id)
            if action is None or e["action"] == action]


def ec_project(path, n=3, name="ec"):
    ids = seed_ec_features(path, [ha_feature(i, f"2-{i}") for i in range(1, n + 1)])
    project_id, _ = db.create_project_with_reports(path, name, "eagle_cove", objectids=ids)
    reports = sql(path, "SELECT id FROM reports WHERE project_id=? ORDER BY id", (project_id,))
    return project_id, [r[0] for r in reports]


# --- source helpers -----------------------------------------------------------------------

def test_source_of_and_eagle_cove_objectid():
    assert db.EAGLE_COVE_SOURCE == "eagle_cove_ha"
    assert db.source_of(5) == "default"
    assert db.source_of(-5) == "eagle_cove_ha"
    assert db.eagle_cove_objectid(7) == -7


@pytest.mark.parametrize("bad", [0, -1])
def test_eagle_cove_objectid_rejects_non_positive(bad):
    with pytest.raises(ValueError):
        db.eagle_cove_objectid(bad)


def test_import_db_does_not_import_config_or_report_builder():
    code = ("import sys, db; "
            "bad = [m for m in ('config', 'report_builder') if m in sys.modules]; "
            "print(bad); sys.exit(1 if bad else 0)")
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                          cwd=REPO)
    assert proc.returncode == 0, proc.stdout + proc.stderr


# --- create_project_with_reports ---------------------------------------------------------------

def test_create_from_objectids_creates_drafts_and_audit_events(path):
    seed_default_feature(path, 11)
    seed_default_feature(path, 12)
    project_id, job = db.create_project_with_reports(path, "b", "default", objectids=[11, 12])
    assert job is None
    rows = sql(path, "SELECT objectid, status, project_id FROM reports ORDER BY objectid")
    assert [tuple(r) for r in rows] == [(11, "draft", project_id), (12, "draft", project_id)]
    assert len(project_events(path, project_id, "project.created")) == 1
    added = project_events(path, project_id, "project.reports_added")
    assert len(added) == 1
    details = json.loads(added[0]["details_json"])
    assert len(details["created"]) == 2 and details["attached"] == []


def test_existing_projectless_report_is_attached_not_duplicated(path, tmp_path):
    rid = seed_report(path, str(tmp_path), objectid=21)
    seed_default_feature(path, 22)
    project_id, _ = db.create_project_with_reports(path, "b", objectids=[21, 22])
    assert sql(path, "SELECT COUNT(*) FROM reports WHERE objectid=21")[0][0] == 1
    assert sql(path, "SELECT project_id, status FROM reports WHERE id=?", (rid,))[0][0] == project_id
    assert report_status(path, rid) == "ready"  # attaching does not touch status
    details = json.loads(project_events(path, project_id, "project.reports_added")[0]["details_json"])
    assert details["attached"] == [rid]


def test_unknown_objectid_raises_with_details_and_creates_nothing(path):
    seed_default_feature(path, 31)
    with pytest.raises(db.SelectionError) as exc:
        db.create_project_with_reports(path, "b", objectids=[31, 999])
    assert exc.value.details["objectids"] == [999]
    assert sql(path, "SELECT COUNT(*) FROM projects")[0][0] == 0
    assert sql(path, "SELECT COUNT(*) FROM reports")[0][0] == 0


def test_duplicate_name_is_conflict_and_leaves_no_reports(path):
    seed_default_feature(path, 41)
    seed_default_feature(path, 42)
    db.create_project_with_reports(path, "dup", objectids=[41])
    with pytest.raises(db.ConflictError):
        db.create_project_with_reports(path, "dup", objectids=[42])
    assert sql(path, "SELECT COUNT(*) FROM reports WHERE objectid=42")[0][0] == 0
    assert sql(path, "SELECT COUNT(*) FROM projects")[0][0] == 1


def test_report_in_other_project_conflict_moves_nothing(path):
    seed_default_feature(path, 51)
    seed_default_feature(path, 52)
    first, _ = db.create_project_with_reports(path, "first", objectids=[51])
    rid = sql(path, "SELECT id FROM reports WHERE objectid=51")[0][0]
    with pytest.raises(db.ProjectConflictError) as exc:
        db.create_project_with_reports(path, "second", objectids=[51, 52])
    assert exc.value.report_ids == [rid]
    assert sql(path, "SELECT project_id FROM reports WHERE id=?", (rid,))[0][0] == first
    assert sql(path, "SELECT COUNT(*) FROM reports WHERE objectid=52")[0][0] == 0
    assert sql(path, "SELECT COUNT(*) FROM projects")[0][0] == 1


def test_archived_report_is_conflict(path, tmp_path):
    rid = seed_report(path, str(tmp_path), objectid=61)
    db.archive_report(path, rid)
    with pytest.raises(db.ConflictError):
        db.create_project_with_reports(path, "b", objectids=[61])
    assert sql(path, "SELECT COUNT(*) FROM projects")[0][0] == 0


def test_wrong_sign_for_profile_is_selection_error(path):
    seed_default_feature(path, 71)
    seed_ec_features(path, [ha_feature(5, "1-1")])
    with pytest.raises(db.SelectionError):
        db.create_project_with_reports(path, "a", "eagle_cove", objectids=[71])
    with pytest.raises(db.SelectionError):
        db.create_project_with_reports(path, "b", "default", objectids=[-5])
    assert sql(path, "SELECT COUNT(*) FROM projects")[0][0] == 0


def test_create_with_source_makes_empty_project_and_sync_job(path):
    project_id, job = db.create_project_with_reports(
        path, "ec", "eagle_cove", source=db.EAGLE_COVE_SOURCE)
    assert job["type"] == "sync_project_source" and job["status"] == "queued"
    assert job["report_id"] is None and job["project_id"] == project_id
    assert json.loads(job["payload_json"]) == {"where": "1=1"}
    assert sql(path, "SELECT COUNT(*) FROM reports")[0][0] == 0
    assert len(project_events(path, project_id, "job.enqueued")) == 1


# --- enqueue_project_job ------------------------------------------------------------------------

def test_project_job_on_default_profile_is_conflict(path):
    seed_default_feature(path, 81)
    project_id, _ = db.create_project_with_reports(path, "d", "default", objectids=[81])
    with pytest.raises(db.ConflictError):
        db.enqueue_project_job(path, project_id, "project_summary", {})


def test_project_job_unknown_project_not_found(path):
    with pytest.raises(db.NotFoundError):
        db.enqueue_project_job(path, 12345, "project_summary", {})


def test_second_project_job_raises_active_job_error_with_job(path):
    project_id, _ = ec_project(path)
    first = db.enqueue_project_job(path, project_id, "project_summary", {})
    with pytest.raises(db.ActiveJobError) as exc:
        db.enqueue_project_job(path, project_id, "sync_project_source", {"source": "eagle_cove_ha"})
    assert exc.value.job["id"] == first["id"]


def test_sync_while_report_job_active_is_conflict_but_summary_is_allowed(path):
    project_id, rids = ec_project(path)
    db.enqueue_regeneration(path, rids[0])
    with pytest.raises(db.ConflictError) as exc:
        db.enqueue_project_job(path, project_id, "sync_project_source", {"source": "eagle_cove_ha"})
    assert not isinstance(exc.value, db.ActiveJobError)
    assert db.enqueue_project_job(path, project_id, "project_summary", {})["type"] == "project_summary"


# --- regeneration enqueue guards --------------------------------------------------------------

def test_single_resync_on_negative_objectid_is_conflict_and_no_job(path):
    _, rids = ec_project(path, n=1)
    with pytest.raises(db.ConflictError):
        db.enqueue_regeneration(path, rids[0], resync=True)
    assert sql(path, "SELECT COUNT(*) FROM jobs")[0][0] == 0
    assert report_status(path, rids[0]) == "draft"


def test_single_regenerate_while_sync_active_is_conflict(path):
    project_id, rids = ec_project(path, n=1)
    db.enqueue_project_job(path, project_id, "sync_project_source", {"source": "eagle_cove_ha"})
    with pytest.raises(db.ConflictError):
        db.enqueue_regeneration(path, rids[0])
    assert sql(path, "SELECT COUNT(*) FROM jobs WHERE report_id IS NOT NULL")[0][0] == 0


def test_bulk_skips_with_reasons(path, tmp_path):
    project_id, rids = ec_project(path, n=4)
    db.archive_report(path, rids[3])
    active = db.enqueue_regeneration(path, rids[0])
    out = db.enqueue_bulk_regeneration(path, rids + [99999])
    assert [e["report_id"] for e in out["enqueued"]] == [rids[1], rids[2]]
    skipped = {s["report_id"]: s for s in out["skipped"]}
    assert skipped[rids[0]] == {"report_id": rids[0], "reason": "active_job", "job_id": active["id"]}
    assert skipped[rids[3]]["reason"] == "archived"
    assert skipped[99999]["reason"] == "not_found"
    assert len(project_events(path, project_id, "project.regenerate_requested")) == 1
    details = json.loads(project_events(path, project_id, "project.regenerate_requested")[0]["details_json"])
    assert details == {"count": 2, "skipped": 2}


def test_bulk_resync_on_eagle_cove_is_skipped_resync_unsupported(path):
    _, rids = ec_project(path, n=2)
    out = db.enqueue_bulk_regeneration(path, rids, resync=True)
    assert out["enqueued"] == []
    assert {s["reason"] for s in out["skipped"]} == {"resync_unsupported"}
    assert sql(path, "SELECT COUNT(*) FROM jobs")[0][0] == 0


def test_bulk_skips_project_sync_active(path):
    project_id, rids = ec_project(path, n=2)
    db.enqueue_project_job(path, project_id, "sync_project_source", {"source": "eagle_cove_ha"})
    out = db.enqueue_bulk_regeneration(path, rids)
    assert out["enqueued"] == []
    assert {s["reason"] for s in out["skipped"]} == {"project_sync_active"}


def test_bulk_is_idempotent_on_repeat(path):
    _, rids = ec_project(path, n=3)
    first = db.enqueue_bulk_regeneration(path, rids)
    second = db.enqueue_bulk_regeneration(path, rids)
    assert len(first["enqueued"]) == 3 and second["enqueued"] == []
    assert {s["reason"] for s in second["skipped"]} == {"active_job"}


def test_concurrent_bulk_calls_leave_one_active_job_per_report(path):
    project_id, rids = ec_project(path, n=6)
    barrier = threading.Barrier(2)
    outcomes, errors = [], []

    def go():
        try:
            barrier.wait()
            outcomes.append(db.enqueue_bulk_regeneration(path, rids))
        except Exception as e:  # pragma: no cover - reported below
            errors.append(e)

    threads = [threading.Thread(target=go) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors
    per_report = sql(path, "SELECT report_id, COUNT(*) FROM jobs WHERE status IN ('queued','running') "
                           "GROUP BY report_id")
    assert sorted(r[0] for r in per_report) == sorted(rids)
    assert all(r[1] == 1 for r in per_report)
    assert sum(len(o["enqueued"]) for o in outcomes) == len(rids)


def test_project_regeneration_selection_rules(path):
    project_id, rids = ec_project(path, n=3)
    with pytest.raises(db.SelectionError) as exc:
        db.enqueue_project_regeneration(path, project_id, report_ids=[rids[0], 424242])
    assert exc.value.details["report_ids"] == [424242]
    with pytest.raises(db.SelectionError):
        db.enqueue_project_regeneration(path, project_id, statuses=["ready"])
    out = db.enqueue_project_regeneration(path, project_id, statuses=["draft"])
    assert len(out["enqueued"]) == 3
    with pytest.raises(db.NotFoundError):
        db.enqueue_project_regeneration(path, 9999)


def test_retry_failed_only_targets_failed_and_reuses_resync(path, tmp_path):
    seed_default_feature(path, 91)
    seed_default_feature(path, 92)
    project_id, _ = db.create_project_with_reports(path, "d", objectids=[91, 92])
    r91, r92 = [r[0] for r in sql(path, "SELECT id FROM reports ORDER BY objectid")]
    with pytest.raises(db.ConflictError):
        db.retry_failed_project(path, project_id)
    j = db.enqueue_regeneration(path, r91, resync=True)
    db.claim_next_job(path, "w1")
    db.fail_job(path, j["id"], "w1", "boom")
    assert report_status(path, r91) == "failed" and report_status(path, r92) == "draft"
    out = db.retry_failed_project(path, project_id)
    assert [e["report_id"] for e in out["enqueued"]] == [r91]
    new = db.get_job(path, out["enqueued"][0]["job_id"])
    assert json.loads(new["payload_json"]) == {"resync": True}


# --- progress ----------------------------------------------------------------------------------

def test_progress_shape_for_fresh_and_queued_project(path):
    project_id, rids = ec_project(path, n=3)
    p = db.get_project_progress(path, project_id)
    assert set(p["counts"]) == set(db.STATUSES)
    assert p["counts"]["draft"] == 3 and p["total"] == 3 and p["done"] is True
    assert p["failures"] == [] and p["active_jobs"] == 0
    assert p["project_jobs"] == {"sync_project_source": None, "project_summary": None}
    db.enqueue_bulk_regeneration(path, rids)
    p = db.get_project_progress(path, project_id)
    assert p["counts"]["queued"] == 3 and p["counts"]["draft"] == 0
    assert p["done"] is False and p["active_jobs"] == 3
    with pytest.raises(db.NotFoundError):
        db.get_project_progress(path, 4242)


def test_progress_failure_carries_last_job_error(path):
    project_id, rids = ec_project(path, n=2)
    out = db.enqueue_bulk_regeneration(path, rids)
    jid = out["enqueued"][0]["job_id"]
    claimed = db.claim_next_job(path, "w1")
    assert claimed["id"] == jid
    db.fail_job(path, jid, "w1", "locate: nope")
    p = db.get_project_progress(path, project_id)
    assert p["counts"]["failed"] == 1 and p["counts"]["queued"] == 1
    (failure,) = p["failures"]
    assert failure["report_id"] == rids[0] and failure["job_id"] == jid
    assert failure["error"] == "locate: nope" and failure["building_id"] == "2-1"
    assert failure["objectid"] == -1


def test_progress_excludes_archived_from_total(path):
    project_id, rids = ec_project(path, n=3)
    db.archive_report(path, rids[0])
    p = db.get_project_progress(path, project_id)
    assert p["counts"]["archived"] == 1 and p["total"] == 2


# --- summary rows ----------------------------------------------------------------------------

def test_summary_rows_use_live_attrs_without_version_and_exclude_archived(path):
    project_id, rids = ec_project(path, n=3)
    db.archive_report(path, rids[2])
    rows = db.list_project_summary_rows(path, project_id)
    assert [r["report_id"] for r in rows] == rids[:2]
    assert all(r["has_version"] is False for r in rows)
    assert rows[0]["attrs"]["BuildingID"] == "2-1"
    assert (rows[0]["lat"], rows[0]["lon"]) == (40.68, -111.50)
    with pytest.raises(db.NotFoundError):
        db.list_project_summary_rows(path, 777)


def test_summary_rows_prefer_latest_version_snapshot_over_changed_feature(path, tmp_path):
    project_id, rids = ec_project(path, n=1)
    # a version snapshot is taken from features at save time
    db.save_report(
        path, -1, parcel_acres=1.0, building_sqft=1.0, map_image_path=None,
        streetview_image_path=None, streetview_status="OK", generated_at="2026-10-05T00:00:00+00:00",
        in_wui_zone=0, fire_station_distance_mi=1.0, fire_station_name="s",
        historical_fires_json=None, site_slope_building_deg=1.0, site_slope_parcel_deg=1.0,
        locations_of_concern_json=None, storage_path=f"reports/{rids[0]}/v1")
    seed_ec_features(path, [ha_feature(1, "2-1", risk_rate="CHANGED")])
    (row,) = db.list_project_summary_rows(path, project_id)
    assert row["has_version"] is True
    assert row["attrs"]["risk_rate"] == "Low"
