"""End-to-end fixtures: a seeded database, Flask serving the frontend build, the job worker
with faked external services (e2e/fake_worker.py), and headless Chromium.

Needs `npm run build` in frontend/ and `python -m playwright install chromium` first.
Server and worker logs, and a screenshot of each failed test, go to E2E_OUTPUT_DIR (default:
a temporary directory, printed at the end of the run).
"""
import os
import socket
import subprocess
import sys
import time

import pytest
import requests
from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import db  # noqa: E402
import fake_worker  # noqa: E402
import seed_demo_reports  # noqa: E402

DIST_INDEX = os.path.join(ROOT, "frontend", "dist", "index.html")
DEMO_REPORTS = 24
E2E_OBJECTID = 900001
E2E_ADDRESS = "100 E2E Test Way"
E2E_ATTRIBUTES = {
    "OBJECTID": E2E_OBJECTID,
    "UTAddPtID": f"PARK CITY | {E2E_ADDRESS}",
    "ParcelID": "E2E-PARCEL-1",
    "BuildingID": "E2E-BLDG-1",
    "risk_rate": "Moderate",
    "score_z1": 3, "score_z2": 2, "score_z3": 1, "score_str": 4, "score_acc": 2,
}


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_for(url, proc, log_path, timeout_s=30):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            break
        try:
            if requests.get(url, timeout=1).ok:
                return
        except requests.RequestException:
            pass
        time.sleep(0.2)
    with open(log_path, encoding="utf-8") as f:
        raise RuntimeError(f"{url} did not come up. Log:\n{f.read()}")


@pytest.fixture(scope="session")
def output_dir(tmp_path_factory):
    path = os.environ.get("E2E_OUTPUT_DIR") or str(tmp_path_factory.mktemp("e2e-output"))
    os.makedirs(path, exist_ok=True)
    yield path
    print(f"\ne2e logs and failure screenshots: {path}")


@pytest.fixture(scope="session")
def stack(tmp_path_factory, output_dir):
    """Seed a database, start Flask and the worker on it; yields the base URL and the db path."""
    if not os.path.isfile(DIST_INDEX):
        pytest.fail("frontend/dist is missing; run `npm ci && npm run build` in frontend/ first.")

    work = tmp_path_factory.mktemp("e2e")
    db_path = str(work / "e2e.db")
    seed_demo_reports.seed(db_path, DEMO_REPORTS, 15)
    db.upsert_features(
        db_path, "OBJECTID",
        [{"attributes": E2E_ATTRIBUTES, "geometry": {"x": fake_worker.LON, "y": fake_worker.LAT}}],
        "2026-10-01T00:00:00+00:00",
    )
    report_id = db.create_report(db_path, E2E_OBJECTID)

    parcels, footprints = str(work / "parcels.geojson"), str(work / "footprints.geojson")
    fake_worker.write_geojson(parcels, footprints)
    port = _free_port()
    env = {
        **os.environ,
        # Placeholders override any real keys in .env, so a missed fake fails instead of
        # calling a paid API.
        "ARCGIS_CLIENT_ID": "e2e", "ARCGIS_CLIENT_SECRET": "e2e",
        "ARCGIS_FEATURE_LAYER_URL": "https://example.invalid/FeatureServer/0",
        "AZURE_MAPS_KEY": "e2e", "GOOGLE_MAPS_KEY": "e2e", "GPXZ_API_KEY": "e2e",
        "DATABASE": db_path,
        "STORAGE_DIR": str(work / "storage"),
        "PARCELS_GEOJSON_PATH": parcels,
        "BUILDING_FOOTPRINTS_PATH": footprints,
        "FLASK_DEBUG": "0",
        "JOB_POLL_INTERVAL_S": "0.2",
        "JOB_RETRY_BASE_S": "0",
        "PYTHONUNBUFFERED": "1",
    }
    commands = {
        "server": [sys.executable, "-m", "flask", "--app", "app", "run",
                   "--host", "127.0.0.1", "--port", str(port), "--no-reload", "--no-debugger"],
        "worker": [sys.executable, os.path.join(ROOT, "e2e", "fake_worker.py")],
    }
    procs, logs = [], []
    try:
        for name, command in commands.items():
            log_path = os.path.join(output_dir, f"{name}.log")
            log = open(log_path, "w", encoding="utf-8")
            logs.append(log)
            procs.append(subprocess.Popen(command, cwd=ROOT, env=env, stdout=log,
                                          stderr=subprocess.STDOUT))
        base_url = f"http://127.0.0.1:{port}"
        _wait_for(f"{base_url}/api/v1/health", procs[0], os.path.join(output_dir, "server.log"))
        yield {"base_url": base_url, "db_path": db_path, "report_id": report_id}
    finally:
        for proc in procs:
            proc.terminate()
        for proc in procs:
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
        for log in logs:
            log.close()


@pytest.fixture(scope="session")
def browser():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        yield browser
        browser.close()


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    setattr(item, f"rep_{report.when}", report)


@pytest.fixture
def page(browser, stack, output_dir, request):
    context = browser.new_context(base_url=stack["base_url"], accept_downloads=True,
                                  viewport={"width": 1440, "height": 900})
    context.set_default_timeout(15_000)
    page = context.new_page()
    yield page
    if getattr(request.node, "rep_call", None) and request.node.rep_call.failed:
        page.screenshot(path=os.path.join(output_dir, f"{request.node.name}.png"), full_page=True)
    context.close()


@pytest.fixture
def api(stack):
    """A small client for the JSON API, for setup and for checking what the UI did."""
    base = stack["base_url"] + "/api/v1"

    class Api:
        def get(self, path, **kwargs):
            response = requests.get(base + path, timeout=30, **kwargs)
            response.raise_for_status()
            return response.json()

        def post(self, path, body=None):
            response = requests.post(base + path, json=body or {}, timeout=30)
            response.raise_for_status()
            return response.json()

        def wait_for_job(self, job_id, timeout_s=60):
            deadline = time.monotonic() + timeout_s
            while time.monotonic() < deadline:
                job = self.get(f"/jobs/{job_id}")
                if job["status"] not in ("queued", "running"):
                    return job
                time.sleep(0.2)
            raise AssertionError(f"job {job_id} did not finish in {timeout_s}s")

    return Api()
