"""db.py job helpers (#9): enqueue, claim, heartbeat, retry, sweep, lease, completion."""
import json
import os
import sys
import threading

import pytest

import db
import storage
from jobs_support import actions, report_status, seed_report, sql, status_changes, versions


@pytest.fixture
def path(tmp_path):
    p = str(tmp_path / "t.db")
    db.init_db(p)
    return p


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "storage"
    r.mkdir()
    return str(r)


@pytest.fixture
def rid(path, root):
    return seed_report(path, root)


def running_job(path, rid, worker="w1"):
    job = db.enqueue_regeneration(path, rid)
    claimed = db.claim_next_job(path, worker)
    assert claimed["id"] == job["id"]
    return claimed


def good_data(**over):
    data = {c: None for c in db._DATA_COLS}
    data.update(parcel_acres=2.0, building_sqft=3000.0, map_image_path="images/map.png",
                streetview_status="OK", generated_at="2026-10-08T00:00:00+00:00")
    data.update(over)
    return data


# --- enqueue ---------------------------------------------------------------------------------

def test_enqueue_creates_queued_job_and_moves_report(path, rid):
    job = db.enqueue_regeneration(path, rid, resync=True, actor="me")
    assert job["status"] == "queued" and job["type"] == "regenerate_report"
    assert job["attempts"] == 0 and json.loads(job["payload_json"]) == {"resync": True}
    assert job["report_id"] == rid
    assert report_status(path, rid) == "queued"
    enq = actions(path, rid, "job.enqueued")
    assert len(enq) == 1 and json.loads(enq[0]["details_json"]) == {"job_id": job["id"], "resync": True}
    assert status_changes(path, rid)[-1] == ("ready", "queued")


def test_enqueue_missing_and_archived(path, rid):
    with pytest.raises(db.NotFoundError):
        db.enqueue_regeneration(path, 999)
    db.archive_report(path, rid)
    with pytest.raises(db.ConflictError):
        db.enqueue_regeneration(path, rid)
    assert sql(path, "SELECT COUNT(*) FROM jobs")[0][0] == 0


def test_enqueue_resync_non_default_profile(path, root):
    batch = db.create_batch(path, "ec", profile="eagle_cove")
    db.upsert_features(path, "OBJECTID", [{"attributes": {"OBJECTID": 5}, "geometry": {"x": 1, "y": 2}}], "t")
    r = db.create_report(path, 5, batch_id=batch)
    with pytest.raises(db.ConflictError) as exc:
        db.enqueue_regeneration(path, r, resync=True)
    assert not isinstance(exc.value, db.ActiveJobError)
    assert sql(path, "SELECT COUNT(*) FROM jobs")[0][0] == 0
    # plain regeneration is allowed
    assert db.enqueue_regeneration(path, r)["status"] == "queued"


def test_second_enqueue_raises_active_job_error_with_job(path, rid):
    first = db.enqueue_regeneration(path, rid)
    with pytest.raises(db.ActiveJobError) as exc:
        db.enqueue_regeneration(path, rid)
    assert exc.value.job["id"] == first["id"]
    db.claim_next_job(path, "w1")
    with pytest.raises(db.ActiveJobError) as exc:
        db.enqueue_regeneration(path, rid)
    assert exc.value.job["status"] == "running"


def test_enqueue_after_terminal_job_allowed(path, rid):
    job = db.enqueue_regeneration(path, rid)
    db.claim_next_job(path, "w1")
    db.fail_job(path, job["id"], "w1", "boom")
    second = db.enqueue_regeneration(path, rid)
    assert second["id"] != job["id"]


def test_concurrent_enqueue_exactly_one_wins(path, rid):
    barrier = threading.Barrier(2)
    results = []

    def go():
        barrier.wait()
        try:
            results.append(db.enqueue_regeneration(path, rid))
        except db.ActiveJobError as exc:
            results.append(exc)

    threads = [threading.Thread(target=go) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sum(isinstance(r, db.ActiveJobError) for r in results) == 1
    assert len(results) == 2
    assert sql(path, "SELECT COUNT(*) FROM jobs WHERE status IN ('queued','running')")[0][0] == 1


def test_integrity_error_race_maps_to_active_job_error(path, rid, monkeypatch):
    """The SELECT-then-INSERT race: the partial unique index is the backstop."""
    first = db.enqueue_regeneration(path, rid)
    # Hide the active job from the pre-check by making the first SELECT see nothing.
    orig_get = db.get_connection

    class Proxy:
        def __init__(self, conn):
            self.c = conn
            self.hidden = False

        def execute(self, q, *a):
            if "status IN ('queued','running')" in q and q.lstrip().startswith("SELECT *") and not self.hidden:
                self.hidden = True
                return self.c.execute("SELECT * FROM jobs WHERE 0")
            return self.c.execute(q, *a)

        def close(self):
            self.c.close()

    monkeypatch.setattr(db, "get_connection",
                        lambda *a, **k: Proxy(orig_get(*a, **k)))
    with pytest.raises(db.ActiveJobError) as exc:
        db.enqueue_regeneration(path, rid)
    assert exc.value.job["id"] == first["id"]


# --- claim -----------------------------------------------------------------------------------

def test_claim_sets_running_report_generating_and_audits(path, rid):
    job = db.enqueue_regeneration(path, rid)
    claimed = db.claim_next_job(path, "w1")
    assert claimed["id"] == job["id"] and claimed["status"] == "running"
    assert claimed["attempts"] == 1 and claimed["worker_id"] == "w1"
    assert claimed["heartbeat_at"] and claimed["started_at"]
    assert report_status(path, rid) == "generating"
    assert status_changes(path, rid)[-2:] == [("ready", "queued"), ("queued", "generating")]
    # The audit log names the worker role, not its host:pid id.
    assert actions(path, rid, "report.status_changed")[-1]["actor"] == db.WORKER_ACTOR


def test_claim_none_when_empty(path):
    assert db.claim_next_job(path, "w1") is None


def test_two_claims_only_one_wins(path, rid):
    db.enqueue_regeneration(path, rid)
    a = db.claim_next_job(path, "w1")
    b = db.claim_next_job(path, "w2")
    assert (a is None) != (b is None)


def test_two_claims_concurrently_only_one_wins(path, rid):
    db.enqueue_regeneration(path, rid)
    barrier = threading.Barrier(2)
    got = []

    def go(w):
        barrier.wait()
        got.append(db.claim_next_job(path, w))

    ts = [threading.Thread(target=go, args=(w,)) for w in ("w1", "w2")]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(g is not None for g in got) == [False, True]
    assert sql(path, "SELECT attempts FROM jobs")[0][0] == 1


def test_claim_respects_run_after_and_orders_by_age(path, root):
    a = seed_report(path, root, 1)
    b = seed_report(path, root, 2)
    ja = db.enqueue_regeneration(path, a)
    jb = db.enqueue_regeneration(path, b)
    sql(path, "UPDATE jobs SET run_after = '2999-01-01T00:00:00+00:00' WHERE id = ?", (ja["id"],))
    assert db.claim_next_job(path, "w1")["id"] == jb["id"]
    assert db.claim_next_job(path, "w1") is None
    later = db.claim_next_job(path, "w1", now="3000-01-01T00:00:00+00:00")
    assert later["id"] == ja["id"]


def test_claim_started_at_kept_on_second_attempt(path, rid):
    job = db.enqueue_regeneration(path, rid)
    first = db.claim_next_job(path, "w1", now="2026-01-01T00:00:00+00:00")
    db.fail_job(path, job["id"], "w1", "x", retry_at="2026-01-01T00:00:01+00:00")
    second = db.claim_next_job(path, "w2", now="2026-01-02T00:00:00+00:00")
    assert second["attempts"] == 2
    assert second["started_at"] == first["started_at"] == "2026-01-01T00:00:00+00:00"


# --- heartbeat / lease -----------------------------------------------------------------------

def test_heartbeat_updates_progress_and_timestamp(path, rid):
    job = running_job(path, rid)
    sql(path, "UPDATE jobs SET heartbeat_at = '2000-01-01T00:00:00+00:00' WHERE id = ?", (job["id"],))
    db.heartbeat_job(path, job["id"], "w1", progress={"stage": "locate", "completed": 0, "total": 3})
    row = db.get_job(path, job["id"])
    assert row["heartbeat_at"] > "2000"
    assert json.loads(row["progress_json"]) == {"stage": "locate", "completed": 0, "total": 3}
    db.heartbeat_job(path, job["id"], "w1")
    assert json.loads(db.get_job(path, job["id"])["progress_json"])["stage"] == "locate"


def test_heartbeat_wrong_worker_raises(path, rid):
    job = running_job(path, rid)
    with pytest.raises(db.ConflictError):
        db.heartbeat_job(path, job["id"], "someone-else")


def test_get_job_missing_is_none(path):
    assert db.get_job(path, 12345) is None


# --- fail / retry ----------------------------------------------------------------------------

def test_fail_job_with_retry_requeues(path, rid):
    job = running_job(path, rid)
    status = db.fail_job(path, job["id"], "w1", "compute: boom", retry_at="2026-01-01T00:00:00+00:00")
    row = db.get_job(path, job["id"])
    assert status == "queued" and row["status"] == "queued"
    assert row["run_after"] == "2026-01-01T00:00:00+00:00" and row["worker_id"] is None
    assert row["error"] == "compute: boom" and row["finished_at"] is None
    assert report_status(path, rid) == "queued"
    ev = actions(path, rid, "job.retry_scheduled")
    assert len(ev) == 1
    d = json.loads(ev[0]["details_json"])
    assert d["job_id"] == job["id"] and d["attempt"] == 1 and d["error"] == "compute: boom"
    assert d["run_after"] == "2026-01-01T00:00:00+00:00"


def test_fail_job_without_retry_at_is_permanent(path, rid):
    job = running_job(path, rid)
    assert db.fail_job(path, job["id"], "w1", "locate: nope") == "failed"
    row = db.get_job(path, job["id"])
    assert row["status"] == "failed" and row["finished_at"] and row["error"] == "locate: nope"
    assert report_status(path, rid) == "failed"
    assert len(actions(path, rid, "job.failed")) == 1
    assert status_changes(path, rid)[-1] == ("generating", "failed")


def test_attempts_exhausted_fails_even_with_retry_at(path, rid):
    job = db.enqueue_regeneration(path, rid)
    for i in range(3):
        claimed = db.claim_next_job(path, "w1", now="2999-01-01T00:00:00+00:00")
        assert claimed["attempts"] == i + 1
        status = db.fail_job(path, job["id"], "w1", "t", retry_at="2026-01-01T00:00:00+00:00")
    assert status == "failed"
    assert db.get_job(path, job["id"])["status"] == "failed"
    assert report_status(path, rid) == "failed"
    assert len(actions(path, rid, "job.retry_scheduled")) == 2
    assert len(versions(path, rid)) == 1  # earlier version kept


def test_fail_job_lease_lost(path, rid):
    job = running_job(path, rid)
    with pytest.raises(db.ConflictError):
        db.fail_job(path, job["id"], "other", "x")


# --- stale sweep -----------------------------------------------------------------------------

OLD = "2000-01-01T00:00:00+00:00"
CUTOFF = "2020-01-01T00:00:00+00:00"


def test_sweep_requeues_stale_job_with_attempts_left(path, rid):
    job = running_job(path, rid)
    sql(path, "UPDATE jobs SET heartbeat_at = ? WHERE id = ?", (OLD, job["id"]))
    assert db.sweep_stale_jobs(path, CUTOFF, now="2026-10-01T00:00:00+00:00") == [job["id"]]
    row = db.get_job(path, job["id"])
    assert row["status"] == "queued" and row["run_after"] == "2026-10-01T00:00:00+00:00"
    assert row["worker_id"] is None and row["error"] == "worker stopped responding"
    assert report_status(path, rid) == "queued"
    assert len(actions(path, rid, "job.retry_scheduled")) == 1


def test_sweep_fails_when_attempts_exhausted(path, rid):
    job = running_job(path, rid)
    sql(path, "UPDATE jobs SET heartbeat_at = ?, attempts = max_attempts WHERE id = ?", (OLD, job["id"]))
    assert db.sweep_stale_jobs(path, CUTOFF) == [job["id"]]
    row = db.get_job(path, job["id"])
    assert row["status"] == "failed" and row["error"] == "worker stopped responding"
    assert row["finished_at"]
    assert report_status(path, rid) == "failed"
    assert len(actions(path, rid, "job.failed")) == 1


def test_sweep_ignores_fresh_and_non_running_jobs(path, rid):
    job = running_job(path, rid)
    assert db.sweep_stale_jobs(path, CUTOFF) == []
    row = db.get_job(path, job["id"])
    assert row["status"] == "running" and row["worker_id"] == "w1"
    assert report_status(path, rid) == "generating"


def test_lost_lease_after_sweep(path, rid, root):
    job = running_job(path, rid)
    sql(path, "UPDATE jobs SET heartbeat_at = ? WHERE id = ?", (OLD, job["id"]))
    db.sweep_stale_jobs(path, CUTOFF)
    with pytest.raises(db.ConflictError):
        db.heartbeat_job(path, job["id"], "w1")
    staging = storage.staging_dir(root, rid, job["id"], 1)
    called = []
    with pytest.raises(db.ConflictError):
        db.complete_regeneration(path, job["id"], "w1", 1, good_data(),
                                 lambda n: called.append(n) or storage.promote(root, staging, rid, n),
                                 notes=[])
    assert called == []
    assert len(versions(path, rid)) == 1
    assert not os.path.exists(os.path.join(root, "reports", str(rid), "v2"))


# --- complete_regeneration -------------------------------------------------------------------

def test_complete_inserts_version_and_marks_job_done(path, rid, root):
    job = running_job(path, rid)
    db.heartbeat_job(path, job["id"], "w1", progress={"stage": "save", "completed": 2, "total": 3})
    db.set_override(path, rid, "parcel_acres", 9.9)
    staging = storage.staging_dir(root, rid, job["id"], 1)
    open(os.path.join(staging, "images", "map.png"), "wb").write(b"NEW")
    v = db.complete_regeneration(
        path, job["id"], "w1", 1, good_data(),
        lambda n: storage.promote(root, staging, rid, n), notes=["n1"])
    assert v == 2
    vs = versions(path, rid)
    assert [x["version"] for x in vs] == [1, 2]
    assert vs[1]["storage_path"] == f"reports/{rid}/v2" and vs[1]["parcel_acres"] == 2.0
    row = db.get_job(path, job["id"])
    assert row["status"] == "succeeded" and row["error"] is None and row["finished_at"]
    prog = json.loads(row["progress_json"])
    assert prog["stage"] == "done" and prog["completed"] == prog["total"] == 3
    assert prog["result"] == {"version": 2, "storage_path": f"reports/{rid}/v2",
                              "notes": ["n1"], "overrides": ["parcel_acres"]}
    assert report_status(path, rid) == "ready"
    assert status_changes(path, rid)[-1] == ("generating", "ready")
    created = actions(path, rid, "version.created")[-1]
    assert json.loads(created["details_json"]) == {"version": 2, "job_id": job["id"]}
    assert open(os.path.join(root, f"reports/{rid}/v2/images/map.png"), "rb").read() == b"NEW"
    # overrides untouched
    assert json.loads(db.list_overrides(path, rid)[0]["value_json"]) == 9.9


def test_complete_rolls_back_when_failure_after_finalize(path, rid, root):
    job = running_job(path, rid)
    staging = storage.staging_dir(root, rid, job["id"], 1)
    open(os.path.join(staging, "images", "map.png"), "wb").write(b"STALE-ORPHAN")
    bad = good_data()
    del bad["parcel_acres"]  # _insert_version raises ValueError after finalize_storage ran
    with pytest.raises(ValueError):
        db.complete_regeneration(path, job["id"], "w1", 1, bad,
                                 lambda n: storage.promote(root, staging, rid, n), notes=[])
    assert len(versions(path, rid)) == 1
    assert db.get_job(path, job["id"])["status"] == "running"
    assert report_status(path, rid) == "generating"
    # A later attempt still produces v2 with the right files only.
    staging2 = storage.staging_dir(root, rid, job["id"], 2)
    open(os.path.join(staging2, "images", "map.png"), "wb").write(b"GOOD")
    v = db.complete_regeneration(path, job["id"], "w1", 1, good_data(),
                                 lambda n: storage.promote(root, staging2, rid, n), notes=[])
    assert v == 2
    d = os.path.join(root, f"reports/{rid}/v2/images")
    assert os.listdir(d) == ["map.png"] and open(os.path.join(d, "map.png"), "rb").read() == b"GOOD"


def test_complete_rolls_back_when_finalize_itself_raises(path, rid):
    job = running_job(path, rid)

    def boom(n):
        raise OSError("disk full")

    with pytest.raises(OSError):
        db.complete_regeneration(path, job["id"], "w1", 1, good_data(), boom, notes=[])
    assert len(versions(path, rid)) == 1
    assert db.get_job(path, job["id"])["status"] == "running"


# --- save_report compatibility ---------------------------------------------------------------

def test_save_report_storage_path(path):
    db.upsert_features(path, "OBJECTID", [{"attributes": {"OBJECTID": 3}, "geometry": {"x": 1, "y": 2}}], "t")
    kw = dict(parcel_acres=1.0, building_sqft=2.0, map_image_path="m", streetview_image_path="s",
              streetview_status="OK", generated_at="g")
    rid, v = db.save_report(path, 3, **kw)
    assert v == 1 and versions(path, rid)[0]["storage_path"] is None
    rid2, v2 = db.save_report(path, 3, storage_path="reports/1/v2", **kw)
    assert (rid2, v2) == (rid, 2) and versions(path, rid)[1]["storage_path"] == "reports/1/v2"


# --- module hygiene --------------------------------------------------------------------------

def _imports_in_subprocess(code):
    import subprocess
    env = {**os.environ}
    return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env,
                          cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def test_db_does_not_import_report_builder_or_config():
    r = _imports_in_subprocess(
        "import sys, db; assert 'report_builder' not in sys.modules and 'config' not in sys.modules")
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize("mod", ["worker", "generation"])
def test_worker_and_generation_do_not_import_app(mod):
    r = _imports_in_subprocess(f"import sys, {mod}; assert 'app' not in sys.modules")
    assert r.returncode == 0, r.stderr


def test_no_new_migration(path):
    assert sql(path, "SELECT version FROM schema_migrations ORDER BY version") and \
        [r[0] for r in sql(path, "SELECT version FROM schema_migrations ORDER BY version")] == [1, 2]
