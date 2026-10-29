"""The prompt regression script (#176): each check against good and bad sample outputs, the
report selection, and a full run with a fake client (no API calls)."""
import copy
import json
import os
from types import SimpleNamespace

import pytest

import ai_prompts
import report_render
from projects_support import api_app, path, root, storage_dir  # noqa: F401  (fixtures)
from scripts import ai_regression as reg
from scripts.generate_fixture_report import ATTRIBUTES as FIXTURE_ATTRS
from test_ai_edit import LOCATIONS, echo
from test_export_api import add_version


def examples(function):
    return [copy.deepcopy(e) for e in ai_prompts.load_examples(function)]


SUMMARIES = [e for e in examples("summary") if e["input"]["rating"]["band"] != "Not Determinable"]


@pytest.mark.parametrize("example", examples("edit-findings"), ids=lambda e: e["_source"][:30])
def test_published_edit_examples_pass(example):
    assert [e for _name, e in reg.edit_checks(example["input"], example["output"]) if e] == []


@pytest.mark.parametrize("example", SUMMARIES, ids=lambda e: e["_source"][:30])
def test_published_summary_examples_pass(example):
    assert [e for _name, e in reg.summary_checks(example["input"], example["output"]) if e] == []


def edit_sample():
    return examples("edit-findings")[0]


def summary_sample():
    return copy.deepcopy(SUMMARIES[0])


def test_schema_failure_skips_the_other_checks():
    sample = edit_sample()
    del sample["output"]["flags"]
    assert reg.edit_checks(sample["input"], sample["output"]) == [
        ("schema", "at (root): 'flags' is a required property")]
    sample = summary_sample()
    sample["output"]["conclusion"] = ""
    [(name, error)] = reg.summary_checks(sample["input"], sample["output"])
    assert name == "schema" and "conclusion" in error


def test_round_trip_failure_skips_the_number_check():
    sample = edit_sample()
    sample["output"]["items"].reverse()
    checks = dict(reg.edit_checks(sample["input"], sample["output"]))
    assert "differ" in checks["id round-trip"] and checks["numbers kept"] == "not run"


def test_numbers_kept():
    sample = edit_sample()
    item = next(i for i in sample["input"]["items"] if reg.ai_edit._numbers(i["finding"]))
    out = next(i for i in sample["output"]["items"] if i["id"] == item["id"])
    number = sorted(reg.ai_edit._numbers(item["finding"]))[0]
    out["finding"] = out["finding"].replace(number, "several")
    assert reg.check_numbers(sample["input"], sample["output"]) == \
        f"response changes the numbers in item {item['id']} finding"


def test_numbers_kept_rejects_added_numbers_and_filled_blanks():
    sample = edit_sample()
    sample["output"]["items"][0]["finding"] += " Three more trees are located within 12 feet."
    assert "changes the numbers" in reg.check_numbers(sample["input"], sample["output"])
    sample = edit_sample()
    sample["input"]["items"][0]["recommendation"] = ""
    sample["output"]["items"][0]["recommendation"] = "Remove the shrubs."
    assert "adds text to the blank" in reg.check_numbers(sample["input"], sample["output"])


@pytest.mark.parametrize("text,found", [
    ("Wild fire risk is present.", "'Wild fire'"),
    ("Install a wild-fire barrier.", "'Wild fire'"),
    ("Use non-combustible mulch.", "'non-combustible'"),
    ("Remove the shrubs near your deck.", "'you'"),
    ("The owner must thin the oak.", "'must'"),
    ("The home has a low moderate rating.", "'Low Moderate'"),
    ("Use non\u2011combustible mulch.", "'non-combustible'"),
    ("Remove the shrubs yourself.", "'you'"),
    ("We recommend thinning our oak.", "'we', 'our'"),
])
def test_banned_phrases(text, found):
    assert reg.check_banned(["Fine text.", text]) == f"uses {found}"


def test_banned_phrases_pass_house_style():
    assert reg.check_banned(["Use noncombustible ground cover to reduce wildfire exposure. "
                             "Mustard plants and youthful aspen are present."]) is None


def test_band_and_opener():
    sample = summary_sample()
    sample["output"]["rating_band"] = "High"
    assert reg.check_band(sample["input"], sample["output"]) == \
        f"rating_band 'High', input band {sample['input']['rating']['band']!r}"
    sample["output"]["conclusion"] = sample["output"]["conclusion"].replace("residence", "home", 1)
    assert reg.check_opener(sample["input"], sample["output"]) == \
        "conclusion does not open with the standard sentence"


def test_score_not_stated():
    sample = summary_sample()
    total = sample["input"]["rating"]["total"]
    sample["output"]["overall_risk"]["strengths"] += f" The home has a rating of {total}."
    assert reg.check_score(sample["input"], sample["output"]) == f"states the score {total}"
    # Still a stated score when the same number is also a distance in the input.
    sample["input"]["notes"].append(f"Firewood is stacked {total} feet from the home.")
    assert reg.check_score(sample["input"], sample["output"]) == f"states the score {total}"


def test_section_score_not_stated():
    sample = summary_sample()
    zone_2 = sample["input"]["scores"]["zone_2"]
    sample["output"]["conclusion"] += f" Zone 2 scored {zone_2} points."
    assert reg.check_score(sample["input"], sample["output"]) == f"states the score {zone_2}"
    sample = summary_sample()
    total = sample["input"]["rating"]["total"]
    for text in (f" The home is rated {total}.", f" A {total}-point rating."):
        sample["output"]["conclusion"] = summary_sample()["output"]["conclusion"] + text
        assert reg.check_score(sample["input"], sample["output"]) == f"states the score {total}"


def test_numbers_grounded():
    sample = summary_sample()
    assert reg.check_grounded(sample["input"], sample["output"]) is None
    sample["output"]["overall_risk"]["improvements"] += " A shed is located 47 feet away."
    assert reg.check_grounded(sample["input"], sample["output"]) == \
        "states numbers not in the input: 47"


def test_lengths():
    sample = summary_sample()
    output = sample["output"]
    output["overall_risk"] = {"strengths": "The property benefits from rock siding.",
                              "improvements": "Areas for improvement include firewood."}
    assert reg.check_overall_length(output) == "11 words, expected 35-80"
    output["overall_risk"]["improvements"] += " word" * 70
    assert reg.check_overall_length(output) == "81 words, expected 35-80"
    output["conclusion"] = report_render.conclusion_opening("low")
    assert reg.check_conclusion_length(output) == "21 words, expected 70-110"


def test_example_addresses():
    found = reg.example_addresses()
    assert "10230nsummitviewdr" in found and "3416wsnowtopct" in found


def test_example_addresses_fail_closed(monkeypatch):
    monkeypatch.setattr(reg.ai_prompts, "load_examples",
                        lambda function, version=None: [{"_source": "Report DC 12 Elk Cir."}])
    with pytest.raises(ValueError, match="no address found"):
        reg.example_addresses()


@pytest.fixture
def reports(path, root):
    """Three reports: Moderate in phase 1, Low in phase 2, and one at an example's address."""
    rows = [("1-4", "Moderate", "PARK CITY | 1 ELK RD"), ("2-7", "Low", "PARK CITY | 2 ELK RD"),
            ("1-5", "Low", "PARK CITY | 10230 N SUMMIT VIEW DR")]
    ids = []
    for n, (building, band, address) in enumerate(rows, 1):
        attrs = {**FIXTURE_ATTRS, "BuildingID": building, "risk_rate": band, "UTAddPtID": address}
        ids.append(add_version(path, root, n, attrs=attrs,
                               locations_of_concern_json=json.dumps(LOCATIONS))[0])
    return ids


def test_select_reports_skips_examples(path, reports):
    assert sorted(reg.select_reports(path, 10)) == sorted(reports[:2])
    assert len(reg.select_reports(path, 1)) == 1


class FakeClient:
    """Answers the edit with echo() and the summary with a fixed (too short) text."""

    def __init__(self):
        self.messages = self
        self.calls = []

    def create(self, **params):
        payload = json.loads(params["messages"][0]["content"])
        self.calls.append(payload)
        if "rating" in payload:
            band = payload["rating"]["band"]
            output = {"rating_band": band,
                      "overall_risk": {"strengths": "The property benefits from rock siding.",
                                       "improvements": "Areas for improvement include firewood."},
                      "conclusion": report_render.conclusion_opening(band)}
        else:
            output = echo(payload)
        return SimpleNamespace(stop_reason="end_turn",
                               content=[SimpleNamespace(type="text", text=json.dumps(output))])


def test_main_writes_results_and_fails_on_a_failed_check(path, reports, tmp_path, capsys):
    client = FakeClient()
    code = reg.main(["--db", path, "--report", str(reports[0]), "--out", str(tmp_path)], client)
    assert code == 1
    [run_dir] = os.listdir(tmp_path / "ai-regression")
    results = json.loads((tmp_path / "ai-regression" / run_dir / "results.json").read_text())
    [record] = results["records"]
    assert all(e is None for _name, e in record["edit"]["checks"])
    checks = dict(record["summary"]["checks"])
    assert checks["overall risk length"] and checks["conclusion opener"] is None
    # The summary is written from the polished edit output.
    assert client.calls[1]["items"][0]["finding"] == record["edit"]["output"]["items"][0]["finding"]
    out = capsys.readouterr().out
    assert f"{reports[0]:>8}  edit     PASS" in out and "summary  FAIL" in out
    assert "overall risk length: 11 words, expected 35-80" in out


def test_a_report_without_input_is_a_failed_result(path, reports):
    record = reg.run_report(FakeClient(), path, 999, "v1", None)
    assert record["edit"]["checks"][0][0] == "response"
    assert "NotFoundError" in record["edit"]["checks"][0][1]
    assert record["summary"]["checks"] == record["edit"]["checks"]
