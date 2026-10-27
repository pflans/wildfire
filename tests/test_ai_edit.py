"""AI edit of findings and notes (#170): the ai_edit job with a mocked AI client, the review
API (accept and revert), the first-generation trigger and the rendered report."""
import json

import pytest

import ai_client
import ai_edit
import config
import db
import generation
import report_render
from batches_support import (  # noqa: F401  (fixtures)
    api_app, client, err, job_result, job_row, path, root, run_until_idle, storage_dir,
)
from jobs_support import fake_services, run, seed_report, sql
from scripts.generate_fixture_report import ATTRIBUTES as FIXTURE_ATTRS
from test_export_api import add_version

EDIT = "/api/v1/reports/{}/ai/edit"
LOCATIONS = [
    {"id": "p-1", "kind": "polygon", "number": 1, "label": "Polygon 1",
     "findings": "lots of dead pine needles under deck", "recommendations": None, "photos": []},
    {"id": "m-1", "kind": "marker", "number": 1, "label": "Marker 1",
     "findings": "firewood stacked agianst house", "recommendations": "move it 30 ft away",
     "photos": []},
]


def polish(text):
    return f"Polished: {text}" if text else text


def echo(payload):
    """A valid edit output for payload: every text polished, one flag."""
    return {
        "items": [{key: item[key] for key in ("id", "type", "number")}
                  | {"finding": polish(item["finding"]),
                     "recommendation": polish(item["recommendation"])}
                  for item in payload["items"]],
        "notes": [{"id": n["id"], "text": polish(n["text"])} for n in payload["notes"]],
        "flags": [{"id": "p-1", "issue": "Polygon 1 has no recommendation."}],
    }


@pytest.fixture
def ai(monkeypatch):
    """AI enabled, with ai_client.run replaced; `calls` records each payload and `mutate`
    changes the output before it is returned."""
    monkeypatch.setattr(config, "AI_ENABLED", True)
    state = {"calls": [], "mutate": None}

    def fake_run(function, payload, version=None, **kw):
        state["calls"].append(payload)
        output = echo(payload)
        if state["mutate"]:
            state["mutate"](output)
        return ai_client.AIResult(
            output=output, prompt_version=version, model=config.AI_MODEL,
            user_message=json.dumps(payload, indent=2), input_tokens=900, output_tokens=200,
            cache_read_tokens=4000, cache_write_tokens=0)

    monkeypatch.setattr(generation.ai_client, "run", fake_run)
    return state


@pytest.fixture
def rid(path, root):
    report_id, _ = add_version(path, root, 7, attrs=FIXTURE_ATTRS,
                               locations_of_concern_json=json.dumps(LOCATIONS))
    return report_id


def run_edit(client, path, root, rid, **body):
    resp = client.post(EDIT.format(rid), json=body)
    assert resp.status_code == 202, resp.get_json()
    assert run(path, root) == resp.get_json()["id"]
    return job_row(path, resp.get_json()["id"])


def preview(client, rid):
    return client.get(f"/api/v1/reports/{rid}/versions/1/preview/").get_data(as_text=True)


def test_run_saves_a_result_for_review(client, path, root, rid, ai):
    job = run_edit(client, path, root, rid)

    assert job["status"] == "succeeded"
    assert db.get_report_summary(path, rid)["status"] == "ready"  # an AI job keeps it ready
    body = client.get(EDIT.format(rid)).get_json()
    result = body["result"]
    assert body["job"]["id"] == job["id"] and body["enabled"] is True
    assert result["status"] == "pending_review" and result["stale"] is False
    assert result["flags"] == [{"id": "p-1", "issue": "Polygon 1 has no recommendation."}]
    marker = result["items"][1]
    assert (marker["id"], marker["type"], marker["number"]) == ("m-1", "marker", 1)
    assert marker["finding"]["original"] == "firewood stacked agianst house"
    assert marker["finding"]["polished"] == "Polished: firewood stacked agianst house"
    assert marker["finding"]["text"] == marker["finding"]["original"]  # nothing accepted yet
    assert marker["finding"]["state"] == "human" and not marker["finding"]["accepted"]
    assert [n["id"] for n in result["notes"]] == ["comments", "recommendations"]
    # Scores are read-only context for the AI, never part of its output.
    assert "scores" in ai["calls"][0] and "scores" not in result


@pytest.mark.parametrize("mutate", [
    lambda out: out["items"][0].update(number=2),
    lambda out: out["items"].pop(),
    lambda out: out["items"].append(dict(out["items"][0], id="p-9")),
    lambda out: out["items"].reverse(),
    lambda out: out["notes"].pop(),
    lambda out: out["items"][1].update(recommendation="Move it at least 10 feet away."),
    lambda out: out["items"][0].update(recommendation="Create a fuel break."),
], ids=["changed", "missing", "extra", "reordered", "missing-note", "number", "blank"])
def test_round_trip_mismatch_fails_the_job_and_saves_nothing(client, path, root, rid, ai,
                                                            mutate):
    ai["mutate"] = mutate
    job = run_edit(client, path, root, rid)

    assert job["status"] == "failed" and "response" in job["error"]
    assert sql(path, "SELECT COUNT(*) FROM ai_results")[0][0] == 0
    assert client.get(EDIT.format(rid)).get_json()["result"] is None


def test_accept_writes_polished_text_and_revert_restores_it(client, path, root, rid, ai):
    run_edit(client, path, root, rid)
    result_id = client.get(EDIT.format(rid)).get_json()["result"]["result_id"]
    assert "firewood stacked agianst house" in preview(client, rid)

    body = client.post(EDIT.format(rid) + "/accept", json={"result_id": result_id}).get_json()

    marker = body["result"]["items"][1]
    assert marker["finding"]["text"] == "Polished: firewood stacked agianst house"
    assert marker["finding"]["state"] == "ai" and marker["finding"]["accepted"]
    assert db.get_ai_result(path, result_id)["status"] == "accepted"
    stored = db.list_ai_fields(path, rid)["item:m-1:finding"]
    assert stored["original_text"] == "firewood stacked agianst house"  # the original is kept
    assert set(db.list_ai_fields(path, rid)) == {
        "item:p-1:finding", "item:p-1:recommendation", "item:m-1:finding",
        "item:m-1:recommendation", "note:comments", "note:recommendations"}
    html = preview(client, rid)
    assert "Polished: firewood stacked agianst house" in html
    assert "Polished: move it 30 ft away" in html
    assert "Polished: " + FIXTURE_ATTRS["recommendations"] in html

    body = client.post(EDIT.format(rid) + "/revert",
                       json={"fields": ["item:m-1:finding"]}).get_json()

    finding = body["result"]["items"][1]["finding"]
    assert finding["text"] == "firewood stacked agianst house" and finding["state"] == "human"
    html = preview(client, rid)
    assert "firewood stacked agianst house" in html and "Polished: firewood" not in html
    assert "Polished: move it 30 ft away" in html


def test_edit_text_of_accepted_fields(client, path, root, rid, ai):
    run_edit(client, path, root, rid)
    result_id = client.get(EDIT.format(rid)).get_json()["result"]["result_id"]
    client.post(EDIT.format(rid) + "/accept",
                json={"result_id": result_id, "fields": ["item:m-1:finding"]})

    body = client.post(EDIT.format(rid) + "/text",
                       json={"texts": {"item:m-1:finding": "Firewood is stacked by the house."}})

    assert body.status_code == 200
    finding = body.get_json()["result"]["items"][1]["finding"]
    assert finding["text"] == "Firewood is stacked by the house."
    assert finding["state"] == "ai-edited-by-human"
    assert finding["polished"] == "Polished: firewood stacked agianst house"
    assert "Firewood is stacked by the house." in preview(client, rid)
    # Only accepted fields have report text to change.
    err(client.post(EDIT.format(rid) + "/text", json={"texts": {"note:comments": "x"}}), 422)
    err(client.post(EDIT.format(rid) + "/text", json={"texts": {}}), 422)
    err(client.post(EDIT.format(999) + "/text", json={"texts": {"note:comments": "x"}}), 404)


def test_accept_single_fields(client, path, root, rid, ai):
    run_edit(client, path, root, rid)
    result_id = client.get(EDIT.format(rid)).get_json()["result"]["result_id"]

    resp = client.post(EDIT.format(rid) + "/accept",
                       json={"result_id": result_id, "fields": ["note:comments"]})

    assert resp.status_code == 200
    assert set(db.list_ai_fields(path, rid)) == {"note:comments"}
    err(client.post(EDIT.format(rid) + "/accept",
                    json={"result_id": result_id, "fields": ["score_z1"]}), 422)
    err(client.post(EDIT.format(rid) + "/accept", json={"result_id": result_id + 1}), 404)
    err(client.post(EDIT.format(rid) + "/revert", json={"fields": ["note:nope"]}), 422)


def test_same_input_is_not_sent_again_unless_forced(client, path, root, rid, ai):
    run_edit(client, path, root, rid)
    job = run_edit(client, path, root, rid)
    assert len(ai["calls"]) == 1 and job_result(path, job["id"])["skipped"] is True

    job = run_edit(client, path, root, rid, force=True)
    assert len(ai["calls"]) == 2 and job_result(path, job["id"])["skipped"] is False


def test_run_needs_ai_and_a_version(client, path, root, rid, monkeypatch):
    monkeypatch.setattr(config, "AI_ENABLED", False)
    err(client.post(EDIT.format(rid)), 503)
    monkeypatch.setattr(config, "AI_ENABLED", True)
    err(client.post(EDIT.format(rid + 1)), 404)
    draft = db.create_report(path, 99)
    err(client.post(EDIT.format(draft)), 409)
    assert client.get(EDIT.format(draft)).get_json()["result"] is None


def test_first_generation_queues_one_edit(path, root, ai, monkeypatch):
    fake_services(monkeypatch)
    report_id = seed_report(path, root, objectid=3, with_version=False)

    db.enqueue_regeneration(path, report_id)
    run_until_idle(path, root)
    db.enqueue_regeneration(path, report_id)
    run_until_idle(path, root)

    jobs = sql(path, "SELECT type, status FROM jobs WHERE report_id = ? ORDER BY id",
               (report_id,))
    assert [tuple(j) for j in jobs] == [
        ("regenerate_report", "succeeded"), ("ai_edit", "succeeded"),
        ("regenerate_report", "succeeded")]
    assert len(ai["calls"]) == 1


def test_first_generation_queues_nothing_without_ai(path, root, monkeypatch):
    monkeypatch.setattr(config, "AI_ENABLED", False)
    fake_services(monkeypatch)
    report_id = seed_report(path, root, objectid=3, with_version=False)

    db.enqueue_regeneration(path, report_id)
    run_until_idle(path, root)

    jobs = sql(path, "SELECT type FROM jobs WHERE report_id = ?", (report_id,))
    assert [j["type"] for j in jobs] == ["regenerate_report"]


def test_check_facts_keeps_numbers_in_other_words():
    payload = {"items": [{"id": "m-1", "type": "marker", "number": 1,
                          "finding": "2 dead trees w/in 30ft", "recommendation": ""}],
               "notes": [{"id": "comments", "text": "about 1,000 sq ft of brush"}]}
    output = {"items": [{"id": "m-1", "type": "marker", "number": 1,
                         "finding": "Two dead trees within 30 feet; 2 in total.",
                         "recommendation": ""}],
              "notes": [{"id": "comments", "text": "About 1000 square feet of brush."}]}
    ai_edit.check_facts(payload, output)


def test_render_falls_back_when_the_assessor_text_changed():
    attrs = {"comments": "old note", "recommendations": "keep"}
    report = {"locations_of_concern": [dict(LOCATIONS[1])]}
    fields = {
        "note:comments": {"original_text": "older note", "text": "AI note"},
        "note:recommendations": {"original_text": "keep", "text": "AI keep"},
        "item:m-1:finding": {"original_text": "firewood stacked agianst house",
                             "text": "Firewood is stacked against the house."},
    }

    attrs, report = report_render.apply_ai_fields(fields, attrs, report)

    assert attrs == {"comments": "old note", "recommendations": "AI keep"}
    location = report["locations_of_concern"][0]
    assert location["findings"] == "Firewood is stacked against the house."
    assert location["recommendations"] == "move it 30 ft away"
