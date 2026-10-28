"""Batch AI summaries (#174): the estimate, the confirmation, and the ai_summary_batch job with
a mocked Message Batches client."""
import json
from types import SimpleNamespace

import pytest

import ai_batch
import ai_client
import ai_inputs
import ai_prompts
import ai_summary
import config
import db
from projects_support import (  # noqa: F401  (fixtures)
    api_app, client, err, job_result, job_row, path, root, storage_dir,
)
from jobs_support import run
from scripts.generate_fixture_report import ATTRIBUTES as FIXTURE_ATTRS
from test_ai_edit import LOCATIONS
from test_ai_summary import CLOSING, STRENGTHS, summarize
from test_export_api import add_version as _add_version

def add_version(path, root, objectid, **kw):
    return _add_version(path, root, objectid, locations_of_concern_json=json.dumps(LOCATIONS),
                        **kw)


ESTIMATE = "/api/v1/ai/summary/estimate"
BATCH = "/api/v1/ai/summary/batch"
USAGE = dict(input_tokens=900, output_tokens=200, cache_read_input_tokens=4000,
             cache_creation_input_tokens=None)


def message(output):
    return SimpleNamespace(
        stop_reason="end_turn", model=config.AI_MODEL,
        content=[SimpleNamespace(type="text", text=json.dumps(output))],
        usage=SimpleNamespace(**USAGE))


class FakeBatches:
    """messages.batches: answers every request with a valid summary unless `outputs` (by
    report id) says otherwise; stays in_progress for `pending` retrieves."""

    def __init__(self):
        self.requests, self.outputs, self.pending = None, {}, 0

    def create(self, requests):
        self.requests = requests
        return SimpleNamespace(id="msgbatch_1")

    def retrieve(self, batch_id):
        assert batch_id == "msgbatch_1"
        if self.pending:
            self.pending -= 1
            counts = SimpleNamespace(succeeded=1, errored=0, canceled=0, expired=0, processing=2)
            return SimpleNamespace(processing_status="in_progress", request_counts=counts)
        return SimpleNamespace(processing_status="ended")

    def results(self, batch_id):
        for request in self.requests:
            rid = ai_batch.report_id(request["custom_id"])
            payload = json.loads(request["params"]["messages"][0]["content"])
            output = self.outputs.get(rid, summarize(payload))
            if output == "missing":
                continue
            if output == "errored":
                result = SimpleNamespace(type="errored")
            else:
                result = SimpleNamespace(type="succeeded", message=message(output))
                if output == "truncated":
                    result.message = message(summarize(payload))
                    result.message.stop_reason = "max_tokens"
            yield SimpleNamespace(custom_id=request["custom_id"], result=result)


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setattr(config, "AI_ENABLED", True)
    monkeypatch.setattr(config, "AI_MODEL", "claude-sonnet-5-5")
    monkeypatch.setattr(config, "AI_BATCH_POLL_S", -1)
    batches = FakeBatches()
    counted = []

    def count_tokens(**params):
        counted.append(params)
        return SimpleNamespace(input_tokens=len(params["messages"][0]["content"]))

    client = SimpleNamespace(batches=batches, count_tokens=count_tokens, counted=counted)
    monkeypatch.setattr(ai_client, "make_client",
                        lambda: SimpleNamespace(messages=client))
    return client


@pytest.fixture
def rids(path, root):
    """Three home reports; the first has a current summary, the second a stale one."""
    ids = [add_version(path, root, objectid, attrs=FIXTURE_ATTRS)[0] for objectid in (7, 8, 9)]
    for rid, input_hash in ((ids[0], None), (ids[1], "old")):
        payload = ai_summary.current_input(path, rid)
        result = ai_client.AIResult(
            output=summarize(payload), prompt_version=ai_prompts.latest_version("summary"),
            model=config.AI_MODEL, user_message="{}", input_tokens=1, output_tokens=1,
            cache_read_tokens=0, cache_write_tokens=0)
        db.store_ai_summary(path, rid, result, input_hash or ai_inputs.input_hash(payload),
                            ai_summary.output_fields(result.output))
    return ids


def test_estimate_counts_and_skips_current_reports(client, rids, fake):
    body = client.post(ESTIMATE, json={"report_ids": [*rids, 999]}).get_json()

    assert body["report_count"] == 2
    assert body["skipped"] == [{"report_id": rids[0], "reason": "current"},
                               {"report_id": 999, "reason": "not_found"}]
    sent = [p for p in fake.counted if p["messages"][0]["content"] != "{}"]
    assert body["input_tokens"] == sum(len(p["messages"][0]["content"]) for p in sent)
    assert sent[0]["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert 0 < body["cost_usd"]["low"] < body["cost_usd"]["high"]
    assert "cached" in body["note"] and body["model"] == "claude-sonnet-5-5"

    forced = client.post(ESTIMATE, json={"report_ids": rids, "force": True}).get_json()
    assert forced["report_count"] == 3 and forced["skipped"] == []

    # all_stale: only reports with a summary that is not current (never forced).
    stale = client.post(ESTIMATE, json={"all_stale": True, "force": True}).get_json()
    assert stale["report_count"] == 1
    assert stale["skipped"] == [{"report_id": rids[0], "reason": "current"}]


def test_estimate_without_a_known_price_has_no_cost(client, rids, fake, monkeypatch):
    monkeypatch.setattr(config, "AI_MODEL", "claude-other")
    body = client.post(ESTIMATE, json={"report_ids": rids}).get_json()
    assert body["report_count"] == 3 and body["cost_usd"] is None


@pytest.mark.parametrize("body", [
    {"report_ids": [1]}, {"report_ids": [1], "confirmed": False},
    {"confirmed": True}, {"report_ids": [1], "all_stale": True, "confirmed": True},
])
def test_batch_needs_confirmation_and_one_selection(client, rids, fake, path, body):
    resp = client.post(BATCH, json=body)
    assert resp.status_code == 422
    assert db.max_ai_result_id(path) == 2 and fake.batches.requests is None


def test_batch_with_nothing_to_send_or_ai_off(client, rids, fake, monkeypatch):
    resp = client.post(BATCH, json={"report_ids": [rids[0]], "confirmed": True})
    assert resp.status_code == 409
    monkeypatch.setattr(config, "AI_ENABLED", False)
    assert client.post(ESTIMATE, json={"all_stale": True}).status_code == 503


def test_batch_stores_valid_results_and_counts_the_invalid_one(client, path, root, rids, fake):
    resp = client.post(BATCH, json={"report_ids": rids, "force": True, "confirmed": True})
    assert resp.status_code == 202
    job_id = resp.get_json()["id"]
    assert client.post(BATCH, json={"report_ids": rids, "force": True,
                                    "confirmed": True}).status_code == 409
    bad = summarize(ai_summary.current_input(path, rids[1])) | {"rating_band": "High"}
    fake.batches.outputs = {rids[1]: bad}
    fake.batches.pending = 1

    assert run(path, root) == job_id  # submits the batch, then waits
    job = job_row(path, job_id)
    assert job["status"] == "queued" and job["attempts"] == 0
    assert json.loads(job["payload_json"])["message_batch_id"] == "msgbatch_1"
    assert len(fake.batches.requests) == 3
    assert run(path, root) == job_id  # still in progress
    assert json.loads(job_row(path, job_id)["progress_json"]) == {
        "stage": "batch", "completed": 1, "total": 3}
    assert run(path, root) == job_id  # ended: results are stored

    job = client.get(f"/api/v1/jobs/{job_id}").get_json()
    assert job["status"] == "succeeded"
    report = job["result"]["run_report"]
    assert report["failures"][0]["report_id"] == rids[1]
    assert "rating_band" in report["failures"][0]["error"]
    assert {k: report[k] for k in ("processed", "skipped", "failed", "input_tokens",
                                   "output_tokens", "cache_read_tokens", "cache_write_tokens",
                                   "total_tokens", "cache_hit_rate")} == {
        "processed": 2, "skipped": 0, "failed": 1, "input_tokens": 2700, "output_tokens": 600,
        "cache_read_tokens": 12000, "cache_write_tokens": 0, "total_tokens": 15300,
        "cache_hit_rate": round(12000 / 14700, 4)}
    for rid, fresh in zip(rids, (True, False, True)):
        result = client.get(f"/api/v1/reports/{rid}/ai/summary").get_json()["result"]
        assert result["stale"] is (rid == rids[1])
        assert (result["result_id"] > 2) is fresh
    assert client.get(f"/api/v1/reports/{rids[2]}/ai/summary").get_json()["result"][
        "conclusion"]["text"].endswith(CLOSING)
    assert STRENGTHS in db.list_ai_fields(path, rids[2])["summary:strengths"]["text"]


def test_errored_request_and_report_changed_while_running(client, path, root, rids, fake):
    resp = client.post(BATCH, json={"report_ids": rids[1:], "confirmed": True})
    job_id = resp.get_json()["id"]
    fake.batches.outputs = {rids[1]: "errored"}
    run(path, root)
    add_version(path, root, 9, attrs={**FIXTURE_ATTRS, "comments": "New note."})
    run(path, root)

    report = job_result(path, job_id)["run_report"]
    assert (report["processed"], report["failed"], report["skipped"]) == (0, 2, 0)
    assert [f["error"] for f in report["failures"]] == [
        "request errored", "the report changed while the batch ran"]
    assert report["input_tokens"] == 900


def test_number_check_truncation_and_missing_results_fail(client, path, root, rids, fake):
    add_version(path, root, 10, attrs=FIXTURE_ATTRS)
    rid4 = rids[-1] + 1
    resp = client.post(BATCH, json={"report_ids": [*rids, rid4], "force": True,
                                    "confirmed": True})
    job_id = resp.get_json()["id"]
    numbers = summarize(ai_summary.current_input(path, rids[0]))
    numbers["conclusion"] += " The score is 87."
    fake.batches.outputs = {rids[0]: numbers, rids[1]: "truncated", rids[2]: "missing"}
    run(path, root)
    run(path, root)

    report = job_result(path, job_id)["run_report"]
    assert (report["processed"], report["failed"]) == (1, 3)
    errors = {f["report_id"]: f["error"] for f in report["failures"]}
    assert "87" in errors[rids[0]] and "max_tokens" in errors[rids[1]]
    assert errors[rids[2]] == "no result returned"
    assert db.max_ai_result_id(path) == 3


def test_input_failing_the_schema_is_never_sent(client, path, root, rids, fake):
    add_version(path, root, 9, attrs={**FIXTURE_ATTRS, "score_z3": -5})
    body = client.post(ESTIMATE, json={"report_ids": [rids[2]]}).get_json()
    assert body["report_count"] == 0
    assert body["skipped"] == [{"report_id": rids[2], "reason": "invalid_input"}]
    assert client.post(BATCH, json={"report_ids": [rids[2]],
                                    "confirmed": True}).status_code == 409
