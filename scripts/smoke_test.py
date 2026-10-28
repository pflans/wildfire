"""End-to-end smoke test of a running deployment (web app plus worker), over HTTP.

Creates the Eagle Cove project, waits for its sync job, generates one report, and downloads
its PDF. Run it against a throwaway database: an Eagle Cove property can only be in one
project, so on a database that already has the Eagle Cove project the new one comes up empty.

    python scripts/smoke_test.py http://localhost:5050
"""
import argparse
import sys
import time
from datetime import datetime, timezone

import requests


class SmokeError(Exception):
    pass


def _check(response, expected):
    if response.status_code != expected:
        raise SmokeError(f"{response.request.method} {response.url} returned "
                         f"{response.status_code}: {response.text[:500]}")
    return response


def wait_until_up(session, base, timeout_s, poll_s=2):
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            if session.get(f"{base}/api/v1/health", timeout=5).status_code == 200:
                return
        except requests.ConnectionError:
            pass
        if time.monotonic() > deadline:
            raise SmokeError(f"{base} did not come up within {timeout_s}s")
        time.sleep(poll_s)


def wait_for_job(session, base, job_id, timeout_s, poll_s=3):
    """Poll the job until it succeeds. Raise if it fails or the timeout passes."""
    deadline = time.monotonic() + timeout_s
    while True:
        job = _check(session.get(f"{base}/api/v1/jobs/{job_id}"), 200).json()
        if job["status"] == "succeeded":
            return job
        if job["status"] == "failed":
            raise SmokeError(f"job {job_id} ({job['type']}) failed: {job['error']}")
        if time.monotonic() > deadline:
            raise SmokeError(f"job {job_id} ({job['type']}) still {job['status']} after "
                             f"{timeout_s}s; is the worker running?")
        time.sleep(poll_s)


def run(base, timeout_s=600, session=None):
    session = session or requests.Session()
    base = base.rstrip("/")
    name = f"Smoke test {datetime.now(timezone.utc).isoformat(timespec='seconds')}"
    wait_until_up(session, base, 60)

    project = _check(session.post(f"{base}/api/v1/projects",
                                json={"name": name, "source": "eagle_cove_ha"}), 201).json()
    print(f"created project {project['id']}; waiting for sync job {project['active_job']['id']}")
    wait_for_job(session, base, project["active_job"]["id"], timeout_s)

    reports = _check(session.get(f"{base}/api/v1/reports",
                                 params={"project_id": project["id"], "per_page": 1, "sort": "id"}),
                       200).json()
    if not reports["data"]:
        raise SmokeError(f"project {project['id']} has no reports after its sync")
    report_id = reports["data"][0]["id"]
    print(f"project has {reports['meta']['total']} reports; generating report {report_id}")

    job = _check(session.post(f"{base}/api/v1/reports/{report_id}/regenerate", json={}), 202).json()
    wait_for_job(session, base, job["id"], timeout_s)

    pdf = _check(session.get(f"{base}/api/v1/reports/{report_id}/export",
                             params={"format": "pdf"}, timeout=180), 200)
    if not pdf.content.startswith(b"%PDF"):
        raise SmokeError(f"report {report_id} export is not a PDF: {pdf.content[:100]!r}")
    print(f"downloaded report {report_id} PDF ({len(pdf.content)} bytes)")


def main(argv=None):
    parser = argparse.ArgumentParser(description="End-to-end smoke test of a deployment.")
    parser.add_argument("base_url", help="e.g. http://localhost:5050")
    parser.add_argument("--timeout", type=float, default=600, help="Seconds to wait per job")
    args = parser.parse_args(argv)
    try:
        run(args.base_url, args.timeout)
    except (SmokeError, requests.RequestException) as exc:
        print(f"smoke test failed: {exc}", file=sys.stderr)
        return 1
    print("smoke test passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
