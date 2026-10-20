import copy

import pytest

import ai_client
import ai_inputs

ATTRS = {
    "OBJECTID": 7,
    "risk_rate": "Moderate",
    "comments": "Fiber cement siding. Ski run to the north.",
    "score_acc": 2, "score_str": 3, "score_z1": 3, "score_z2": 5, "score_z3": 2,
    "ac_encroach": 1, "ac_overhang": 1, "ac_address": 0,
    "st_gutters": 1, "st_roofgood": 0, "st_valleys": 1, "st_garagegap": 1,
    "z1_mulch": 3, "z1_comb_veg": 0,
    "z2_ladder": 2, "z2_crowns": 3, "z2_firewood": None,
    "z3_contveg": 2,
}
LOCATIONS = [
    {"id": "polygon-8", "kind": "polygon", "number": 1, "label": "Polygon 1",
     "findings": "Fuel type: Gamble Oak. Dense oak.", "recommendations": None, "photos": []},
    {"id": "marker-5", "kind": "marker", "number": 2, "label": "Marker 2",
     "findings": "Woodpile on deck", "recommendations": "Move woodpile", "photos": []},
]
REPORT = {"locations_of_concern": LOCATIONS}


def _edit(attrs=ATTRS, report=REPORT, **kwargs):
    return ai_inputs.build_edit_input(attrs, report, **kwargs)


def _summary(attrs=ATTRS, report=REPORT, items=None, **kwargs):
    if items is None:
        items = _edit(attrs, report, **{k: kwargs[k] for k in ("profile", "overrides") if k in kwargs})["items"]
    return ai_inputs.build_summary_input(attrs, report, items, **kwargs)


def test_edit_input_from_a_report_with_items():
    payload = _edit()
    ai_client.check_input(payload, "edit-findings")

    assert payload["scores"] == {
        "site_access": 2, "structural": 3, "zone_1": 3, "zone_2": 5, "zone_3": 2,
        "total": 15, "band": "Moderate",
    }
    assert payload["slope"] == "10-20°"
    assert payload["checklist"] == [
        {"section": "site_access", "item": "Driveway access width is compromised by vegetation encroachment.",
         "severity": None, "points": 1, "present": True},
        {"section": "structural", "item": "Gutters contain combustible debris", "severity": None, "points": 1, "present": True},
        {"section": "structural", "item": "Roof valleys contain leaf and needle litter", "severity": None, "points": 1, "present": True},
        {"section": "structural", "item": "Garage door gaps visible along sides and bottom", "severity": None, "points": 1, "present": True},
        {"section": "zone_1", "item": "Bark mulch or other combustible ground cover present", "severity": "High", "points": 3, "present": True},
        {"section": "zone_2", "item": "Significant ladder fuels present (shrubs beneath tree canopies)", "severity": "Moderate", "points": 2, "present": True},
        {"section": "zone_2", "item": "Tree crowns lack adequate horizontal spacing", "severity": "High", "points": 3, "present": True},
        {"section": "zone_3", "item": "Continuous vegetation without openings present", "severity": "Moderate", "points": 2, "present": True},
    ]
    assert payload["items"] == [
        {"id": "polygon-8", "type": "polygon", "number": 1,
         "finding": "Fuel type: Gamble Oak. Dense oak.", "recommendation": ""},
        {"id": "marker-5", "type": "marker", "number": 2,
         "finding": "Woodpile on deck", "recommendation": "Move woodpile"},
    ]
    assert payload["notes"] == [{"id": "comments", "text": "Fiber cement siding. Ski run to the north."}]


def test_edit_input_without_items_or_notes():
    attrs = {**ATTRS, "comments": "  "}
    payload = _edit(attrs, None)
    ai_client.check_input(payload, "edit-findings")
    assert payload["items"] == []
    assert payload["notes"] == []


def test_unevaluated_scores_are_null():
    attrs = {key: value for key, value in ATTRS.items() if key not in ("score_str", "ac_overhang")}
    payload = _edit(attrs)
    ai_client.check_input(payload, "edit-findings")
    assert payload["scores"]["structural"] is None
    assert payload["slope"] is None


def test_older_locations_get_ids_from_type_and_number():
    report = {"locations_of_concern": [{k: v for k, v in loc.items() if k != "id"} for loc in LOCATIONS]}
    assert [item["id"] for item in _edit(report=report)["items"]] == ["polygon-n1", "marker-n2"]


def test_eagle_cove_counts_an_inverted_item_by_its_points():
    attrs = {"risk_rate": "Low", "score_acc": 3, "score_str": 1, "st_roof_intact": 0,
             "ac_slope_score": 3, "z1_comb_landscape": 1}
    payload = _edit(attrs, None, profile="eagle_cove")
    ai_client.check_input(payload, "edit-findings")
    assert payload["slope"] == ">30°"
    assert payload["checklist"] == [
        {"section": "structural", "item": "Roof coverings damaged or not intact", "severity": None, "points": 1, "present": True},
        {"section": "zone_1", "item": "Combustible landscaping vegetation present", "severity": "Low", "points": 1, "present": True},
    ]


def test_overrides_are_applied_before_building():
    payload = _summary(overrides={"z1_mulch": 0, "risk_rate": "Low", "comments": "Edited note."})
    assert payload["scores"]["zone_1"] == 0
    assert payload["rating"] == {"band": "Low", "total": 12}
    assert all(item["item"] != "Bark mulch or other combustible ground cover present"
               for item in payload["checklist"])
    assert payload["notes"] == ["Edited note."]


def test_summary_input_from_accepted_items():
    accepted = [{**item, "finding": f"Polished {item['number']}.", "notes": "dropped"} for item in _edit()["items"]]
    payload = _summary(items=accepted, accepted_notes=["Polished note."])
    ai_client.check_input(payload, "summary")

    assert payload["rating"] == {"band": "Moderate", "total": 15}
    assert payload["scores"] == {"site_access": 2, "structural": 3, "zone_1": 3, "zone_2": 5, "zone_3": 2}
    assert payload["checklist"][0] == {
        "section": "site_access", "item": "Driveway access width is compromised by vegetation encroachment.",
        "severity": None, "points": 1,
    }
    assert [item["finding"] for item in payload["items"]] == ["Polished 1.", "Polished 2."]
    assert "notes" not in payload["items"][0]
    assert payload["notes"] == ["Polished note."]


def test_summary_input_without_items():
    payload = _summary(report=None, items=[])
    ai_client.check_input(payload, "summary")
    assert payload["items"] == []


def test_not_determinable_rating():
    attrs = {**ATTRS, "risk_rate": "not determinable", "score_str": None}
    payload = _summary(attrs, limitation="Home under remodel.", observed_band="Moderate")
    ai_client.check_input(payload, "summary")
    assert payload["rating"] == {
        "band": "Not Determinable", "total": None,
        "limitation": "Home under remodel.", "observed_vegetation_site_access_band": "Moderate",
    }


@pytest.mark.parametrize(("risk_rate", "band"), [("HIGH", "High"), ("Extreme", "Moderate"), (None, "Moderate")])
def test_band_falls_back_to_the_total_score(risk_rate, band):
    assert _summary({**ATTRS, "risk_rate": risk_rate})["rating"]["band"] == band


def test_summary_without_a_band_is_rejected():
    with pytest.raises(ValueError, match="no rating band"):
        _summary({"risk_rate": "Unknown"}, report=None, items=[])


def test_hash_ignores_key_order():
    payload = _edit()
    reordered = {key: payload[key] for key in reversed(list(payload))}
    reordered["scores"] = dict(reversed(list(payload["scores"].items())))
    assert ai_inputs.input_hash(reordered) == ai_inputs.input_hash(payload)
    assert len(ai_inputs.input_hash(payload)) == 64


def _changed(path, value):
    def change(payload):
        payload = copy.deepcopy(payload)
        node = payload
        for key in path[:-1]:
            node = node[key]
        node[path[-1]] = value
        return payload
    return change


@pytest.mark.parametrize("change", [
    _changed(("scores", "zone_2"), 4),
    _changed(("checklist", 0, "points"), 2),
    _changed(("items", 1, "finding"), "Woodpile under deck"),
    _changed(("notes", 0), "Different note."),
    _changed(("rating", "band"), "High"),
])
def test_hash_changes_with_any_input(change):
    payload = _summary()
    assert ai_inputs.input_hash(change(payload)) != ai_inputs.input_hash(payload)


def test_hash_changes_when_a_checklist_answer_changes():
    assert ai_inputs.input_hash(_summary()) != ai_inputs.input_hash(_summary({**ATTRS, "z3_contveg": 0}))
