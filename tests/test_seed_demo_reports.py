import importlib.util
import os

import pytest

import app as app_module

SCRIPT = os.path.join(os.path.dirname(__file__), "..", "scripts", "seed_demo_reports.py")


@pytest.fixture(scope="module")
def seed_module():
    spec = importlib.util.spec_from_file_location("seed_demo_reports", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def list_all(db_path):
    client = app_module.create_app({"DATABASE": db_path, "TESTING": True}).test_client()
    resp = client.get("/api/v1/reports?status=draft,queued,generating,ready,failed,archived"
                      "&per_page=100&sort=id")
    items = resp.get_json()["data"]
    for item in items:
        item.pop("created_at"), item.pop("updated_at")
    return items, client


def test_seed_300_reports(seed_module, tmp_path):
    db_path = str(tmp_path / "demo.db")
    assert seed_module.main(["--db", db_path, "--count", "300"]) == 0

    items, client = list_all(db_path)
    counts = client.get("/api/v1/reports/counts").get_json()
    assert sum(counts["statuses"].values()) == 300
    for status in ("ready", "failed", "draft", "archived"):
        assert counts["statuses"][status] >= 1
    assert counts["statuses"]["queued"] + counts["statuses"]["generating"] >= 1
    assert {i["project_id"] for i in items} == {1, 2, 3}
    failed = [i for i in items if i["status"] == "failed"]
    assert failed and all(i["last_error"] for i in failed)
    assert all(i["last_error"] is None for i in items if i["status"] != "failed")


def test_seed_is_deterministic_and_refuses_existing_db(seed_module, tmp_path):
    first, second = str(tmp_path / "a.db"), str(tmp_path / "b.db")
    assert seed_module.main(["--db", first, "--count", "60"]) == 0
    assert seed_module.main(["--db", second, "--count", "60"]) == 0
    assert list_all(first)[0] == list_all(second)[0]

    assert seed_module.main(["--db", first, "--count", "60"]) == 1
    assert seed_module.main(["--db", first, "--count", "60", "--force"]) == 0
