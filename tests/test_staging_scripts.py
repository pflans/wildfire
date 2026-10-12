"""Tests for the staging deploy scripts: fetch_parcels, backup and smoke_test."""
import json
import sqlite3
import tarfile
from datetime import datetime, timezone

import pytest

from scripts import backup, fetch_parcels, smoke_test


class FakeResponse:
    def __init__(self, body, status_code=200, method="GET", url="http://test"):
        self._body, self.status_code = body, status_code
        self.content = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.text = self.content.decode(errors="replace")
        self.url = url
        self.request = type("Request", (), {"method": method})()

    def json(self):
        return self._body

    def raise_for_status(self):
        assert self.status_code == 200


# --- fetch_parcels ---------------------------------------------------------------------------

def _parcel(n):
    return {"type": "Feature", "id": n, "geometry": None, "properties": {"PARCEL_ID": f"P-{n}"}}


class PagedLayer:
    def __init__(self, total, page_size):
        self.features = [_parcel(n) for n in range(total)]
        self.page_size = page_size
        self.offsets = []

    def get(self, url, params, timeout):
        offset = params["resultOffset"]
        self.offsets.append(offset)
        page = self.features[offset:offset + params["resultRecordCount"]]
        body = {"type": "FeatureCollection", "features": page}
        if offset + len(page) < len(self.features):
            body["properties"] = {"exceededTransferLimit": True}
        return FakeResponse(body)


def test_fetch_parcels_pages_until_the_transfer_limit_clears():
    layer = PagedLayer(total=5, page_size=2)
    features = fetch_parcels.fetch_parcels("http://layer", page_size=2, session=layer)
    assert [f["properties"]["PARCEL_ID"] for f in features] == [f"P-{n}" for n in range(5)]
    assert layer.offsets == [0, 2, 4]


def test_fetch_parcels_raises_on_an_error_reply():
    class Broken:
        def get(self, url, params, timeout):
            return FakeResponse({"error": {"code": 400}})

    with pytest.raises(RuntimeError, match="Parcels query failed"):
        fetch_parcels.fetch_parcels("http://layer", session=Broken())


def test_fetch_parcels_main_skips_an_existing_file(tmp_path, monkeypatch):
    out = tmp_path / "parcels.geojson"
    out.write_text("existing")
    monkeypatch.setattr(fetch_parcels, "fetch_parcels", lambda *a: pytest.fail("downloaded"))
    assert fetch_parcels.main([str(out)]) == 0
    assert out.read_text() == "existing"


def test_fetch_parcels_main_writes_a_feature_collection(tmp_path, monkeypatch):
    out = tmp_path / "nested" / "parcels.geojson"
    monkeypatch.setattr(fetch_parcels, "fetch_parcels", lambda *a: [_parcel(1)])
    assert fetch_parcels.main([str(out)]) == 0
    data = json.loads(out.read_text())
    assert data["type"] == "FeatureCollection"
    assert data["features"] == [_parcel(1)]
    assert not (tmp_path / "nested" / "parcels.geojson.tmp").exists()


# --- backup ----------------------------------------------------------------------------------

def _make_data(tmp_path):
    db_path = tmp_path / "wildfire.db"
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE t (v TEXT)")
    conn.execute("INSERT INTO t VALUES ('kept')")
    conn.commit()
    conn.close()
    storage = tmp_path / "storage"
    (storage / "reports" / "1").mkdir(parents=True)
    (storage / "reports" / "1" / "map.png").write_bytes(b"png")
    return str(db_path), str(storage)


def test_backup_archives_the_database_and_storage(tmp_path):
    db_path, storage = _make_data(tmp_path)
    archive = backup.backup(db_path, storage, str(tmp_path / "backups"))

    extracted = tmp_path / "restored"
    with tarfile.open(archive) as tar:
        tar.extractall(extracted, filter="data")
    rows = sqlite3.connect(extracted / "wildfire.db").execute("SELECT v FROM t").fetchall()
    assert rows == [("kept",)]
    assert (extracted / "storage" / "reports" / "1" / "map.png").read_bytes() == b"png"


def test_backup_keeps_only_the_newest_archives(tmp_path):
    db_path, storage = _make_data(tmp_path)
    dest = str(tmp_path / "backups")
    archives = [
        backup.backup(db_path, storage, dest, keep=2, now=datetime(2026, 1, day, tzinfo=timezone.utc))
        for day in (1, 2, 3)
    ]
    remaining = sorted(p.name for p in (tmp_path / "backups").iterdir())
    assert remaining == [a.rsplit("/", 1)[1] for a in archives[1:]]


def test_backup_main_without_a_database_is_a_no_op(tmp_path):
    assert backup.main([str(tmp_path / "missing.db"), str(tmp_path), str(tmp_path / "b")]) == 0
    assert not (tmp_path / "b").exists()


# --- smoke_test ------------------------------------------------------------------------------

class FakeDeployment:
    """Answers the smoke test's requests the way the web app and a working worker would."""

    def __init__(self, job_status="succeeded", pdf=b"%PDF-1.7 ..."):
        self.job_status, self.pdf = job_status, pdf
        self.calls = []

    def _job(self, job_id, type_):
        return {"id": job_id, "type": type_, "status": self.job_status, "error": "locate: boom"}

    def get(self, url, params=None, timeout=None):
        self.calls.append(("GET", url, params))
        if url.endswith("/api/v1/health"):
            return FakeResponse({"status": "ok"})
        if "/api/v1/jobs/" in url:
            job_id = int(url.rsplit("/", 1)[1])
            return FakeResponse(self._job(job_id, "sync_batch_source" if job_id == 1 else "x"))
        if url.endswith("/api/v1/reports"):
            return FakeResponse({"data": [{"id": 7}], "meta": {"total": 55}})
        if url.endswith("/api/v1/reports/7/export"):
            return FakeResponse(self.pdf)
        return FakeResponse({}, status_code=404, url=url)

    def post(self, url, json=None):
        self.calls.append(("POST", url, json))
        if url.endswith("/api/v1/batches"):
            return FakeResponse({"id": 3, "active_job": {"id": 1}}, 201, "POST", url)
        if url.endswith("/api/v1/reports/7/regenerate"):
            return FakeResponse({"id": 2}, 202, "POST", url)
        return FakeResponse({}, 404, "POST", url)


def test_smoke_test_runs_the_eagle_cove_flow():
    deployment = FakeDeployment()
    smoke_test.run("http://staging/", session=deployment)
    method, url, body = deployment.calls[1]
    assert (method, url, body["source"]) == ("POST", "http://staging/api/v1/batches", "eagle_cove_ha")
    assert ("GET", "http://staging/api/v1/reports/7/export", {"format": "pdf"}) in deployment.calls


def test_smoke_test_reports_a_failed_job():
    with pytest.raises(smoke_test.SmokeError, match="job 1 .* failed: locate: boom"):
        smoke_test.run("http://staging", session=FakeDeployment(job_status="failed"))


def test_smoke_test_rejects_a_non_pdf_download():
    with pytest.raises(smoke_test.SmokeError, match="not a PDF"):
        smoke_test.run("http://staging", session=FakeDeployment(pdf=b"<html>"))
