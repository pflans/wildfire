"""worker.py: classification, retries/backoff, timeout, staging cleanup, CLI."""
from datetime import datetime, timezone
import os
import signal
import sqlite3
import time

import pytest
import requests

import db
import generation
import worker
from generation import GenerationError, TransientError
from jobs_support import (
    actions, fake_services, report_status, run, seed_report, sql, staging_dirs, versions,
)


@pytest.fixture
def path(tmp_path):
    p = str(tmp_path / "w.db")
    db.init_db(p)
    return p


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "storage"
    r.mkdir()
    return os.path.abspath(str(r))


@pytest.fixture
def rid(path, root):
    return seed_report(path, root)


@pytest.fixture
def fakes(monkeypatch):
    return fake_services(monkeypatch)


def http_error(status):
    resp = requests.Response()
    resp.status_code = status
    return requests.HTTPError(f"{status}", response=resp)


# --- is_transient ----------------------------------------------------------------------------

@pytest.mark.parametrize("exc", [
    requests.Timeout("t"), requests.ConnectionError("c"), http_error(503), http_error(429),
    http_error(500), sqlite3.OperationalError("database is locked"),
    sqlite3.OperationalError("database is busy"), worker.JobTimeout("x"), TransientError("x"),
])
def test_is_transient_true(exc):
    assert worker.is_transient(exc) is True


@pytest.mark.parametrize("exc", [
    http_error(404), http_error(400), RuntimeError("arcgis"), ValueError("v"),
    GenerationError("g"), sqlite3.OperationalError("no such table: x"), KeyError("k"),
    requests.HTTPError("no response"),
])
def test_is_transient_false(exc):
    assert worker.is_transient(exc) is False


# --- retry / backoff -------------------------------------------------------------------------

def flaky(monkeypatch, failures, exc_factory=lambda: requests.ConnectionError("net down")):
    real = generation.report_builder.compute_report
    state = {"calls": 0}

    def wrapper(*a, **k):
        state["calls"] += 1
        if state["calls"] <= failures:
            raise exc_factory()
        return real(*a, **k)

    monkeypatch.setattr(generation.report_builder, "compute_report", wrapper)
    return state


def test_transient_twice_then_success(path, root, rid, fakes, monkeypatch):
    state = flaky(monkeypatch, 2)
    jid = db.enqueue_regeneration(path, rid)["id"]

    assert run(path, root) == jid
    j = db.get_job(path, jid)
    assert j["status"] == "queued" and j["attempts"] == 1 and j["run_after"]
    assert j["worker_id"] is None and j["finished_at"] is None
    assert j["error"].startswith("compute: ") and "net down" in j["error"]
    assert report_status(path, rid) == "queued"
    assert staging_dirs(root) == []

    assert run(path, root) == jid
    j = db.get_job(path, jid)
    assert j["status"] == "queued" and j["attempts"] == 2
    assert report_status(path, rid) == "queued"

    assert run(path, root) == jid
    j = db.get_job(path, jid)
    assert j["status"] == "succeeded" and j["attempts"] == 3 and j["error"] is None
    assert report_status(path, rid) == "ready"
    assert state["calls"] == 3
    assert len(actions(path, rid, "job.retry_scheduled")) == 2
    assert len(versions(path, rid)) == 2
    assert os.path.isfile(os.path.join(root, f"reports/{rid}/v2/images/map.png"))
    assert staging_dirs(root) == []


def test_backoff_doubles_each_attempt(path, root, rid, fakes, monkeypatch):
    flaky(monkeypatch, 2)
    jid = db.enqueue_regeneration(path, rid)["id"]
    delays = []
    for now in (None, datetime(3000, 1, 1, tzinfo=timezone.utc)):
        t0 = datetime.now(timezone.utc)
        worker.run_once(path, root, "w1", timeout_s=30, retry_base_s=1000, heartbeat_s=60, now=now)
        ra = datetime.fromisoformat(db.get_job(path, jid)["run_after"])
        delays.append((ra - t0).total_seconds())
    assert delays[0] == pytest.approx(1000, abs=30)
    assert delays[1] == pytest.approx(2000, abs=30)


def test_job_with_future_backoff_is_not_claimed_yet(path, root, rid, fakes, monkeypatch):
    flaky(monkeypatch, 1)
    jid = db.enqueue_regeneration(path, rid)["id"]
    worker.run_once(path, root, "w1", timeout_s=30, retry_base_s=3600, heartbeat_s=60)
    assert worker.run_once(path, root, "w1", timeout_s=30, retry_base_s=3600, heartbeat_s=60) is None
    assert db.get_job(path, jid)["attempts"] == 1


def test_transient_every_attempt_fails_after_max_attempts(path, root, rid, fakes, monkeypatch):
    state = flaky(monkeypatch, 99)
    jid = db.enqueue_regeneration(path, rid)["id"]
    for _ in range(3):
        assert run(path, root) == jid
    assert run(path, root) is None
    j = db.get_job(path, jid)
    assert j["status"] == "failed" and j["attempts"] == 3 and j["finished_at"]
    assert j["error"].startswith("compute: ") and "net down" in j["error"]
    assert state["calls"] == 3
    assert report_status(path, rid) == "failed"
    assert len(actions(path, rid, "job.failed")) == 1
    assert len(actions(path, rid, "job.retry_scheduled")) == 2
    assert len(versions(path, rid)) == 1
    assert staging_dirs(root) == []
    assert not os.path.exists(os.path.join(root, f"reports/{rid}/v2"))


def test_permanent_error_not_retried(path, root, rid, fakes, monkeypatch):
    state = flaky(monkeypatch, 99, lambda: RuntimeError("ArcGIS error 400"))
    jid = db.enqueue_regeneration(path, rid)["id"]
    run(path, root)
    j = db.get_job(path, jid)
    assert j["status"] == "failed" and j["attempts"] == 1 and state["calls"] == 1
    assert j["error"] == "compute: RuntimeError: ArcGIS error 400"


def test_error_message_truncated_to_1000(path, root, rid, fakes, monkeypatch):
    flaky(monkeypatch, 99, lambda: ValueError("x" * 5000))
    jid = db.enqueue_regeneration(path, rid)["id"]
    run(path, root)
    assert len(db.get_job(path, jid)["error"]) == 1000


def test_staging_discarded_when_handler_fails_midway(path, root, rid, fakes, monkeypatch):
    real = generation.report_builder.compute_report

    def write_then_fail(lat, lon, parcel, building, image_dir, **kw):
        real(lat, lon, parcel, building, image_dir, **kw)  # writes map.png into staging
        assert staging_dirs(root) and os.listdir(image_dir)
        raise ValueError("after writing images")

    monkeypatch.setattr(generation.report_builder, "compute_report", write_then_fail)
    jid = db.enqueue_regeneration(path, rid)["id"]
    run(path, root)
    assert db.get_job(path, jid)["status"] == "failed"
    assert staging_dirs(root) == []
    assert sorted(os.listdir(os.path.join(root, "reports", str(rid)))) == ["v1"]


# --- timeout ---------------------------------------------------------------------------------

def test_timeout_fails_job_quickly_and_disarms_alarm(path, root, rid, monkeypatch):
    def slow(job, ctx):
        ctx.progress("compute", 1, 3)
        open(os.path.join(ctx.staging, "images", "partial.png"), "wb").write(b"x")
        time.sleep(5)

    monkeypatch.setitem(worker.HANDLERS, "regenerate_report", slow)
    jid = db.enqueue_regeneration(path, rid)["id"]
    sql(path, "UPDATE jobs SET max_attempts = 1 WHERE id = ?", (jid,))
    t0 = time.monotonic()
    worker.run_once(path, root, "w1", timeout_s=0.2, retry_base_s=0, heartbeat_s=60)
    assert time.monotonic() - t0 < 2
    j = db.get_job(path, jid)
    assert j["status"] == "failed" and "timed out after 0.2s" in j["error"]
    assert j["error"].startswith("compute: ")
    assert report_status(path, rid) == "failed"
    assert signal.getitimer(signal.ITIMER_REAL)[0] == 0
    assert staging_dirs(root) == []


def test_timeout_is_retried_when_attempts_remain(path, root, rid, monkeypatch):
    monkeypatch.setitem(worker.HANDLERS, "regenerate_report", lambda job, ctx: time.sleep(5))
    jid = db.enqueue_regeneration(path, rid)["id"]
    worker.run_once(path, root, "w1", timeout_s=0.1, retry_base_s=0, heartbeat_s=60)
    j = db.get_job(path, jid)
    assert j["status"] == "queued" and "timed out" in j["error"]


def test_deadline_restores_previous_alarm_handler():
    before = signal.getsignal(signal.SIGALRM)
    with worker._deadline(5):
        pass
    assert signal.getsignal(signal.SIGALRM) == before
    assert signal.getitimer(signal.ITIMER_REAL)[0] == 0


# --- other paths -----------------------------------------------------------------------------

def test_unknown_job_type_fails_permanently(path, root, rid):
    sql(path, "INSERT INTO jobs (type, report_id, status, created_at) VALUES "
              "('mystery', ?, 'queued', '2026-01-01T00:00:00+00:00')", (rid,))
    jid = sql(path, "SELECT id FROM jobs")[0][0]
    before = report_status(path, rid)
    assert run(path, root) == jid
    j = db.get_job(path, jid)
    assert j["status"] == "failed" and j["attempts"] == 1
    assert "unknown job type" in j["error"] and "mystery" in j["error"]
    assert report_status(path, rid) == before  # only a regeneration changes the status


def test_lease_lost_mid_job_writes_nothing(path, root, rid, fakes, monkeypatch):
    jid = db.enqueue_regeneration(path, rid)["id"]
    real = generation.report_builder.compute_report

    def steal(*a, **k):
        out = real(*a, **k)
        sql(path, "UPDATE jobs SET heartbeat_at = '2000-01-01T00:00:00+00:00' WHERE id = ?", (jid,))
        db.sweep_stale_jobs(path, "2020-01-01T00:00:00+00:00")
        return out

    monkeypatch.setattr(generation.report_builder, "compute_report", steal)
    run(path, root)
    j = db.get_job(path, jid)
    assert j["status"] == "queued"  # requeued by the sweep, not clobbered by the worker
    assert len(versions(path, rid)) == 1
    assert staging_dirs(root) == []
    assert not os.path.exists(os.path.join(root, f"reports/{rid}/v2"))


def test_heartbeat_thread_refreshes_lease(path, root, rid, monkeypatch):
    seen = []

    def handler(job, ctx):
        sql(path, "UPDATE jobs SET heartbeat_at = '2000-01-01T00:00:00+00:00' WHERE id = ?", (job["id"],))
        time.sleep(0.5)
        seen.append(db.get_job(path, job["id"])["heartbeat_at"])
        raise GenerationError("stop")

    monkeypatch.setitem(worker.HANDLERS, "regenerate_report", handler)
    db.enqueue_regeneration(path, rid)
    worker.run_once(path, root, "w1", timeout_s=30, retry_base_s=0, heartbeat_s=0.05)
    assert seen[0] > "2000"


def test_main_once_runs_one_job_and_exits(path, root, rid, fakes, monkeypatch, tmp_path):
    monkeypatch.setattr(worker.config, "DATABASE", path)
    monkeypatch.setattr(worker.config, "STORAGE_DIR", root)
    jid = db.enqueue_regeneration(path, rid)["id"]
    worker.main(["--once"])
    assert db.get_job(path, jid)["status"] == "succeeded"


def test_main_sweeps_stale_jobs(path, root, rid, monkeypatch):
    monkeypatch.setattr(worker.config, "DATABASE", path)
    monkeypatch.setattr(worker.config, "STORAGE_DIR", root)
    monkeypatch.setitem(worker.HANDLERS, "regenerate_report",
                        lambda job, ctx: (_ for _ in ()).throw(GenerationError("stop")))
    jid = db.enqueue_regeneration(path, rid)["id"]
    db.claim_next_job(path, "dead-worker")
    sql(path, "UPDATE jobs SET heartbeat_at = '2000-01-01T00:00:00+00:00' WHERE id = ?", (jid,))
    worker.main(["--once"])
    j = db.get_job(path, jid)
    assert j["attempts"] == 2 and j["status"] == "failed" and j["error"].endswith(": stop")


def test_timeout_inside_real_generation_fails_job_instead_of_becoming_a_note(
        path, root, rid, fakes, monkeypatch):
    # report_builder turns a failed Street View lookup into a note via `except Exception`;
    # the timeout must not be swallowed there.
    fakes.streetview.fetch_streetview_image.side_effect = lambda *a, **k: time.sleep(5)
    jid = db.enqueue_regeneration(path, rid)["id"]
    sql(path, "UPDATE jobs SET max_attempts = 1 WHERE id = ?", (jid,))
    t0 = time.monotonic()
    worker.run_once(path, root, "w1", timeout_s=0.2, retry_base_s=0, heartbeat_s=60)
    assert time.monotonic() - t0 < 2
    j = db.get_job(path, jid)
    assert j["status"] == "failed" and "timed out after 0.2s" in j["error"]
    assert report_status(path, rid) == "failed"
    assert len(versions(path, rid)) == 1
    assert signal.getitimer(signal.ITIMER_REAL)[0] == 0
    assert staging_dirs(root) == []
