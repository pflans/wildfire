import json
import os
import subprocess
import sys

import app as app_module

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMMITTED_SPEC = os.path.join(ROOT, "frontend", "openapi.json")


def test_committed_frontend_spec_matches_the_api():
    """The frontend's typed client is generated from frontend/openapi.json; keep it current."""
    live = app_module.app.test_client().get("/api/v1/openapi.json").get_json()
    with open(COMMITTED_SPEC) as f:
        committed = json.load(f)
    assert committed == live, "frontend/openapi.json is stale: run `npm run gen:api` in frontend/"


def test_dump_script_writes_the_spec(tmp_path):
    out = tmp_path / "openapi.json"
    env = {k: v for k, v in os.environ.items() if k != "DATABASE"}
    result = subprocess.run(
        [sys.executable, os.path.join(ROOT, "scripts", "dump_openapi.py"), str(out)],
        cwd=tmp_path, env=env, capture_output=True, text=True, check=True,
    )
    assert "paths" in result.stdout
    spec = json.loads(out.read_text())
    assert spec["info"]["title"] == "Wildfire Report Management API"
    assert "/api/v1/health" in spec["paths"]
    # The script uses a throwaway database, never one in the working directory.
    assert not any(p.suffix == ".db" for p in tmp_path.iterdir())
