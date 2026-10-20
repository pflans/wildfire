import copy

import pytest

import ai_client
import ai_inputs
import locations_of_concern

ATTRS = {
    "risk_rate": "Moderate",
    "score_acc": 2, "score_str": 1, "score_z1": 5, "score_z2": 3, "score_z3": 0,
    "ac_encroach": 1, "ac_overhang": 1, "ac_address": 0,
    "st_gutters": 1, "st_roofgood": 0,
    "z1_mulch": 2, "z1_comb_veg": 3, "z1_firewood": 0,
    "z2_ladder": 3,
    "comments": " Fiber cement siding. Ski run to the east. ",
    "recommendations": "",
}
REPORT = {
    "locations_of_concern": [
        {"id": "polygon-7", "kind": "polygon", "number": 1, "label": "Polygon 1",
         "findings": "Fuel type: Gamble Oak. dense oak", "recommendations": None, "photos": []},
        {"id": "marker-3", "kind": "marker", "number": 2, "label": "Marker 2",
         "findings": "woodpile by deck", "recommendations": "move it 30ft", "photos": []},
    ],
}
ACCEPTED = [
    {"id": "polygon-7", "type": "polygon", "number": 1, "finding": "Dense Gambel oak.",
     "recommendation": "", "notes": "x"},
    {"id": "marker-3", "type": "marker", "number": 2, "finding": "Firewood is stored by the deck.",
     "recommendation": "Relocate firewood at least 30 feet from the home."},
]


def _edit(attrs=ATTRS, report=REPORT, **kwargs):
    payload = ai_inputs.build_edit_input(attrs, report, **kwargs)
    ai_client.check_input(payload, "edit-findings")
    return payload


def _summary(attrs=ATTRS, report=REPORT, items=ACCEPTED, **kwargs):
    payload = ai_inputs.build_summary_input(attrs, report, items, **kwargs)
    ai_client.check_input(payload, "summary")
    return payload


def test_edit_input_with_items():
    payload = _edit()
    assert payload["scores"] == {
        "site_access": 2, "structural": 1, "zone_1": 5, "zone_2": 3, "zone_3": 0,
        "total": 11, "band": "Moderate",
    }
    assert payload["slope"] == "10-20°"
    assert payload["checklist"] == [
        {"section": "site_access", "item": "Driveway access width is compromised by vegetation encroachment.",
         "severity": None, "points": 1, "present": True},
        {"section": "structural", "item": "Gutters contain combustible debris",
         "severity": None, "points": 1, "present": True},
        {"section": "zone_1", "item": "Bark mulch or other combustible ground cover present",
         "severity": "Moderate", "points": 2, "present": True},
        {"section": "zone_1", "item": "Combustible landscaping vegetation present",
         "severity": "High", "points": 3, "present": True},
        {"section": "zone_2", "item": "Significant ladder fuels present (shrubs beneath tree canopies)",
         "severity": "High", "points": 3, "present": True},
    ]
    assert payload["items"] == [
        {"id": "polygon-7", "type": "polygon", "number": 1,
         "finding": "Fuel type: Gamble Oak. dense oak", "recommendation": ""},
        {"id": "marker-3", "type": "marker", "number": 2,
         "finding": "woodpile by deck", "recommendation": "move it 30ft"},
    ]
    assert payload["notes"] == [{"id": "comments", "text": "Fiber cement siding. Ski run to the east."}]


def test_edit_input_with_no_items_or_record():
    payload = _edit(report={"locations_of_concern": []})
    assert payload["items"] == []
    empty = _edit(attrs={}, report=None)
    assert empty["items"] == [] and empty["checklist"] == [] and empty["slope"] is None
    assert empty["scores"]["structural"] is None
    assert empty["scores"]["band"] == "Not Determinable"


def test_eagle_cove_checklist_counts_inverted_items():
    attrs = {"score_str": 1, "st_roof_intact": 0, "st_vents_no_screen": 0, "ac_slope_score": 2,
             "z3_crowns": 1}
    payload = _edit(attrs=attrs, profile="eagle_cove")
    assert payload["slope"] == "20-30°"
    assert payload["checklist"] == [
        {"section": "structural", "item": "Roof coverings damaged or not intact",
         "severity": None, "points": 1, "present": True},
        {"section": "zone_3", "item": "Tree crowns lack adequate horizontal spacing",
         "severity": "Low", "points": 1, "present": True},
    ]


def test_overrides_are_applied_first():
    payload = _edit(overrides={"z1_comb_veg": 0, "risk_rate": "Low", "comments": "Edited."})
    assert payload["scores"]["zone_1"] == 2
    assert payload["scores"]["band"] == "Low"
    assert [entry["item"] for entry in payload["checklist"]].count(
        "Combustible landscaping vegetation present") == 0
    assert payload["notes"] == [{"id": "comments", "text": "Edited."}]


@pytest.mark.parametrize("risk_rate, total, band", [
    ("HIGH", 11, "High"), ("Extreme", 11, "High"), (None, 11, "Low"), ("other", 20, "Moderate"),
])
def test_band_from_risk_rate_else_total(risk_rate, total, band):
    attrs = {**ATTRS, "risk_rate": risk_rate, "score_z3": ATTRS["score_z3"] + total - 11}
    assert _edit(attrs=attrs)["scores"]["band"] == band


def test_summary_input_uses_accepted_items():
    payload = _summary()
    assert payload["rating"] == {"band": "Moderate", "total": 11}
    assert payload["scores"]["zone_1"] == 5
    assert all("present" not in entry for entry in payload["checklist"])
    assert payload["items"][0] == {"id": "polygon-7", "type": "polygon", "number": 1,
                                   "finding": "Dense Gambel oak.", "recommendation": ""}
    assert payload["notes"] == ["Fiber cement siding. Ski run to the east."]
    polished = _summary(accepted_notes=[{"id": "comments", "text": "Polished."}])
    assert polished["notes"] == ["Polished."]


def test_summary_input_no_items():
    assert _summary(report={"locations_of_concern": []}, items=[])["items"] == []


def test_summary_input_not_determinable():
    attrs = {**ATTRS, "risk_rate": "Not Determinable", "score_str": None}
    payload = _summary(attrs=attrs, limitation="Home under remodel.", observed_band="Moderate")
    assert payload["rating"] == {
        "band": "Not Determinable", "total": None,
        "observed_vegetation_site_access_band": "Moderate", "limitation": "Home under remodel.",
    }
    assert payload["scores"]["structural"] is None
    assert "limitation" not in _summary(limitation="ignored")["rating"]


def test_location_id_falls_back_to_kind_and_number():
    assert locations_of_concern.location_id({"kind": "marker", "number": 4}) == "marker-n4"
    assert locations_of_concern.location_id({"id": "marker-9", "kind": "marker", "number": 4}) == "marker-9"
    old = {"locations_of_concern": [{k: v for k, v in loc.items() if k != "id"}
                                    for loc in REPORT["locations_of_concern"]]}
    assert [item["id"] for item in _edit(report=old)["items"]] == ["polygon-n1", "marker-n2"]


def test_hash_ignores_key_order():
    payload = _summary()
    reordered = dict(reversed(list(payload.items())))
    reordered["rating"] = dict(reversed(list(payload["rating"].items())))
    assert ai_inputs.input_hash(reordered) == ai_inputs.input_hash(payload)
    assert len(ai_inputs.input_hash(payload)) == 64


@pytest.mark.parametrize("change", [
    lambda a, r, i: a.update(score_z2=4),
    lambda a, r, i: a.update(z1_mulch=1),
    lambda a, r, i: a.update(comments="Different note."),
    lambda a, r, i: a.update(risk_rate="High"),
    lambda a, r, i: i[1].update(finding="Changed text."),
])
def test_hash_changes_with_any_input(change):
    attrs, report, items = copy.deepcopy(ATTRS), copy.deepcopy(REPORT), copy.deepcopy(ACCEPTED)
    before = ai_inputs.input_hash(_summary(attrs, report, items))
    change(attrs, report, items)
    assert ai_inputs.input_hash(_summary(attrs, report, items)) != before


def test_edit_hash_changes_with_item_text():
    report = copy.deepcopy(REPORT)
    before = ai_inputs.input_hash(_edit(report=report))
    report["locations_of_concern"][1]["recommendations"] = "Move it."
    assert ai_inputs.input_hash(_edit(report=report)) != before
