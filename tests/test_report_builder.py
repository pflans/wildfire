from unittest.mock import MagicMock

import config
import report_builder


def _compute_report_with_mocked_geometry(footprints_path=None, tmp_path=None):
    mock_geometry = MagicMock()
    # Unpacked as (center_lon, center_lat) inside the elevation-image block; a bare
    # MagicMock can't be unpacked into two values, so it must be given a real 2-tuple.
    mock_geometry.bbox_center.return_value = (-111.5, 40.68)
    mock_geometry.features_within_bbox.return_value = []

    kwargs = {
        "geometry": mock_geometry, "mapping": MagicMock(), "elevation": MagicMock(),
        "streetview": MagicMock(), "arcgis_public": MagicMock(),
        "locations_of_concern": MagicMock(**{"fetch_locations_of_concern.return_value": ([], [])}),
    }
    if footprints_path is not None:
        kwargs["footprints_path"] = footprints_path

    report_builder.compute_report(
        40.68, -111.5, {"type": "Polygon", "coordinates": [[[0, 0]]]}, None, str(tmp_path),
        **kwargs,
    )
    return mock_geometry


def test_compute_report_uses_default_footprints_path_when_not_given(tmp_path):
    mock_geometry = _compute_report_with_mocked_geometry(tmp_path=tmp_path)
    args, kwargs = mock_geometry.features_within_bbox.call_args
    assert args[0] == config.BUILDING_FOOTPRINTS_PATH


def test_compute_report_uses_given_footprints_path(tmp_path):
    mock_geometry = _compute_report_with_mocked_geometry(
        footprints_path="some/other/eagle_cove_footprints.geojson", tmp_path=tmp_path,
    )
    args, kwargs = mock_geometry.features_within_bbox.call_args
    assert args[0] == "some/other/eagle_cove_footprints.geojson"


def test_eagle_cove_normalize_attrs_inverts_roof_intact():
    inverted_fields = report_builder.EAGLE_COVE_INVERTED_FIELDS
    # st_roof_intact=1 means "roof IS intact" (good) — normalizing must flip it to 0
    # ("no risk"), since downstream scoring treats a positive value as "risk present".
    assert report_builder._eagle_cove_normalize_attrs({"st_roof_intact": 1}, inverted_fields)["st_roof_intact"] == 0
    # st_roof_intact=0 means "roof is NOT intact" (bad) — normalizing must flip it to 1
    # ("risk present").
    assert report_builder._eagle_cove_normalize_attrs({"st_roof_intact": 0}, inverted_fields)["st_roof_intact"] == 1
    # Fields not in EAGLE_COVE_INVERTED_FIELDS pass through unchanged.
    assert report_builder._eagle_cove_normalize_attrs({"st_gutters_debris": 1}, inverted_fields)["st_gutters_debris"] == 1


def test_eagle_cove_normalize_attrs_is_generic_not_hardcoded_to_roof_intact():
    # The function must honor whatever inverted_fields set it's given, not a hardcoded
    # module-level constant -- proven by inverting a field OTHER than st_roof_intact.
    result = report_builder._eagle_cove_normalize_attrs(
        {"st_roof_intact": 1, "some_other_field": 1}, {"some_other_field"}
    )
    assert result["some_other_field"] == 0
    # st_roof_intact was NOT in the passed-in inverted_fields, so it must be untouched.
    assert result["st_roof_intact"] == 1


def test_eagle_cove_roof_intact_recommendation_fires_on_zero_not_positive():
    # Raw attrs, as they'd arrive from the ArcGIS layer — st_roof_intact=0 means "not intact"
    # (a real defect), so the recommendation should fire once inverted_fields is passed.
    attrs = {"st_roof_intact": 0, "st_gutters_debris": 0, "st_roof_valleys_litter": 0,
             "st_vents_no_screen": 0, "st_garage_gaps": 0, "st_wall_storage": 0,
             "st_patio_cushions": 0, "st_leaves_against": 0, "st_openings_unsealed": 0,
             "score_str": None}
    groups = report_builder._build_assessment_groups(
        attrs,
        assessment_groups=report_builder.EAGLE_COVE_ASSESSMENT_GROUPS,
        attribute_labels=report_builder.EAGLE_COVE_ATTRIBUTE_LABELS,
        field_recommendations=report_builder.EAGLE_COVE_FIELD_RECOMMENDATIONS,
        severity_scale_fields=report_builder.EAGLE_COVE_SEVERITY_SCALE_FIELDS,
        inverted_fields=report_builder.EAGLE_COVE_INVERTED_FIELDS,
    )
    structural_group = next(g for g in groups if g["label"] == "Structural Hardening and Ember Resistance")
    assert any("roof" in rec.lower() for rec in structural_group["recommendations"])

    # Without inverted_fields, no normalization happens — raw 0 reads as "not present",
    # so the recommendation must NOT fire. This pins the frozenset() default as a no-op.
    groups_uninverted = report_builder._build_assessment_groups(
        attrs,
        assessment_groups=report_builder.EAGLE_COVE_ASSESSMENT_GROUPS,
        attribute_labels=report_builder.EAGLE_COVE_ATTRIBUTE_LABELS,
        field_recommendations=report_builder.EAGLE_COVE_FIELD_RECOMMENDATIONS,
        severity_scale_fields=report_builder.EAGLE_COVE_SEVERITY_SCALE_FIELDS,
    )
    structural_group_uninverted = next(g for g in groups_uninverted if g["label"] == "Structural Hardening and Ember Resistance")
    assert not any("roof" in rec.lower() for rec in structural_group_uninverted["recommendations"])


def test_eagle_cove_reclassified_binary_fields_do_not_show_severity_words():
    # z1_firewood is YesNo in the new schema, not a 0-3 severity scale like the old schema.
    condition = report_builder._item_condition_label(
        "z1_firewood", 1,
        severity_scale_fields=report_builder.EAGLE_COVE_SEVERITY_SCALE_FIELDS,
    )
    assert condition == "Y"  # not "Y Low"


def test_eagle_cove_slope_score_and_eaves_shrubs_render_severity_words():
    # ac_slope_score and z2_eaves_shrubs are 0-3 severity-scale fields in the new schema
    # (ac_slope_score: SlopeScore domain; z2_eaves_shrubs: Score123 domain) and were
    # missing from EAGLE_COVE_SEVERITY_SCALE_FIELDS -- confirm they now render "Y <word>".
    assert report_builder._item_condition_label(
        "ac_slope_score", 2, severity_scale_fields=report_builder.EAGLE_COVE_SEVERITY_SCALE_FIELDS,
    ) == "Y Moderate"
    assert report_builder._item_condition_label(
        "z2_eaves_shrubs", 2, severity_scale_fields=report_builder.EAGLE_COVE_SEVERITY_SCALE_FIELDS,
    ) == "Y Moderate"


def test_eagle_cove_vents_no_screen_has_a_recommendation():
    assert "vent" in report_builder.EAGLE_COVE_FIELD_RECOMMENDATIONS["st_vents_no_screen"].lower()


def test_eagle_cove_assessment_groups_cover_all_renamed_fields():
    all_fields = [f for _, _, _, fields in report_builder.EAGLE_COVE_ASSESSMENT_GROUPS for f in fields]
    for expected in [
        "ac_driveway_encroach", "ac_slope_score", "ac_hydrant_far",
        "st_gutters_debris", "st_roof_intact", "st_roof_valleys_litter", "st_vents_no_screen",
        "st_garage_gaps", "st_wall_storage", "st_patio_cushions", "st_leaves_against", "st_openings_unsealed",
        "z1_mulch", "z1_comb_landscape", "z1_firewood", "z1_meter_comb", "z1_fence_attached", "z1_underdeck_storage",
        "z2_denseveg", "z2_ladder", "z2_crowns", "z2_eaves_shrubs", "z2_firewood", "z2_deadtrees",
        "z3_contveg", "z3_deadwoody", "z3_stressed",
    ]:
        assert expected in all_fields, f"{expected} missing from EAGLE_COVE_ASSESSMENT_GROUPS"


def _compute_report_with_locations(tmp_path, fetch_locations, parcels=()):
    mock_geometry = MagicMock()
    mock_geometry.bbox_center.return_value = (-111.5, 40.68)
    mock_geometry.features_within_bbox.return_value = list(parcels)
    mock_mapping = MagicMock()
    mock_mapping.fetch_static_map_image.return_value = b"map"
    mock_locations = MagicMock()
    mock_locations.fetch_locations_of_concern.side_effect = fetch_locations
    parcel_geometry = {"type": "Polygon", "coordinates": [[[0, 0]]]}

    result = report_builder.compute_report(
        40.68, -111.5, parcel_geometry, None, str(tmp_path),
        geometry=mock_geometry, mapping=mock_mapping, elevation=MagicMock(),
        streetview=MagicMock(), arcgis_public=MagicMock(), locations_of_concern=mock_locations,
        parcels_path="parcels.geojson",
    )
    return result, mock_mapping, mock_geometry, parcel_geometry


def test_compute_report_returns_locations_of_concern_without_geometry(tmp_path):
    location = {
        "kind": "marker", "number": 1, "label": "Marker 1", "findings": "f", "recommendations": "r",
        "photos": ["concern_1_1.jpg"], "geometry": {"type": "Point", "coordinates": [0, 0]},
    }

    result, mock_mapping, _, _ = _compute_report_with_locations(tmp_path, lambda *a, **k: ([location], ["note"]))

    assert result["locations_of_concern"] == [{
        "kind": "marker", "number": 1, "label": "Marker 1", "findings": "f", "recommendations": "r",
        "photos": ["concern_1_1.jpg"],
    }]
    assert "note" in result["notes"]
    _, kwargs = mock_mapping.fetch_static_map_image.call_args
    assert kwargs["locations_of_concern"] == [location]


def test_compute_report_locations_of_concern_failure_is_soft(tmp_path):
    def boom(*args, **kwargs):
        raise RuntimeError("token denied")

    result, mock_mapping, _, _ = _compute_report_with_locations(tmp_path, boom)

    assert result["locations_of_concern"] == []
    assert "locations of concern lookup failed: token denied" in result["notes"]
    assert result["map_image_path"] == "images/map.png"


def test_compute_report_passes_surrounding_parcels_except_subject_to_map(tmp_path):
    neighbor = {"geometry": {"type": "Polygon", "coordinates": [[[1, 1]]]}}
    subject = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}

    _, mock_mapping, mock_geometry, _ = _compute_report_with_locations(
        tmp_path, lambda *a, **k: ([], []), parcels=[neighbor, subject],
    )

    assert mock_geometry.features_within_bbox.call_args_list[0].args[0] == "parcels.geojson"
    _, kwargs = mock_mapping.fetch_static_map_image.call_args
    assert kwargs["surrounding_parcel_geometries"] == [neighbor["geometry"]]


def test_location_of_concern_rows_formats_rows_and_photo_urls():
    report = {"locations_of_concern": [
        {"kind": "polygon", "number": 1, "label": "Polygon 1", "findings": None, "recommendations": None, "photos": []},
        {"kind": "marker", "number": 2, "label": "Marker 2", "findings": "Woodpile", "recommendations": "Move it",
         "photos": ["concern_2_1.jpg"]},
    ]}

    rows = report_builder._location_of_concern_rows(report)

    assert rows[0] == {"kind": "polygon", "label": "Polygon 1", "findings": "—", "recommendations": "—", "photo_urls": []}
    assert rows[1]["photo_urls"] == ["images/concern_2_1.jpg"]
    custom = report_builder._location_of_concern_rows(report, photo_url=lambda name: f"/static/{name}")
    assert custom[1]["photo_urls"] == ["/static/concern_2_1.jpg"]


def test_location_of_concern_rows_empty_without_report():
    assert report_builder._location_of_concern_rows(None) == []
    assert report_builder._location_of_concern_rows({"locations_of_concern": []}) == []
