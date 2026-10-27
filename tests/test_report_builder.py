from unittest.mock import MagicMock

import report_builder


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
        "z1_eaves_shrubs",
        "z2_denseveg", "z2_ladder", "z2_crowns", "z2_eaves_shrubs", "z2_firewood", "z2_deadtrees", "z2_deadwoody",
        "z3_contveg", "z3_deadwoody", "z3_stressed", "z3_crowns",
    ]:
        assert expected in all_fields, f"{expected} missing from EAGLE_COVE_ASSESSMENT_GROUPS"


def _compute_report_with_locations(tmp_path, fetch_locations, parcels=(), map_settings=None):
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
        parcels_path="parcels.geojson", map_settings=map_settings,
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
    assert (kwargs["show_parcels"], kwargs["show_footprints"]) == (True, True)


def test_compute_report_with_parcels_hidden_skips_the_surrounding_parcels(tmp_path):
    neighbor = {"geometry": {"type": "Polygon", "coordinates": [[[1, 1]]]}}

    result, mock_mapping, mock_geometry, _ = _compute_report_with_locations(
        tmp_path, lambda *a, **k: ([], []), parcels=[neighbor],
        map_settings={"show_parcels": False, "show_footprints": False},
    )

    mock_geometry.features_within_bbox.assert_not_called()
    _, kwargs = mock_mapping.fetch_static_map_image.call_args
    assert kwargs["surrounding_parcel_geometries"] == []
    assert (kwargs["show_parcels"], kwargs["show_footprints"]) == (False, False)
    assert result["map_image_path"] == "images/map.png"


def test_compute_report_draws_the_map_and_scale_bar_at_the_zoom(tmp_path):
    result, mock_mapping, _, parcel_geometry = _compute_report_with_locations(
        tmp_path, lambda *a, **k: ([], []),
        map_settings={"show_parcels": True, "show_footprints": True, "zoom": 16},
    )

    assert mock_mapping.static_map_bbox.call_args.args == (parcel_geometry, None, (-111.5, 40.68), 16)
    assert mock_mapping.fetch_static_map_image.call_args.kwargs["zoom"] == 16
    mock_mapping.scale_bar.assert_called_once_with(40.68, 16)
    assert result["map_scale"] == mock_mapping.scale_bar.return_value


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
def _eagle_cove_groups(attrs):
    return report_builder._build_assessment_groups(
        attrs,
        assessment_groups=report_builder.EAGLE_COVE_ASSESSMENT_GROUPS,
        attribute_labels=report_builder.EAGLE_COVE_ATTRIBUTE_LABELS,
        field_recommendations=report_builder.EAGLE_COVE_FIELD_RECOMMENDATIONS,
        severity_scale_fields=report_builder.EAGLE_COVE_SEVERITY_SCALE_FIELDS,
        inverted_fields=report_builder.EAGLE_COVE_INVERTED_FIELDS,
        recommendation_thresholds=report_builder.EAGLE_COVE_RECOMMENDATION_THRESHOLDS,
        no_recommendations_text=report_builder.EAGLE_COVE_NO_RECOMMENDATIONS_TEXT,
    )


def _group(groups, label):
    return next(g for g in groups if g["label"] == label)


def test_eagle_cove_field_recommendations_cover_every_assessed_field():
    all_fields = {f for _, _, _, fields in report_builder.EAGLE_COVE_ASSESSMENT_GROUPS for f in fields}
    assert set(report_builder.EAGLE_COVE_FIELD_RECOMMENDATIONS) == all_fields


def test_eagle_cove_slope_recommendation_needs_score_of_at_least_two():
    slope_rec = report_builder.EAGLE_COVE_FIELD_RECOMMENDATIONS["ac_slope_score"]
    for score, expected in [(0, False), (1, False), (2, True), (3, True)]:
        groups = _eagle_cove_groups({"ac_slope_score": score})
        assert (slope_rec in _group(groups, "Site and Access")["recommendations"]) is expected, score


def test_eagle_cove_severity_fields_other_than_slope_fire_on_any_positive_score():
    groups = _eagle_cove_groups({"z1_comb_landscape": 1, "z3_deadwoody": 1})
    assert report_builder.EAGLE_COVE_FIELD_RECOMMENDATIONS["z1_comb_landscape"] in _group(groups, "Zone 1")["recommendations"]
    assert report_builder.EAGLE_COVE_FIELD_RECOMMENDATIONS["z3_deadwoody"] in _group(groups, "Zone 3")["recommendations"]


def test_eagle_cove_ha2_fields_render_and_fire_recommendations():
    # EagleMountainsHA2 added z1_eaves_shrubs, z2_deadwoody and z3_crowns (Score123 domain).
    groups = _eagle_cove_groups({"z1_eaves_shrubs": 1, "z2_deadwoody": 2, "z3_crowns": 3})
    recs = report_builder.EAGLE_COVE_FIELD_RECOMMENDATIONS
    assert recs["z1_eaves_shrubs"] in _group(groups, "Zone 1")["recommendations"]
    assert recs["z2_deadwoody"] in _group(groups, "Zone 2")["recommendations"]
    assert recs["z3_crowns"] in _group(groups, "Zone 3")["recommendations"]
    assert {"z1_eaves_shrubs", "z2_deadwoody", "z3_crowns"} <= report_builder.EAGLE_COVE_SEVERITY_SCALE_FIELDS


def test_eagle_cove_snapshot_without_ha2_fields_renders_them_unanswered():
    # Snapshots synced from EagleMountainsHA have no z1_eaves_shrubs, z2_deadwoody or z3_crowns.
    ha2_fields = ("z1_eaves_shrubs", "z2_deadwoody", "z3_crowns")
    old = {"z1_mulch": 1, "z2_ladder": 1, "z3_contveg": 2}
    unanswered = {**old, **{f: None for f in ha2_fields}}
    assert _eagle_cove_groups(old) == _eagle_cove_groups(unanswered)
    groups = _eagle_cove_groups(old)
    for label, field in zip(("Zone 1", "Zone 2", "Zone 3"), ha2_fields):
        assert report_builder.EAGLE_COVE_FIELD_RECOMMENDATIONS[field] not in _group(groups, label)["recommendations"]


def test_eagle_cove_recommendations_follow_field_order_within_group():
    groups = _eagle_cove_groups({"st_gutters_debris": 1, "st_vents_no_screen": 1, "st_roof_intact": 1})
    recs = report_builder.EAGLE_COVE_FIELD_RECOMMENDATIONS
    assert _group(groups, "Structural Hardening and Ember Resistance")["recommendations"] == [
        recs["st_gutters_debris"], recs["st_vents_no_screen"],
    ]


def test_eagle_cove_group_carries_no_recommendations_text():
    groups = _eagle_cove_groups({})
    zone_3 = _group(groups, "Zone 3")
    assert zone_3["recommendations"] == []
    assert zone_3["no_recommendations_text"] == "No priority recommendations triggered by scored items."


def test_build_assessment_groups_defaults_unchanged_for_original_schema():
    # The original single-property flow keeps "any value > 0" and no empty-state text.
    groups = report_builder._build_assessment_groups({"ac_overhang": 1})
    site = _group(groups, "Site and Access")
    assert site["recommendations"] == [report_builder.FIELD_RECOMMENDATIONS["ac_overhang"]]
    assert site["no_recommendations_text"] is None


def _compute_with_mocks(tmp_path, mapping):
    from unittest.mock import MagicMock
    geometry = MagicMock()
    geometry.acres.return_value = 0.5
    geometry.square_feet.return_value = 2000.0
    geometry.polygons_sorted_by_distance_m.return_value = []
    streetview = MagicMock()
    streetview.fetch_streetview_image.return_value = (None, "ZERO_RESULTS")
    return report_builder.compute_report(
        40.7, -111.6, {"type": "Polygon"}, None, str(tmp_path),
        geometry=geometry, mapping=mapping, elevation=MagicMock(),
        streetview=streetview, arcgis_public=MagicMock(),
        locations_of_concern=MagicMock(**{"fetch_locations_of_concern.return_value": ([], [])}),
    )


def test_compute_report_returns_scale_bar_for_the_reference_map(tmp_path):
    import mapping as real_mapping
    from unittest.mock import MagicMock
    mapping = MagicMock(DEFAULT_ZOOM=real_mapping.DEFAULT_ZOOM)
    mapping.fetch_static_map_image.return_value = b"png-bytes"
    mapping.scale_bar.side_effect = real_mapping.scale_bar

    computed = _compute_with_mocks(tmp_path, mapping)

    assert computed["map_image_path"] == "images/map.png"
    assert computed["map_scale"] == real_mapping.scale_bar(40.7)


def test_compute_report_has_no_scale_bar_when_map_fails(tmp_path):
    from unittest.mock import MagicMock
    mapping = MagicMock()
    mapping.fetch_static_map_image.side_effect = RuntimeError("boom")

    computed = _compute_with_mocks(tmp_path, mapping)

    assert computed["map_image_path"] is None
    assert computed["map_scale"] is None
