import json
from unittest.mock import ANY, MagicMock, patch

import pytest

import scripts.generate_eagle_cove_reports as batch


def _ha_feature(building_id, parcel_id, lat=40.682, lon=-111.502):
    return {
        "attributes": {"BuildingID": building_id, "ParcelID": parcel_id, "UTAddPtID": "PARK CITY | X"},
        "geometry": {"x": lon, "y": lat},
    }


def _eagle_cove_attrs(**overrides):
    attrs = {
        "BuildingID": "2-23", "ParcelID": "CEM-II-71-1AM", "UTAddPtID": "PARK CITY | 2691 EAGLE COVE DR",
        "ZipCode": "84060", "State": "UT", "assessor": None, "assess_date": None,
        "risk_rate": None, "recommendations": None, "Status": None,
        "ac_slope_score": None, "ac_driveway_encroach": None, "ac_hydrant_far": None,
        "st_gutters_debris": None, "st_roof_intact": None, "st_roof_valleys_litter": None,
        "st_vents_no_screen": None, "st_garage_gaps": None, "st_wall_storage": None,
        "st_patio_cushions": None, "st_leaves_against": None, "st_openings_unsealed": None,
        "z1_mulch": None, "z1_comb_landscape": None, "z1_firewood": None, "z1_meter_comb": None,
        "z1_fence_attached": None, "z1_underdeck_storage": None,
        "z2_denseveg": None, "z2_ladder": None, "z2_crowns": None, "z2_eaves_shrubs": None,
        "z2_firewood": None, "z2_deadtrees": None,
        "z3_contveg": None, "z3_deadwoody": None, "z3_stressed": None,
        "score_z1": None, "score_z2": None, "score_z3": None, "score_str": None, "score_acc": None,
    }
    attrs.update(overrides)
    return attrs


def _computed_stub():
    return {
        "parcel_acres": 0.5, "building_sqft": 2000, "in_wui_zone": True,
        "fire_station_distance_mi": 1.2, "fire_station_name": "Station 1",
        "historical_fires": [], "site_slope_building_deg": 10, "site_slope_parcel_deg": 8,
        "map_image_path": "images/map.png", "streetview_image_path": "images/streetview.jpg",
        "streetview_status": "OK", "locations_of_concern": [], "notes": [],
    }


def _extract_section(html, anchor_id):
    start = html.index(f'id="{anchor_id}"')
    end = html.index("</table>", start)
    return html[start:end]


def test_render_report_html_renders_real_attrs_without_error():
    attrs = _eagle_cove_attrs()
    html = batch.render_report_html(attrs, _computed_stub())
    assert "2691 EAGLE COVE DR" in html
    assert "Roof coverings damaged or not intact" in html  # confirms Fix 1 landed


def test_render_report_html_roof_intact_zero_reads_as_a_risk():
    # st_roof_intact=0 (raw ArcGIS value) means "not intact" -- a real defect. After Fix 4's
    # generic normalization it must render as "Y" (risk present), not "N". This is the
    # regression test that would have caught Fix 1's backwards label and Fix 4's
    # hardcoded-global bug together.
    attrs = _eagle_cove_attrs(st_roof_intact=0)
    html = batch.render_report_html(attrs, _computed_stub())
    structural_section = _extract_section(html, "structural-hardening-and-ember-resistance")
    assert "Roof coverings damaged or not intact" in structural_section

    roof_row_start = structural_section.index("Roof coverings damaged or not intact")
    roof_row_end = structural_section.index("</tr>", roof_row_start)
    roof_row_html = structural_section[roof_row_start:roof_row_end]
    assert ">Y<" in roof_row_html
    assert ">N<" not in roof_row_html


def test_render_report_html_roof_intact_one_reads_as_no_risk():
    # st_roof_intact=1 (raw ArcGIS value) means "is intact" -- no defect. Must render "N".
    attrs = _eagle_cove_attrs(st_roof_intact=1)
    html = batch.render_report_html(attrs, _computed_stub())
    structural_section = _extract_section(html, "structural-hardening-and-ember-resistance")

    roof_row_start = structural_section.index("Roof coverings damaged or not intact")
    roof_row_end = structural_section.index("</tr>", roof_row_start)
    roof_row_html = structural_section[roof_row_start:roof_row_end]
    assert ">N<" in roof_row_html
    assert ">Y<" not in roof_row_html



def _recommendations_box_after(html, anchor_id):
    start = html.index("</table>", html.index(f'id="{anchor_id}"'))
    end = html.index('class="subheading"', start) if 'class="subheading"' in html[start:] else len(html)
    return html[start:end]


def test_render_report_html_shows_triggered_recommendations_and_empty_state():
    attrs = _eagle_cove_attrs(ac_slope_score=3, z1_mulch=1, st_roof_intact=1)
    html = batch.render_report_html(attrs, _computed_stub())
    assert "Steep slope: increase defensible space distances downslope" in _recommendations_box_after(html, "site-and-access")
    assert "Zone 1: replace combustible mulch" in _recommendations_box_after(html, "zone-1")
    assert "No priority recommendations triggered by scored items." in _recommendations_box_after(html, "zone-3")
    assert "No priority recommendations triggered by scored items." not in _recommendations_box_after(html, "zone-1")


@patch("scripts.generate_eagle_cove_reports.report_builder")
@patch("generation.geometry")
@patch("scripts.generate_eagle_cove_reports.arcgis_client")
def test_generates_one_output_dir_per_building_id(mock_client, mock_geometry, mock_report_builder, tmp_path):
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {
        "features": [_ha_feature("2-23", "CEM-II-71-1AM"), _ha_feature("2-1", "CEM-II-109-1AM")],
    }
    parcel = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    building = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_feature_by_property.return_value = parcel
    mock_geometry.find_nearest_feature_within.return_value = building
    mock_report_builder.compute_report.return_value = {
        "parcel_acres": 0.5, "building_sqft": 2000, "in_wui_zone": True,
        "fire_station_distance_mi": 1.0, "fire_station_name": "Station 1",
        "historical_fires": [], "site_slope_building_deg": 10, "site_slope_parcel_deg": 8,
        "map_image_path": "images/map.png", "streetview_image_path": "images/streetview.jpg",
        "streetview_status": "OK", "locations_of_concern": [], "notes": [],
    }

    with patch("scripts.generate_eagle_cove_reports.render_report_html", return_value="<html></html>"):
        results = batch.generate_all(output_root=str(tmp_path))

    assert (tmp_path / "2-23" / "index.html").exists()
    assert (tmp_path / "2-1" / "index.html").exists()
    assert len(results["succeeded"]) == 2
    assert results["failed"] == []


@patch("scripts.generate_eagle_cove_reports.report_builder")
@patch("generation.geometry")
@patch("scripts.generate_eagle_cove_reports.arcgis_client")
def test_one_failure_does_not_stop_the_batch(mock_client, mock_geometry, mock_report_builder, tmp_path):
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {
        "features": [_ha_feature("2-23", "CEM-II-71-1AM"), _ha_feature("2-1", "CEM-II-109-1AM")],
    }
    mock_geometry.find_feature_by_property.return_value = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_nearest_feature_within.return_value = None
    mock_report_builder.compute_report.side_effect = [RuntimeError("boom"), {
        "parcel_acres": 0.5, "building_sqft": None, "in_wui_zone": None,
        "fire_station_distance_mi": None, "fire_station_name": None,
        "historical_fires": [], "site_slope_building_deg": None, "site_slope_parcel_deg": None,
        "map_image_path": None, "streetview_image_path": None,
        "streetview_status": None, "notes": [],
    }]

    with patch("scripts.generate_eagle_cove_reports.render_report_html", return_value="<html></html>"):
        results = batch.generate_all(output_root=str(tmp_path))

    assert len(results["failed"]) == 1
    assert results["failed"][0]["building_id"] == "2-23"
    assert len(results["succeeded"]) == 1


@patch("scripts.generate_eagle_cove_reports.report_builder")
@patch("generation.geometry")
@patch("scripts.generate_eagle_cove_reports.arcgis_client")
def test_building_without_a_parcel_still_generates(mock_client, mock_geometry, mock_report_builder, tmp_path):
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {"features": [_ha_feature("2-23", "CEM-II-71-1AM")]}
    building = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_feature_by_property.return_value = None
    mock_geometry.find_containing_feature.return_value = None
    mock_geometry.find_nearest_feature.return_value = None
    mock_geometry.find_nearest_feature_within.return_value = building
    mock_report_builder.compute_report.return_value = {
        "parcel_acres": None, "building_sqft": 2000, "in_wui_zone": None,
        "fire_station_distance_mi": None, "fire_station_name": None,
        "historical_fires": [], "site_slope_building_deg": None, "site_slope_parcel_deg": None,
        "map_image_path": None, "streetview_image_path": None,
        "streetview_status": None, "notes": [],
    }

    with patch("scripts.generate_eagle_cove_reports.render_report_html", return_value="<html></html>"):
        results = batch.generate_all(output_root=str(tmp_path))

    assert results == {"succeeded": ["2-23"], "failed": []}
    lat, lon, parcel_geometry, building_geometry = mock_report_builder.compute_report.call_args.args[:4]
    assert parcel_geometry is None and building_geometry == building["geometry"]
    mock_geometry.find_nearest_feature_within.assert_called_once_with(
        mock_geometry.point_buffer.return_value, lat, lon, ANY)


@patch("scripts.generate_eagle_cove_reports.report_builder")
@patch("generation.geometry")
@patch("scripts.generate_eagle_cove_reports.arcgis_client")
def test_only_flag_generates_a_single_building(mock_client, mock_geometry, mock_report_builder, tmp_path):
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {
        "features": [_ha_feature("2-23", "CEM-II-71-1AM"), _ha_feature("2-1", "CEM-II-109-1AM")],
    }
    parcel = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_feature_by_property.return_value = parcel
    mock_geometry.find_nearest_feature_within.return_value = None
    mock_report_builder.compute_report.return_value = {
        "parcel_acres": 0.5, "building_sqft": None, "in_wui_zone": None,
        "fire_station_distance_mi": None, "fire_station_name": None,
        "historical_fires": [], "site_slope_building_deg": None, "site_slope_parcel_deg": None,
        "map_image_path": None, "streetview_image_path": None,
        "streetview_status": None, "notes": [],
    }

    with patch("scripts.generate_eagle_cove_reports.render_report_html", return_value="<html></html>"):
        results = batch.generate_all(output_root=str(tmp_path), only_building_id="2-23")

    assert len(results["succeeded"]) == 1
    assert results["succeeded"][0] == "2-23"
    assert not (tmp_path / "2-1").exists()


@patch("scripts.generate_eagle_cove_reports.report_builder")
@patch("generation.geometry")
@patch("scripts.generate_eagle_cove_reports.arcgis_client")
def test_dry_run_never_calls_compute_report(mock_client, mock_geometry, mock_report_builder, tmp_path):
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {"features": [_ha_feature("2-23", "CEM-II-71-1AM")]}
    parcel = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_feature_by_property.return_value = parcel
    mock_geometry.find_nearest_feature_within.return_value = None

    with patch("scripts.generate_eagle_cove_reports.render_report_html", return_value="<html></html>"):
        results = batch.generate_all(output_root=str(tmp_path), dry_run=True)

    mock_report_builder.compute_report.assert_not_called()
    assert len(results["succeeded"]) == 1


@patch("scripts.generate_eagle_cove_reports.report_builder")
@patch("generation.geometry")
@patch("scripts.generate_eagle_cove_reports.arcgis_client")
def test_parcel_fallback_to_point_in_polygon_is_used_when_parcel_id_match_fails(mock_client, mock_geometry, mock_report_builder, tmp_path):
    # Safety-critical ordering: ParcelID exact match is tried first; point-in-polygon is
    # only a fallback, and when it's the one that succeeds, ITS geometry must be what
    # actually gets used for the report — not silently dropped.
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {"features": [_ha_feature("2-23", "CEM-II-71-1AM")]}
    fallback_parcel = {"geometry": {"type": "Polygon", "coordinates": [[[9, 9]]]}}
    mock_geometry.find_feature_by_property.return_value = None
    mock_geometry.find_containing_feature.return_value = fallback_parcel
    mock_geometry.find_nearest_feature_within.return_value = None
    mock_report_builder.compute_report.return_value = {
        "parcel_acres": 0.5, "building_sqft": None, "in_wui_zone": None,
        "fire_station_distance_mi": None, "fire_station_name": None,
        "historical_fires": [], "site_slope_building_deg": None, "site_slope_parcel_deg": None,
        "map_image_path": None, "streetview_image_path": None,
        "streetview_status": None, "notes": [],
    }

    with patch("scripts.generate_eagle_cove_reports.render_report_html", return_value="<html></html>"):
        results = batch.generate_all(output_root=str(tmp_path))

    assert results["succeeded"] == ["2-23"]
    args, kwargs = mock_report_builder.compute_report.call_args
    assert args[2] == fallback_parcel["geometry"]


@patch("scripts.generate_eagle_cove_reports.report_builder")
@patch("generation.geometry")
@patch("scripts.generate_eagle_cove_reports.arcgis_client")
def test_no_footprint_in_parcel_passes_no_building_geometry(mock_client, mock_geometry, mock_report_builder, tmp_path):
    # When no footprint intersects the parcel, the report is still generated, with no
    # building geometry. (There is no largest-in-parcel fallback: it would apply the
    # same intersects filter to the same file, so it could never find anything.)
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {"features": [_ha_feature("2-23", "CEM-II-71-1AM")]}
    parcel = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_feature_by_property.return_value = parcel
    mock_geometry.find_nearest_feature_within.return_value = None
    mock_report_builder.compute_report.return_value = {
        "parcel_acres": 0.5, "building_sqft": None, "in_wui_zone": None,
        "fire_station_distance_mi": None, "fire_station_name": None,
        "historical_fires": [], "site_slope_building_deg": None, "site_slope_parcel_deg": None,
        "map_image_path": None, "streetview_image_path": None,
        "streetview_status": None, "notes": [],
    }

    with patch("scripts.generate_eagle_cove_reports.render_report_html", return_value="<html></html>"):
        results = batch.generate_all(output_root=str(tmp_path))

    assert results["succeeded"] == ["2-23"]
    args, kwargs = mock_report_builder.compute_report.call_args
    assert args[3] is None
    mock_geometry.find_largest_feature_within.assert_not_called()


@patch("scripts.generate_eagle_cove_reports.report_builder")
@patch("generation.geometry")
@patch("scripts.generate_eagle_cove_reports.arcgis_client")
def test_success_print_surfaces_point_in_polygon_fallback(mock_client, mock_geometry, mock_report_builder, tmp_path, capsys):
    # This is the exact wrong-parcel bug this feature exists to fix: if the fallback lookup
    # path fires, that must be visible in the output, not silently discarded.
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {"features": [_ha_feature("2-23", "CEM-II-71-1AM")]}
    fallback_parcel = {"geometry": {"type": "Polygon", "coordinates": [[[9, 9]]]}}
    mock_geometry.find_feature_by_property.return_value = None
    mock_geometry.find_containing_feature.return_value = fallback_parcel
    mock_geometry.find_nearest_feature_within.return_value = None
    mock_report_builder.compute_report.return_value = {
        "parcel_acres": 0.5, "building_sqft": None, "in_wui_zone": None,
        "fire_station_distance_mi": None, "fire_station_name": None,
        "historical_fires": [], "site_slope_building_deg": None, "site_slope_parcel_deg": None,
        "map_image_path": None, "streetview_image_path": None,
        "streetview_status": None, "notes": [],
    }

    with patch("scripts.generate_eagle_cove_reports.render_report_html", return_value="<html></html>"):
        batch.generate_all(output_root=str(tmp_path))

    out = capsys.readouterr().out
    assert "point-in-polygon fallback" in out


def test_render_report_html_includes_locations_of_concern():
    computed = _computed_stub()
    computed["locations_of_concern"] = [
        {"kind": "marker", "number": 1, "label": "Marker 1", "findings": "Unscreened vent",
         "recommendations": "Screen it", "photos": ["concern_1_1.jpg"]},
    ]

    html = batch.render_report_html(_eagle_cove_attrs(), computed)

    assert "Unscreened vent" in html
    assert 'src="images/concern_1_1.jpg"' in html
