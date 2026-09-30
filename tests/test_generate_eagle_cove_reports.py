import json
from unittest.mock import MagicMock, patch

import pytest

import scripts.generate_eagle_cove_reports as batch


def _ha_feature(building_id, parcel_id, lat=40.682, lon=-111.502):
    return {
        "attributes": {"BuildingID": building_id, "ParcelID": parcel_id, "UTAddPtID": "PARK CITY | X"},
        "geometry": {"x": lon, "y": lat},
    }


@patch("scripts.generate_eagle_cove_reports.report_builder")
@patch("scripts.generate_eagle_cove_reports.geometry")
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
        "map_image_path": "images/map.png", "elevation_image_path": "images/elevation.png",
        "zones_map_image_path": "images/zones_map.png", "streetview_image_path": "images/streetview.jpg",
        "streetview_status": "OK", "notes": [],
    }

    with patch("scripts.generate_eagle_cove_reports.render_report_html", return_value="<html></html>"):
        results = batch.generate_all(output_root=str(tmp_path))

    assert (tmp_path / "2-23" / "index.html").exists()
    assert (tmp_path / "2-1" / "index.html").exists()
    assert len(results["succeeded"]) == 2
    assert results["failed"] == []


@patch("scripts.generate_eagle_cove_reports.report_builder")
@patch("scripts.generate_eagle_cove_reports.geometry")
@patch("scripts.generate_eagle_cove_reports.arcgis_client")
def test_one_failure_does_not_stop_the_batch(mock_client, mock_geometry, mock_report_builder, tmp_path):
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {
        "features": [_ha_feature("2-23", "CEM-II-71-1AM"), _ha_feature("2-1", "CEM-II-109-1AM")],
    }
    mock_geometry.find_feature_by_property.side_effect = [None, {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}]
    mock_geometry.find_containing_feature.return_value = None
    mock_geometry.find_nearest_feature_within.return_value = None
    mock_report_builder.compute_report.return_value = {
        "parcel_acres": 0.5, "building_sqft": None, "in_wui_zone": None,
        "fire_station_distance_mi": None, "fire_station_name": None,
        "historical_fires": [], "site_slope_building_deg": None, "site_slope_parcel_deg": None,
        "map_image_path": None, "elevation_image_path": None,
        "zones_map_image_path": None, "streetview_image_path": None,
        "streetview_status": None, "notes": [],
    }

    with patch("scripts.generate_eagle_cove_reports.render_report_html", return_value="<html></html>"):
        results = batch.generate_all(output_root=str(tmp_path))

    assert len(results["failed"]) == 1
    assert results["failed"][0]["building_id"] == "2-23"
    assert len(results["succeeded"]) == 1


@patch("scripts.generate_eagle_cove_reports.report_builder")
@patch("scripts.generate_eagle_cove_reports.geometry")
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
        "map_image_path": None, "elevation_image_path": None,
        "zones_map_image_path": None, "streetview_image_path": None,
        "streetview_status": None, "notes": [],
    }

    with patch("scripts.generate_eagle_cove_reports.render_report_html", return_value="<html></html>"):
        results = batch.generate_all(output_root=str(tmp_path), only_building_id="2-23")

    assert len(results["succeeded"]) == 1
    assert results["succeeded"][0] == "2-23"
    assert not (tmp_path / "2-1").exists()


@patch("scripts.generate_eagle_cove_reports.report_builder")
@patch("scripts.generate_eagle_cove_reports.geometry")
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
@patch("scripts.generate_eagle_cove_reports.geometry")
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
    mock_geometry.find_largest_feature_within.return_value = None
    mock_report_builder.compute_report.return_value = {
        "parcel_acres": 0.5, "building_sqft": None, "in_wui_zone": None,
        "fire_station_distance_mi": None, "fire_station_name": None,
        "historical_fires": [], "site_slope_building_deg": None, "site_slope_parcel_deg": None,
        "map_image_path": None, "elevation_image_path": None,
        "zones_map_image_path": None, "streetview_image_path": None,
        "streetview_status": None, "notes": [],
    }

    with patch("scripts.generate_eagle_cove_reports.render_report_html", return_value="<html></html>"):
        results = batch.generate_all(output_root=str(tmp_path))

    assert results["succeeded"] == ["2-23"]
    args, kwargs = mock_report_builder.compute_report.call_args
    assert args[2] == fallback_parcel["geometry"]


@patch("scripts.generate_eagle_cove_reports.report_builder")
@patch("scripts.generate_eagle_cove_reports.geometry")
@patch("scripts.generate_eagle_cove_reports.arcgis_client")
def test_building_fallback_to_largest_in_parcel_is_used_when_nearest_fails(mock_client, mock_geometry, mock_report_builder, tmp_path):
    # Safety-critical ordering: nearest-to-point is tried first (this development can have
    # multiple buildings per parcel); largest-in-parcel is only a fallback, and when it's
    # the one that succeeds, ITS geometry must be what actually gets used.
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {"features": [_ha_feature("2-23", "CEM-II-71-1AM")]}
    parcel = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    fallback_building = {"geometry": {"type": "Polygon", "coordinates": [[[7, 7]]]}}
    mock_geometry.find_feature_by_property.return_value = parcel
    mock_geometry.find_nearest_feature_within.return_value = None
    mock_geometry.find_largest_feature_within.return_value = fallback_building
    mock_report_builder.compute_report.return_value = {
        "parcel_acres": 0.5, "building_sqft": 2000, "in_wui_zone": None,
        "fire_station_distance_mi": None, "fire_station_name": None,
        "historical_fires": [], "site_slope_building_deg": None, "site_slope_parcel_deg": None,
        "map_image_path": None, "elevation_image_path": None,
        "zones_map_image_path": None, "streetview_image_path": None,
        "streetview_status": None, "notes": [],
    }

    with patch("scripts.generate_eagle_cove_reports.render_report_html", return_value="<html></html>"):
        results = batch.generate_all(output_root=str(tmp_path))

    assert results["succeeded"] == ["2-23"]
    args, kwargs = mock_report_builder.compute_report.call_args
    assert args[3] == fallback_building["geometry"]
