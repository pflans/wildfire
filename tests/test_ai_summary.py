"""AI summary (#171): the ai_summary job with a mocked AI client, the first-summary rule,
staleness, the prompt snapshot, hand edits and the rendered report."""
import json

import pytest

import ai_client
import ai_summary
import config
import db
import generation
import report_render
from projects_support import (  # noqa: F401  (fixtures)
    api_app, client, err, job_result, job_row, path, root, storage_dir,
)
from jobs_support import run, sql
from scripts.generate_fixture_report import ATTRIBUTES as FIXTURE_ATTRS
from test_ai_edit import EDIT, LOCATIONS, echo, preview
from test_export_api import add_version

SUMMARY = "/api/v1/reports/{}/ai/summary"
STRENGTHS = "The property benefits from rock siding throughout."
IMPROVEMENTS = "Areas for improvement include firewood stacked against the house."
CLOSING = "Implementation of the recommendations can help maintain the low ignition vulnerability."


def summarize(payload):
    """A valid summary output for payload."""
    band = payload["rating"]["band"]
    return {
        "rating_band": band,
        "overall_risk": {"strengths": STRENGTHS, "improvements": IMPROVEMENTS},
        "conclusion": report_render.conclusion_opening(band) + " " + CLOSING,
    }


@pytest.fixture
def ai(monkeypatch):
    """AI enabled, with ai_client.run replaced; `calls` records (function, payload) and
    `mutate` changes a summary output before it is returned."""
    monkeypatch.setattr(config, "AI_ENABLED", True)
    state = {"calls": [], "mutate": None}

    def fake_run(function, payload, version=None, **kw):
        state["calls"].append((function, payload))
        output = echo(payload) if function == "edit-findings" else summarize(payload)
        if function == "summary" and state["mutate"]:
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


def summary_calls(ai):
    return [payload for function, payload in ai["calls"] if function == "summary"]


def post_job(client, path, root, url, **body):
    resp = client.post(url, json=body)
    assert resp.status_code == 202, resp.get_json()
    assert run(path, root) == resp.get_json()["id"]
    return job_row(path, resp.get_json()["id"])


def accept_edit(client, path, root, rid, fields=None):
    """Run an AI edit and accept it (all fields, or the given ones)."""
    post_job(client, path, root, EDIT.format(rid), force=True)
    result_id = client.get(EDIT.format(rid)).get_json()["result"]["result_id"]
    body = {"result_id": result_id} | ({"fields": fields} if fields else {})
    assert client.post(EDIT.format(rid) + "/accept", json=body).status_code == 200


def test_first_accepted_edit_queues_one_summary(client, path, root, rid, ai):
    accept_edit(client, path, root, rid, ["note:comments"])
    assert run(path, root) is not None  # the queued ai_summary job

    accept_edit(client, path, root, rid)  # a later accept never regenerates
    assert run(path, root) is None

    jobs = sql(path, "SELECT type FROM jobs WHERE report_id = ? ORDER BY id", (rid,))
    assert [j["type"] for j in jobs].count("ai_summary") == 1
    assert len(summary_calls(ai)) == 1
    # The summary was written from the accepted (polished) note.
    assert summary_calls(ai)[0]["notes"][0].startswith("Polished: ")
    body = client.get(SUMMARY.format(rid)).get_json()
    assert body["result"]["stale"] is True  # the second accept changed the input
    assert body["result"]["strengths"]["text"] == STRENGTHS
    assert body["result"]["strengths"]["state"] == "stale"


def test_summary_is_shown_at_once_and_template_text_appears_once(client, path, root, rid, ai):
    html = preview(client, rid)
    assert STRENGTHS not in html and "well-maintained roof" not in html

    job = post_job(client, path, root, SUMMARY.format(rid))

    assert job["status"] == "succeeded"
    body = client.get(SUMMARY.format(rid)).get_json()["result"]
    assert body["stale"] is False and body["rating_band"] == "Moderate"
    assert {body[k]["state"] for k in ("strengths", "improvements", "conclusion")} == {"ai"}
    html = preview(client, rid)
    for text in (STRENGTHS, IMPROVEMENTS, CLOSING, "The home appears to be at",
                 "The residence evaluated in this assessment exhibits moderate",
                 "Wildfire risk cannot be fully eliminated",
                 "This report is based on a visual evaluation"):
        assert html.count(text) == 1, text
    assert html.index("The home appears to be at") < html.index(STRENGTHS)
    assert html.index(CLOSING) < html.index("Wildfire risk cannot be fully eliminated")


@pytest.mark.parametrize("mutate", [
    lambda out: out.update(rating_band="High"),
    lambda out: out.update(conclusion="The residence evaluated in this assessment exhibits "
                                      "high wildfire ignition vulnerability."),
    lambda out: out["overall_risk"].update(improvements="The total score of 19 is moderate."),
    lambda out: out.update(conclusion=out["conclusion"] + " Keep trees 15 feet apart."),
], ids=["band", "opening", "score", "distance"])
def test_band_mismatch_fails_the_job_and_saves_nothing(client, path, root, rid, ai, mutate):
    ai["mutate"] = mutate
    job = post_job(client, path, root, SUMMARY.format(rid))

    assert job["status"] == "failed" and "response" in job["error"]
    assert sql(path, "SELECT COUNT(*) FROM ai_results")[0][0] == 0
    assert client.get(SUMMARY.format(rid)).get_json()["result"] is None


def test_input_change_marks_stale_without_a_call(client, path, root, rid, ai):
    post_job(client, path, root, SUMMARY.format(rid))
    sent = summary_calls(ai)[0]

    # A new version with a changed score.
    add_version(path, root, 7, attrs={**FIXTURE_ATTRS, "score_z1": 9},
                locations_of_concern_json=json.dumps(LOCATIONS))
    body = client.get(SUMMARY.format(rid)).get_json()

    assert body["result"]["stale"] is True
    assert len(summary_calls(ai)) == 1 and run(path, root) is None
    assert STRENGTHS in client.get(f"/api/v1/reports/{rid}/versions/2/preview/").get_data(
        as_text=True)  # a stale summary still shows
    # The prompt is the stored snapshot, not rebuilt from the changed report.
    prompt = client.get(SUMMARY.format(rid) + "/prompt").get_json()
    assert prompt["payload"] == sent and prompt["prompt_version"] == "v1"
    assert json.loads(prompt["user_message"]) == sent
    assert "You are the report writer" in prompt["system_prompt"]
    assert "{{examples}}" not in prompt["system_prompt"]


def test_same_input_is_not_sent_again_unless_forced(client, path, root, rid, ai):
    post_job(client, path, root, SUMMARY.format(rid))
    job = post_job(client, path, root, SUMMARY.format(rid))
    assert len(summary_calls(ai)) == 1 and job_result(path, job["id"])["skipped"] is True

    job = post_job(client, path, root, SUMMARY.format(rid), force=True)
    assert len(summary_calls(ai)) == 2 and job_result(path, job["id"])["skipped"] is False


def test_hand_edit_through_the_report_fields(client, path, root, rid, ai):
    url = f"/api/v1/reports/{rid}"
    err(client.patch(url, json={"overrides": {"summary_strengths": "Mine."}}), 422)
    post_job(client, path, root, SUMMARY.format(rid))

    fields = client.patch(url, json={"overrides": {"summary_strengths": "Mine."}}).get_json()

    strengths = fields["fields"]["summary_strengths"]
    assert strengths["value"] == "Mine." and strengths["source"] == STRENGTHS
    assert strengths["overridden"] is True and strengths["origin"] == "ai"
    body = client.get(SUMMARY.format(rid)).get_json()["result"]
    assert body["strengths"]["state"] == "ai-edited-by-human"
    assert "Mine." in preview(client, rid) and STRENGTHS not in preview(client, rid)
    assert not db.list_overrides(path, rid)  # kept in ai_fields, not as an override

    strengths = client.patch(url, json={"overrides": {"summary_strengths": None}}).get_json()[
        "fields"]["summary_strengths"]
    assert strengths["value"] == STRENGTHS and strengths["overridden"] is False


def test_prompt_and_run_errors(client, path, root, rid, ai, monkeypatch):
    err(client.get(SUMMARY.format(rid) + "/prompt"), 404)
    err(client.get(SUMMARY.format(rid + 1)), 404)
    project_id = db.create_project(path, "Lots", template="vacant_land")
    sql(path, "UPDATE reports SET project_id = ? WHERE id = ?", (project_id, rid))
    err(client.post(SUMMARY.format(rid)), 409)  # only home reports have a summary
    monkeypatch.setattr(config, "AI_ENABLED", False)
    err(client.post(SUMMARY.format(rid)), 503)


def test_zone_distances_and_input_numbers_are_allowed():
    payload = {"rating": {"band": "Low"}, "notes": ["Rock siding."], "items": [
        {"finding": "firewood 3 ft from the house", "recommendation": ""}],
        "checklist": [{"item": "Vents lack 1/8\" inch metal screening"}]}
    output = summarize(payload)
    output["overall_risk"]["improvements"] = (
        "Firewood 3 ft from the house and vents without 1/8 inch screening in the 0-5 foot zone.")
    ai_summary.check_output(payload, output)


def test_summary_is_hidden_when_the_band_changes(client, path, root, rid, ai):
    post_job(client, path, root, SUMMARY.format(rid))
    add_version(path, root, 7, attrs={**FIXTURE_ATTRS, "risk_rate": "High"},
                locations_of_concern_json=json.dumps(LOCATIONS))

    html = client.get(f"/api/v1/reports/{rid}/versions/2/preview/").get_data(as_text=True)

    assert STRENGTHS not in html and CLOSING not in html
    assert "exhibits high wildfire ignition vulnerability" in html
    assert STRENGTHS in preview(client, rid)  # version 1 still has the summary's band


def test_not_determinable_report_gets_no_summary(client, path, root, ai):
    report_id, _ = add_version(path, root, 8,
                               attrs={**FIXTURE_ATTRS, "risk_rate": "Not Determinable"},
                               locations_of_concern_json=json.dumps(LOCATIONS))
    job = post_job(client, path, root, SUMMARY.format(report_id))

    assert job["status"] == "failed" and "Not Determinable" in job["error"]
    assert summary_calls(ai) == []


@pytest.mark.parametrize("risk_rate,shown", [
    ("High", True), (" high ", True), ("Extreme", False), ("", False), (None, False)])
def test_summary_shows_only_for_its_exact_band(risk_rate, shown):
    fields = {f"summary:{key}": {"text": "x"} for key in report_render.SUMMARY_KEYS}
    assert (report_render.summary_texts(fields, "High", risk_rate) is not None) is shown
