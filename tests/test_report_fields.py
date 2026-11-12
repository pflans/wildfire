import dataclasses

import pytest
from marshmallow import ValidationError

import report_builder
import locations_of_concern
import report_fields
from report_builder import ATTRIBUTE_LABELS

EXPECTED_ORIGINS = {
    "parcel_acres": "version",
    "building_sqft": "version",
    "in_wui_zone": "version",
    "fire_station_name": "version",
    "fire_station_distance_mi": "version",
    "site_slope_building_deg": "version",
    "site_slope_parcel_deg": "version",
    "risk_rate": "attributes",
    "score_z1": "attributes",
    "score_z2": "attributes",
    "score_z3": "attributes",
    "score_str": "attributes",
    "score_acc": "attributes",
    "recommendations": "attributes",
    "comments": "attributes",
    "notes": "annotation",
    "property_owner": "report",
    "lot_conditions": "report",
    "lot_recommendations": "report",
}
SUMMARY_ORIGINS = {"summary_strengths": "ai", "summary_improvements": "ai",
                   "summary_conclusion": "ai"}
LOT_FIELDS = ["property_owner", "lot_conditions", "lot_recommendations"]

VALID = {
    "parcel_acres": 0.56,
    "building_sqft": 2781.6,
    "in_wui_zone": True,
    "fire_station_name": "Station 1",
    "fire_station_distance_mi": 3.2,
    "site_slope_building_deg": 12.5,
    "site_slope_parcel_deg": 30,
    "risk_rate": "High",
    "score_z1": 4,
    "score_z2": 0,
    "score_z3": 7,
    "score_str": -2,
    "score_acc": 3,
    "recommendations": "Clear brush.",
    "comments": "ok",
    "notes": "internal",
    "property_owner": "Inskeep Family LLC",
    "lot_conditions": "Dense oak.",
    "lot_recommendations": "Polygon 1 \u2013 Thin the oak.",
}


def test_registry_has_exactly_the_documented_fields_and_origins():
    assert {n: s.origin for n, s in report_fields.FIELDS.items()} == (
        EXPECTED_ORIGINS | SUMMARY_ORIGINS)
    assert len(report_fields.FIELDS) == 22
    assert list(report_fields.for_template("home")) == [*list(EXPECTED_ORIGINS)[:16],
                                                        *SUMMARY_ORIGINS]
    assert list(report_fields.for_template("vacant_land")) == list(EXPECTED_ORIGINS)


def test_lot_fields_only_validate_for_vacant_land():
    with pytest.raises(ValidationError):
        report_fields.validate("property_owner", "X")
    assert report_fields.validate("property_owner", "X", template="vacant_land") == "X"


def test_default_recommendations_from_the_locations_of_concern():
    locations = [
        {"kind": "polygon", "label": "Polygon 1", "findings": "Fuel type: Gamble Oak. Dense.",
         "recommendations": None},
        {"kind": "polygon", "label": "Polygon 2", "findings": None, "recommendations": None},
        {"kind": "marker", "label": "Marker 3", "findings": "Woodpile.",
         "recommendations": "Move it."},
    ]
    assert report_fields.default_recommendations(locations) == (
        "Polygon 1 \u2013 " + locations_of_concern.POLYGON_RECOMMENDATIONS["GO"]
        + "\n\nMarker 3 \u2013 Move it.")
    assert report_fields.default_recommendations([]) is None
    row = {"locations_of_concern_json": '[{"kind": "marker", "label": "Marker 1", '
                                        '"recommendations": "Rake."}]'}
    spec = report_fields.FIELDS["lot_recommendations"]
    assert report_fields.source_value(spec, row, {}) == "Marker 1 \u2013 Rake."
    assert report_fields.source_value(spec, None, {}) is None


NOTES_ROW = {"locations_of_concern_json": None, "general_notes_json": (
    '[{"id": "note-4", "label": "General note 1", "notes": "Dense maple.", '
    '"photos": ["note_1_1.jpg", "note_1_2.jpg"]}, '
    '{"id": "note-9", "label": "General note 2", "notes": null, "photos": []}, '
    '{"id": "note-11", "label": "General note 3", "notes": "Steep cut bank.", "photos": []}]')}


def test_lot_conditions_source_is_the_general_notes_text():
    spec = report_fields.FIELDS["lot_conditions"]
    assert report_fields.source_value(spec, NOTES_ROW, {}) == "Dense maple.\n\nSteep cut bank."
    # Versions from before the general notes, or with none on the parcel.
    assert report_fields.source_value(spec, {"locations_of_concern_json": None}, {}) is None
    assert report_fields.source_value(spec, {"general_notes_json": None}, {}) is None
    assert report_fields.source_value(spec, None, {}) is None


def test_photo_fields_of_the_general_notes_on_vacant_land_only():
    fields = report_fields.fields_for("default", "vacant_land", NOTES_ROW)
    photos = {name: spec for name, spec in fields.items() if spec.origin == "photo"}
    assert list(photos) == ["photo:note-4/1", "photo:note-4/2"]
    assert photos["photo:note-4/2"].label == "General note 1 photo 2"
    assert photos["photo:note-4/2"].kind == "boolean"
    assert report_fields.source_value(photos["photo:note-4/1"], NOTES_ROW, {}) is True
    assert report_fields.validate("photo:note-4/1", False, template="vacant_land",
                                  version_row=NOTES_ROW) is False
    with pytest.raises(ValidationError):
        report_fields.validate("photo:note-4/1", "no", template="vacant_land",
                               version_row=NOTES_ROW)
    with pytest.raises(ValidationError):
        report_fields.validate("photo:note-4/3", False, template="vacant_land",
                               version_row=NOTES_ROW)
    assert not any(name.startswith("photo:")
                   for name in report_fields.fields_for("default", "home", NOTES_ROW))


def test_apply_collects_the_hidden_photos():
    _, report = report_fields.apply(
        {"photo:note-4/1": False, "photo:note-4/2": True, "photo:note-5/1": False}, {}, {})
    assert report_fields.hidden_photos(report) == {"note-4/1", "note-5/1"}
    assert report_fields.hidden_photos({}) == set()
    assert report_fields.apply({"photo:note-4/1": False}, {}, None)[1] is None


def test_specs_are_frozen_and_named_consistently():
    for name, spec in report_fields.FIELDS.items():
        assert spec.name == name
        assert spec.kind in {"number", "integer", "boolean", "string", "text"}
        assert spec.label
        with pytest.raises(dataclasses.FrozenInstanceError):
            spec.label = "x"


def test_attribute_labels_come_from_report_builder():
    for name in ("risk_rate", "score_z1", "score_z2", "score_z3", "score_str", "score_acc", "comments"):
        assert report_fields.FIELDS[name].label == ATTRIBUTE_LABELS[name]


def test_score_tot_is_not_editable():
    assert "score_tot" not in report_fields.FIELDS


@pytest.mark.parametrize("name", list(EXPECTED_ORIGINS))
def test_validate_accepts_valid_value(name):
    assert report_fields.validate(name, VALID[name], template="vacant_land") == VALID[name]


@pytest.mark.parametrize("name,value", [
    ("parcel_acres", -0.1),
    ("building_sqft", -1),
    ("fire_station_distance_mi", -0.5),
    ("site_slope_building_deg", -1),
    ("site_slope_building_deg", 90.5),
    ("site_slope_parcel_deg", -0.1),
    ("site_slope_parcel_deg", 91),
    ("in_wui_zone", "yes"),
    ("in_wui_zone", 1),
    ("score_z1", 3.5),
    ("score_z2", "3"),
    ("score_str", 3.5),
    ("score_acc", "3"),
    ("parcel_acres", float("nan")),
    ("building_sqft", float("inf")),
    ("risk_rate", ""),
    ("fire_station_name", ""),
    ("fire_station_name", "x" * 201),
    ("risk_rate", "x" * 51),
    ("recommendations", "x" * 10001),
    ("comments", "x" * 10001),
    ("notes", "x" * 10001),
])
def test_validate_rejects_invalid_value(name, value):
    with pytest.raises(ValidationError):
        report_fields.validate(name, value)


@pytest.mark.parametrize("name,value", [
    ("parcel_acres", 0),
    ("site_slope_building_deg", 0),
    ("site_slope_parcel_deg", 90),
    ("fire_station_name", "x" * 200),
    ("risk_rate", "x" * 50),
    ("recommendations", "x" * 10000),
    ("score_str", -2),
    ("score_z1", -100),
    ("in_wui_zone", False),
])
def test_validate_accepts_boundaries(name, value):
    assert report_fields.validate(name, value) == value


def test_validate_unknown_name_raises():
    with pytest.raises(ValidationError):
        report_fields.validate("score_tot", 3)
    with pytest.raises(ValidationError):
        report_fields.validate("nope", 1)


def test_source_value_version_origin_converts_wui_to_bool():
    spec = report_fields.FIELDS["in_wui_zone"]
    assert report_fields.source_value(spec, {"in_wui_zone": 1}, {}) is True
    assert report_fields.source_value(spec, {"in_wui_zone": 0}, {}) is False
    assert report_fields.source_value(spec, {"in_wui_zone": None}, {}) is None


def test_source_value_version_origin_reads_column():
    spec = report_fields.FIELDS["parcel_acres"]
    assert report_fields.source_value(spec, {"parcel_acres": 0.56}, {"parcel_acres": 9}) == 0.56


def test_source_value_attributes_origin():
    spec = report_fields.FIELDS["risk_rate"]
    assert report_fields.source_value(spec, {"parcel_acres": 1}, {"risk_rate": "Low"}) == "Low"
    assert report_fields.source_value(spec, {}, {}) is None


def test_source_value_annotation_is_none():
    spec = report_fields.FIELDS["notes"]
    assert report_fields.source_value(spec, {"notes": "x"}, {"notes": "y"}) is None


def test_source_value_missing_version_or_attrs_is_none():
    assert report_fields.source_value(report_fields.FIELDS["parcel_acres"], None, {}) is None
    assert report_fields.source_value(report_fields.FIELDS["risk_rate"], {}, None) is None


@pytest.mark.parametrize("name, expected", [
    ("parcel_acres", {"min": 0, "max": None, "min_length": None, "max_length": None}),
    ("site_slope_parcel_deg", {"min": 0, "max": 90, "min_length": None, "max_length": None}),
    ("fire_station_name", {"min": None, "max": None, "min_length": 1, "max_length": 200}),
    ("notes", {"min": None, "max": None, "min_length": None, "max_length": 10000}),
    ("score_str", {"min": None, "max": None, "min_length": None, "max_length": None}),
    ("in_wui_zone", {"min": None, "max": None, "min_length": None, "max_length": None}),
])
def test_constraints_come_from_the_validators(name, expected):
    assert report_fields.constraints(report_fields.FIELDS[name]) == expected


# --- apply (#89) -------------------------------------------------------------------------------

def test_apply_puts_each_override_where_its_origin_says():
    attrs, report = {"risk_rate": "Low", "score_z1": 1}, {"parcel_acres": 0.5, "in_wui_zone": 1}
    overrides = {"risk_rate": "High", "score_z1": 9, "parcel_acres": 2.0, "in_wui_zone": False,
                 "notes": "internal", "retired_field": 1}

    new_attrs, new_report = report_fields.apply(overrides, attrs, report)

    assert new_attrs == {"risk_rate": "High", "score_z1": 9}
    assert new_report == {"parcel_acres": 2.0, "in_wui_zone": False}
    # Copies: the inputs are unchanged.
    assert attrs == {"risk_rate": "Low", "score_z1": 1}
    assert report == {"parcel_acres": 0.5, "in_wui_zone": 1}


@pytest.mark.parametrize("attrs", [{}, None])
def test_apply_leaves_a_missing_record_and_report_alone(attrs):
    assert report_fields.apply({"risk_rate": "High", "parcel_acres": 2.0}, attrs) == (attrs, None)


def test_apply_without_overrides_returns_equal_copies():
    attrs, report = {"risk_rate": "Low"}, {"parcel_acres": 0.5}
    assert report_fields.apply(None, attrs, report) == (attrs, report)
    assert report_fields.apply({}, attrs, report) == (attrs, report)


# --- item scores ---------------------------------------------------------------------------------

@pytest.mark.parametrize("profile, groups", [
    ("default", report_builder.ASSESSMENT_GROUPS),
    ("eagle_cove", report_builder.EAGLE_COVE_ASSESSMENT_GROUPS),
])
def test_item_fields_are_every_assessment_item_in_report_order(profile, groups):
    items = report_fields.ITEM_FIELDS[profile]
    assert [(s.group, s.name) for s in items.values()] == [
        (label, name) for label, _h, _t, names in groups for name in names
    ]
    assert list(report_fields.fields_for(profile)) == [
        *report_fields.for_template("home"), *items, *report_fields.SECTION_FIELDS[profile]]
    assert all(s.origin == "attributes" and s.kind == "integer" for s in items.values())


def test_item_fields_allow_their_scale():
    assert report_fields.validate("st_gutters", 1) == 1
    assert report_fields.validate("z1_mulch", 3) == 3
    assert report_fields.validate("z1_comb_landscape", 3, "eagle_cove") == 3
    for name, value, profile in [
        ("st_gutters", 2, "default"), ("z1_mulch", 4, "default"), ("z1_mulch", -1, "default"),
        ("z1_mulch", 1.0, "default"), ("z1_mulch", 1.5, "default"),
        ("st_roof_intact", 2, "eagle_cove"), ("z1_comb_landscape", 1, "default"),
        ("z1_comb_veg", 1, "eagle_cove"),
    ]:
        with pytest.raises(ValidationError):
            report_fields.validate(name, value, profile)


def test_unknown_profile_gets_the_default_items():
    assert report_fields.fields_for("nope") == report_fields.fields_for("default")


def test_apply_includes_item_scores():
    attrs, _ = report_fields.apply({"z1_mulch": 1, "st_roof_intact": 0}, {"z1_mulch": 0})
    # Their sections follow them (no source section scores here, so from 0).
    assert attrs == {"z1_mulch": 1, "st_roof_intact": 0, "score_z1": 1, "score_str": 1}


# --- section scores follow edited items -------------------------------------------------------

def test_section_score_adds_the_points_of_edited_items():
    attrs = {"score_z1": 4, "z1_mulch": 1, "z1_firewood": 0, "score_z2": 2}
    overrides = {"z1_mulch": 3, "z1_firewood": 2}
    assert report_fields.derived_components(overrides, attrs) == {"score_z1": 8}
    new_attrs, _ = report_fields.apply(overrides, attrs)
    assert new_attrs["score_z1"] == 8 and new_attrs["score_z2"] == 2


def test_section_score_defaults_to_the_source_without_edited_items():
    attrs = {"score_z1": 4, "z1_mulch": 1}
    assert report_fields.derived_components({"risk_rate": "High"}, attrs) == {}
    assert report_fields.apply({"z1_mulch": 1}, attrs)[0]["score_z1"] == 4  # no change in points


def test_own_section_score_override_wins_over_items():
    attrs = {"score_z1": 4, "z1_mulch": 0}
    assert report_fields.apply({"z1_mulch": 3, "score_z1": 1}, attrs)[0]["score_z1"] == 1


def test_section_score_from_items_without_a_numeric_source():
    attrs = {"score_str": None, "st_gutters": "x"}
    assert report_fields.derived_components({"st_gutters": 1}, attrs) == {"score_str": 1}


def test_inverted_item_adds_points_when_it_flips_to_zero():
    # st_roof_intact: 1 = roof intact = 0 points; 0 = damaged = 1 point.
    attrs = {"score_str": 2, "st_roof_intact": 1}
    assert report_fields.derived_components({"st_roof_intact": 0}, attrs) == {"score_str": 3}
    attrs = {"score_str": 2, "st_roof_intact": 0}
    assert report_fields.derived_components({"st_roof_intact": 1}, attrs) == {"score_str": 1}
    spec = report_fields.ITEM_FIELDS["eagle_cove"]["st_roof_intact"]
    assert spec.inverted and spec.label == "Roof coverings intact"


def test_every_item_knows_its_section_score():
    for profile, specs in report_fields.ITEM_FIELDS.items():
        groups = {label: total for label, _h, total, _n in report_fields.ITEM_SOURCES[profile][0]}
        for spec in specs.values():
            assert spec.component == groups[spec.group]


def test_apply_writes_location_texts_by_id():
    report = {"locations_of_concern": [
        {"id": "polygon-8", "kind": "polygon", "findings": "Oak.", "recommendations": "Thin."},
        {"kind": "marker", "number": 2, "findings": "Woodpile", "recommendations": None},
    ]}
    overrides = {
        "location:polygon-8:recommendations": "",
        "location:marker-n2:recommendations": "Move it.",  # the id of an older version's marker
        "location:marker-9:findings": "Gone.",  # a location the version doesn't have
        "location:polygon-8:photos": ["x.jpg"],  # not a text field
    }
    _attrs, applied = report_fields.apply(overrides, {}, report)
    assert applied["locations_of_concern"] == [
        {"id": "polygon-8", "kind": "polygon", "findings": "Oak.", "recommendations": ""},
        {"kind": "marker", "number": 2, "findings": "Woodpile", "recommendations": "Move it."},
    ]
    assert report["locations_of_concern"][0]["recommendations"] == "Thin."


def test_section_source_follows_the_item_scores():
    spec = report_fields.fields_for("default")["section:zone_1:recommendations"]
    assert spec.label == "Zone 1 recommendations" and spec.origin == "section"
    attrs = {"z1_mulch": 2, "z1_firewood": 1, "z1_comb_veg": 0}
    assert report_fields.source_value(spec, None, attrs) == "\n".join([
        report_builder.FIELD_RECOMMENDATIONS["z1_mulch"],
        report_builder.FIELD_RECOMMENDATIONS["z1_firewood"],
    ])
    assert report_fields.source_value(spec, None, {"z1_mulch": 0}) == ""
    assert report_fields.source_value(spec, None, {}) is None


def test_eagle_cove_section_source_uses_its_thresholds():
    spec = report_fields.fields_for("eagle_cove")["section:site_access:recommendations"]
    assert report_fields.source_value(spec, None, {"ac_slope_score": 1}) == ""
    assert report_fields.source_value(spec, None, {"ac_slope_score": 2}) == (
        report_builder.EAGLE_COVE_FIELD_RECOMMENDATIONS["ac_slope_score"])


def test_section_fields_only_on_home_reports():
    assert "section:zone_1:recommendations" in report_fields.fields_for("default", "home")
    assert not any(name.startswith("section:")
                   for name in report_fields.fields_for("default", "vacant_land"))


def test_apply_puts_section_overrides_in_the_report():
    _attrs, report = report_fields.apply({"section:zone_2:recommendations": "Thin."}, {}, {})
    assert report == {"section:zone_2:recommendations": "Thin."}
    assert report_fields.section_texts(report) == {"score_z2": "Thin."}
    assert report_fields.section_texts(None) == {}
