"""Tests for scripts/smoke_test.py, the staging deploy's end-to-end check."""
import json

import pytest

from scripts import smoke_test


class FakeResponse:
    def __init__(self, body, status_code=200, method="GET", url="http://test"):
        self._body, self.status_code = body, status_code
        self.content = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.text = self.content.decode(errors="replace")
        self.url = url
        self.request = type("Request", (), {"method": method})()

    def json(self):
        return self._body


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
            return FakeResponse(self._job(job_id, "sync_project_source" if job_id == 1 else "x"))
        if url.endswith("/api/v1/reports"):
            return FakeResponse({"data": [{"id": 7}], "meta": {"total": 55}})
        if url.endswith("/api/v1/reports/7/export"):
            return FakeResponse(self.pdf)
        return FakeResponse({}, status_code=404, url=url)

    def post(self, url, json=None):
        self.calls.append(("POST", url, json))
        if url.endswith("/api/v1/projects"):
            return FakeResponse({"id": 3, "active_job": {"id": 1}}, 201, "POST", url)
        if url.endswith("/api/v1/reports/7/regenerate"):
            return FakeResponse({"id": 2}, 202, "POST", url)
        return FakeResponse({}, 404, "POST", url)


def test_smoke_test_runs_the_eagle_cove_flow():
    deployment = FakeDeployment()
    smoke_test.run("http://staging/", session=deployment)
    method, url, body = deployment.calls[1]
    assert (method, url, body["source"]) == ("POST", "http://staging/api/v1/projects", "eagle_cove_ha")
    assert ("GET", "http://staging/api/v1/reports/7/export", {"format": "pdf"}) in deployment.calls


def test_smoke_test_reports_a_failed_job():
    with pytest.raises(smoke_test.SmokeError, match="job 1 .* failed: locate: boom"):
        smoke_test.run("http://staging", session=FakeDeployment(job_status="failed"))


def test_smoke_test_rejects_a_non_pdf_download():
    with pytest.raises(smoke_test.SmokeError, match="not a PDF"):
        smoke_test.run("http://staging", session=FakeDeployment(pdf=b"<html>"))
