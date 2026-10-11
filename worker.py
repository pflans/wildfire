"""Background job worker: `python -m worker [--once]`.

Polls the SQLite `jobs` table (D4), claims one job at a time, and runs its handler with a
heartbeat, a wall-clock timeout, and retry with backoff. Never imports `app`.
Run more processes for more concurrency; the claim is atomic.
"""
import argparse
import logging
import os
import signal
import socket
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import requests

import config
import db
import generation
import storage
from generation import GenerationError, JobContext, TransientError

log = logging.getLogger("worker")

HANDLERS = generation.HANDLERS
MAX_ERROR_LEN = 1000


class JobTimeout(BaseException):
    """The job exceeded its wall-clock limit.

    A BaseException so the `except Exception` blocks in report generation, which turn
    failed lookups into notes, cannot swallow it.
    """


def is_transient(exc):
    """True when retrying might succeed (network trouble, timeouts, 429/5xx, DB lock)."""
    if isinstance(exc, (TransientError, JobTimeout, requests.ConnectionError, requests.Timeout)):
        return True
    if isinstance(exc, requests.HTTPError):
        status = getattr(exc.response, "status_code", None)
        return status is not None and (status == 429 or status >= 500)
    if isinstance(exc, sqlite3.OperationalError):
        message = str(exc).lower()
        return "locked" in message or "busy" in message
    return False


@contextmanager
def _deadline(timeout_s):
    """Raise JobTimeout in the main thread after timeout_s seconds (SIGALRM)."""
    usable = (
        timeout_s
        and hasattr(signal, "setitimer")
        and threading.current_thread() is threading.main_thread()
    )
    if not usable:
        if timeout_s:
            log.warning("cannot arm a timeout off the main thread; relying on the stale sweep")
        yield
        return

    def on_alarm(signum, frame):
        raise JobTimeout(f"timed out after {timeout_s}s")

    previous = signal.signal(signal.SIGALRM, on_alarm)
    signal.setitimer(signal.ITIMER_REAL, timeout_s, 1.0)  # re-fire every 1s until disarmed
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


class _Heartbeat:
    """Refreshes the job's lease every `interval_s` on a daemon thread."""

    def __init__(self, db_path, job_id, worker_id, interval_s):
        self.db_path, self.job_id, self.worker_id = db_path, job_id, worker_id
        self.interval_s = interval_s
        self.lost = threading.Event()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread.ident is not None:  # never started when the job type is unknown
            self._thread.join(timeout=5)

    def _run(self):
        while not self._stop.wait(self.interval_s):
            try:
                db.heartbeat_job(self.db_path, self.job_id, self.worker_id)
            except db.ConflictError:
                self.lost.set()
                return
            except Exception:
                log.exception("heartbeat failed for job %s", self.job_id)


def _format_error(stage, exc):
    if isinstance(exc, (GenerationError, JobTimeout, TransientError)):
        message = f"{stage}: {exc}"
    else:
        message = f"{stage}: {type(exc).__name__}: {exc}"
    return message[:MAX_ERROR_LEN]


def run_once(db_path, storage_root, worker_id, *, timeout_s, retry_base_s, heartbeat_s, now=None):
    """Claim one due job and run it to a terminal or retry state. Returns its id, or None."""
    now = now or datetime.now(timezone.utc)
    job = db.claim_next_job(db_path, worker_id, now=now.isoformat())
    if job is None:
        return None
    job_id = job["id"]
    state = {"stage": "claim"}
    staging = None
    heartbeat = _Heartbeat(db_path, job_id, worker_id, heartbeat_s)
    try:
        handler = HANDLERS.get(job["type"])
        if handler is None:
            db.fail_job(db_path, job_id, worker_id, f"unknown job type {job['type']}",
                        actor=db.SYSTEM_WORKER)
            return job_id
        if job["report_id"] is None:
            staging = storage.batch_staging_dir(
                storage_root, job["batch_id"] or 0, job_id, job["attempts"]
            )
        else:
            staging = storage.staging_dir(storage_root, job["report_id"], job_id, job["attempts"])

        def progress(stage, completed, total):
            if heartbeat.lost.is_set():
                raise db.ConflictError(f"Job {job_id} lost its lease.")
            state["stage"] = stage
            db.heartbeat_job(
                db_path, job_id, worker_id,
                progress={"stage": stage, "completed": completed, "total": total},
            )

        ctx = JobContext(db_path=db_path, storage_root=storage_root, staging=staging,
                         progress=progress)
        heartbeat.start()
        try:
            with _deadline(timeout_s):
                handler(job, ctx)
        except db.ConflictError:
            log.warning("job %s: lease lost; discarding its work", job_id)
        except (Exception, JobTimeout) as exc:
            log.exception("job %s failed at %s", job_id, state["stage"])
            retry_at = None
            if is_transient(exc):
                retry_at = (
                    datetime.now(timezone.utc) + timedelta(
                        seconds=retry_base_s * 2 ** (job["attempts"] - 1))
                ).isoformat()
            try:
                db.fail_job(db_path, job_id, worker_id, _format_error(state["stage"], exc),
                            retry_at=retry_at, actor=db.SYSTEM_WORKER)
            except db.ConflictError:
                log.warning("job %s: lease lost before the failure was recorded", job_id)
    finally:
        heartbeat.stop()
        if staging:
            storage.discard(staging)
    return job_id


def main(argv=None):
    parser = argparse.ArgumentParser(prog="worker", description="Wildfire report job worker")
    parser.add_argument("--once", action="store_true", help="run at most one job, then exit")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

    worker_id = f"{socket.gethostname()}:{os.getpid()}"
    db.init_db(config.DATABASE)
    stopping = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    signal.signal(signal.SIGINT, lambda *_: stopping.set())
    log.info("worker %s started", worker_id)

    while not stopping.is_set():
        swept = db.sweep_stale_jobs(
            config.DATABASE,
            (datetime.now(timezone.utc) - timedelta(seconds=config.JOB_STALE_AFTER_S)).isoformat(),
        )
        if swept:
            log.warning("requeued or failed stale jobs: %s", swept)
        ran = run_once(
            config.DATABASE, os.path.abspath(config.STORAGE_DIR), worker_id,
            timeout_s=config.JOB_TIMEOUT_S, retry_base_s=config.JOB_RETRY_BASE_S,
            heartbeat_s=config.JOB_HEARTBEAT_S,
        )
        if args.once:
            break
        if ran is None:
            stopping.wait(config.JOB_POLL_INTERVAL_S)
    log.info("worker %s stopped", worker_id)


if __name__ == "__main__":
    main()
