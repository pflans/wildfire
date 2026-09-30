import base64
from unittest.mock import MagicMock, patch

import pytest

import config
import scripts.generate_eagle_cove_summary as summary


def _ha_feature(building_id, parcel_id, address="PARK CITY | 2691 EAGLE COVE DR",
                 status=None, assessor=None, assess_date=None, risk_rate=None,
                 lat=40.682, lon=-111.502):
    return {
        "attributes": {
            "BuildingID": building_id, "ParcelID": parcel_id, "UTAddPtID": address,
            "Status": status, "assessor": assessor, "assess_date": assess_date,
            "risk_rate": risk_rate,
        },
        "geometry": {"x": lon, "y": lat},
    }


@patch("scripts.generate_eagle_cove_summary.arcgis_public")
@patch("scripts.generate_eagle_cove_summary.geometry")
@patch("scripts.generate_eagle_cove_summary.arcgis_client")
def test_generates_one_row_per_property_sorted_by_address(mock_client, mock_geometry, mock_arcgis_public, tmp_path):
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {
        "features": [
            _ha_feature("2-1", "CEM-II-109-1AM", address="PARK CITY | 2688 EAGLE COVE DR"),
            _ha_feature("2-23", "CEM-II-71-1AM", address="PARK CITY | 2691 EAGLE COVE DR"),
        ],
    }
    parcel = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    building = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_feature_by_property.return_value = parcel
    mock_geometry.find_nearest_feature_within.return_value = building
    mock_geometry.bbox_with_padding.return_value = (-111.6, -111.59, 40.7, 40.71)
    mock_arcgis_public.fetch_world_imagery_crop.return_value = b"fake-png-bytes"

    output_path = str(tmp_path / "summary.html")
    summary.generate_summary(output_path=output_path)

    html = open(output_path).read()
    first_idx = html.index("2688 EAGLE COVE DR")
    second_idx = html.index("2691 EAGLE COVE DR")
    assert first_idx < second_idx  # sorted by address
    assert "2-1" in html and "2-23" in html
    expected_data_uri = "data:image/png;base64," + base64.b64encode(b"fake-png-bytes").decode("ascii")
    assert expected_data_uri in html


@patch("scripts.generate_eagle_cove_summary.arcgis_public")
@patch("scripts.generate_eagle_cove_summary.geometry")
@patch("scripts.generate_eagle_cove_summary.arcgis_client")
def test_property_with_no_resolvable_parcel_still_gets_a_row(mock_client, mock_geometry, mock_arcgis_public, tmp_path):
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {
        "features": [_ha_feature("1-1", " ", address="PARK CITY | 2769 GALLIVAN LOOP")],
    }
    mock_geometry.find_feature_by_property.return_value = None
    mock_geometry.find_containing_feature.return_value = None

    output_path = str(tmp_path / "summary.html")
    summary.generate_summary(output_path=output_path)

    html = open(output_path).read()
    assert "2769 GALLIVAN LOOP" in html
    assert "1-1" in html
    assert "No footprint" in html
    mock_arcgis_public.fetch_world_imagery_crop.assert_not_called()


@patch("scripts.generate_eagle_cove_summary.arcgis_public")
@patch("scripts.generate_eagle_cove_summary.geometry")
@patch("scripts.generate_eagle_cove_summary.arcgis_client")
def test_image_fetch_failure_degrades_to_placeholder_not_crash(mock_client, mock_geometry, mock_arcgis_public, tmp_path):
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {
        "features": [_ha_feature("2-23", "CEM-II-71-1AM")],
    }
    parcel = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    building = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_feature_by_property.return_value = parcel
    mock_geometry.find_nearest_feature_within.return_value = building
    mock_geometry.bbox_with_padding.return_value = (-111.6, -111.59, 40.7, 40.71)
    mock_arcgis_public.fetch_world_imagery_crop.side_effect = RuntimeError("imagery service down")

    output_path = str(tmp_path / "summary.html")
    summary.generate_summary(output_path=output_path)

    html = open(output_path).read()
    assert "2-23" in html
    assert "No footprint" in html


@patch("scripts.generate_eagle_cove_summary.arcgis_public")
@patch("scripts.generate_eagle_cove_summary.geometry")
@patch("scripts.generate_eagle_cove_summary.arcgis_client")
def test_bbox_padded_around_building_footprint_not_parcel(mock_client, mock_geometry, mock_arcgis_public, tmp_path):
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {"features": [_ha_feature("2-23", "CEM-II-71-1AM")]}
    parcel = {"geometry": {"type": "Polygon", "coordinates": [[[9, 9]]]}}
    building = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_feature_by_property.return_value = parcel
    mock_geometry.find_nearest_feature_within.return_value = building
    mock_geometry.bbox_with_padding.return_value = (-111.6, -111.59, 40.7, 40.71)
    mock_arcgis_public.fetch_world_imagery_crop.return_value = b"fake-png-bytes"

    output_path = str(tmp_path / "summary.html")
    summary.generate_summary(output_path=output_path)

    mock_geometry.bbox_with_padding.assert_called_once_with(building["geometry"], pad_m=5)


@patch("scripts.generate_eagle_cove_summary.arcgis_public")
@patch("scripts.generate_eagle_cove_summary.geometry")
@patch("scripts.generate_eagle_cove_summary.arcgis_client")
def test_exception_during_resolution_degrades_to_placeholder_not_crash(mock_client, mock_geometry, mock_arcgis_public, tmp_path):
    # A raised exception (malformed geometry, file error, etc.) must degrade this one
    # row to "No footprint", not abort the whole run and produce zero output.
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {
        "features": [_ha_feature("2-23", "CEM-II-71-1AM", address="PARK CITY | 2691 EAGLE COVE DR")],
    }
    mock_geometry.find_feature_by_property.side_effect = RuntimeError("malformed geometry")

    output_path = str(tmp_path / "summary.html")
    summary.generate_summary(output_path=output_path)

    html = open(output_path).read()
    assert "2691 EAGLE COVE DR" in html
    assert "2-23" in html
    assert "No footprint" in html


@patch("scripts.generate_eagle_cove_summary.arcgis_public")
@patch("scripts.generate_eagle_cove_summary.geometry")
@patch("scripts.generate_eagle_cove_summary.arcgis_client")
def test_parcel_fallback_to_point_in_polygon_succeeds(mock_client, mock_geometry, mock_arcgis_public, tmp_path):
    # Exact ParcelID match fails; point-in-polygon fallback succeeds — the fallback's
    # result must be the one actually used (not silently dropped).
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {"features": [_ha_feature("2-23", "CEM-II-71-1AM")]}
    fallback_parcel = {"geometry": {"type": "Polygon", "coordinates": [[[9, 9]]]}}
    building = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_feature_by_property.return_value = None
    mock_geometry.find_containing_feature.return_value = fallback_parcel
    mock_geometry.find_nearest_feature_within.return_value = building
    mock_geometry.bbox_with_padding.return_value = (-111.6, -111.59, 40.7, 40.71)
    mock_arcgis_public.fetch_world_imagery_crop.return_value = b"fake-png-bytes"

    output_path = str(tmp_path / "summary.html")
    summary.generate_summary(output_path=output_path)

    html = open(output_path).read()
    assert "No footprint" not in html
    expected_data_uri = "data:image/png;base64," + base64.b64encode(b"fake-png-bytes").decode("ascii")
    assert expected_data_uri in html
    mock_geometry.find_nearest_feature_within.assert_called_once_with(
        fallback_parcel["geometry"], 40.682, -111.502, config.EAGLE_COVE_FOOTPRINTS_GEOJSON_PATH
    )


@patch("scripts.generate_eagle_cove_summary.arcgis_public")
@patch("scripts.generate_eagle_cove_summary.geometry")
@patch("scripts.generate_eagle_cove_summary.arcgis_client")
def test_building_fails_entirely_still_gets_a_row(mock_client, mock_geometry, mock_arcgis_public, tmp_path):
    # Parcel resolves fine, but neither building lookup finds anything — still a row,
    # with a placeholder instead of a thumbnail.
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {
        "features": [_ha_feature("2-23", "CEM-II-71-1AM", address="PARK CITY | 2691 EAGLE COVE DR")],
    }
    parcel = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_feature_by_property.return_value = parcel
    mock_geometry.find_nearest_feature_within.return_value = None
    mock_geometry.find_largest_feature_within.return_value = None

    output_path = str(tmp_path / "summary.html")
    summary.generate_summary(output_path=output_path)

    html = open(output_path).read()
    assert "2691 EAGLE COVE DR" in html
    assert "No footprint" in html
    mock_arcgis_public.fetch_world_imagery_crop.assert_not_called()


@patch("scripts.generate_eagle_cove_summary.arcgis_public")
@patch("scripts.generate_eagle_cove_summary.geometry")
@patch("scripts.generate_eagle_cove_summary.arcgis_client")
def test_building_fallback_to_largest_in_parcel_succeeds(mock_client, mock_geometry, mock_arcgis_public, tmp_path):
    # Nearest-to-point building lookup fails; largest-in-parcel fallback succeeds — the
    # fallback's result must be the one actually used to produce a thumbnail.
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {"features": [_ha_feature("2-23", "CEM-II-71-1AM")]}
    parcel = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    fallback_building = {"geometry": {"type": "Polygon", "coordinates": [[[7, 7]]]}}
    mock_geometry.find_feature_by_property.return_value = parcel
    mock_geometry.find_nearest_feature_within.return_value = None
    mock_geometry.find_largest_feature_within.return_value = fallback_building
    mock_geometry.bbox_with_padding.return_value = (-111.6, -111.59, 40.7, 40.71)
    mock_arcgis_public.fetch_world_imagery_crop.return_value = b"fake-png-bytes"

    output_path = str(tmp_path / "summary.html")
    summary.generate_summary(output_path=output_path)

    html = open(output_path).read()
    assert "No footprint" not in html
    expected_data_uri = "data:image/png;base64," + base64.b64encode(b"fake-png-bytes").decode("ascii")
    assert expected_data_uri in html
    mock_geometry.bbox_with_padding.assert_called_once_with(fallback_building["geometry"], pad_m=5)


@patch("scripts.generate_eagle_cove_summary.arcgis_public")
@patch("scripts.generate_eagle_cove_summary.geometry")
@patch("scripts.generate_eagle_cove_summary.arcgis_client")
def test_null_geometry_on_one_property_does_not_abort_the_whole_run(mock_client, mock_geometry, mock_arcgis_public, tmp_path):
    # A record with missing/null geometry (which ArcGIS can return) must degrade to a
    # placeholder row like any other resolution failure -- not crash before any output
    # is written, taking every other property down with it.
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {
        "features": [
            _ha_feature("1-99", "SOME-PARCEL", address="PARK CITY | 1 BROKEN GEOMETRY LN"),
            _ha_feature("2-23", "CEM-II-71-1AM", address="PARK CITY | 2691 EAGLE COVE DR"),
        ],
    }
    mock_client.fetch_all_features.return_value["features"][0]["geometry"] = None
    parcel = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    building = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_feature_by_property.return_value = parcel
    mock_geometry.find_nearest_feature_within.return_value = building
    mock_geometry.bbox_with_padding.return_value = (-111.6, -111.59, 40.7, 40.71)
    mock_arcgis_public.fetch_world_imagery_crop.return_value = b"fake-png-bytes"

    output_path = str(tmp_path / "summary.html")
    summary.generate_summary(output_path=output_path)

    html = open(output_path).read()
    assert "1-99" in html
    assert "1 BROKEN GEOMETRY LN" in html
    assert "2-23" in html
    assert "2691 EAGLE COVE DR" in html
