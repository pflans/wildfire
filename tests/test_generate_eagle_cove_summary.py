import base64
from unittest.mock import MagicMock, patch

import pytest

import config
from arcgis_public import ImageryFetchError
import scripts.generate_eagle_cove_summary as summary
import summary_sheet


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


@patch("summary_sheet.arcgis_public")
@patch("summary_sheet.geometry")
@patch("summary_sheet.arcgis_client")
def test_generates_one_row_per_property_grouped_and_sorted_by_building_id(mock_client, mock_geometry, mock_arcgis_public, tmp_path):
    # Phases group together, and units within a phase sort numerically (2-1 before
    # 2-2 before 2-23), not lexicographically (which would put "2-2" after "2-23").
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {
        "features": [
            _ha_feature("2-23", "CEM-II-71-1AM"),
            _ha_feature("1-3", "CEM-I-3"),
            _ha_feature("2-2", "CEM-II-2"),
            _ha_feature("2-1", "CEM-II-109-1AM"),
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
    indexes = {bid: html.index(f">{bid}<") for bid in ("1-3", "2-1", "2-2", "2-23")}
    assert indexes["1-3"] < indexes["2-1"] < indexes["2-2"] < indexes["2-23"]
    expected_data_uri = "data:image/png;base64," + base64.b64encode(b"fake-png-bytes").decode("ascii")
    assert expected_data_uri in html


def test_building_id_sort_key_groups_by_phase_then_unit_numerically():
    ids = ["2-23", "1-3", "2-2", "2-1", "1-10", "1-2"]
    ids.sort(key=summary_sheet._building_id_sort_key)
    assert ids == ["1-2", "1-3", "1-10", "2-1", "2-2", "2-23"]


def test_building_id_sort_key_handles_malformed_ids_without_crashing():
    ids = ["2-1", "not-a-valid-id", None, "1-1"]
    ids.sort(key=summary_sheet._building_id_sort_key)
    assert ids[:2] == ["1-1", "2-1"]  # well-formed ids sort first, in order


@patch("summary_sheet.arcgis_public")
@patch("summary_sheet.geometry")
@patch("summary_sheet.arcgis_client")
def test_property_with_no_resolvable_parcel_still_gets_a_row(mock_client, mock_geometry, mock_arcgis_public, tmp_path):
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {
        "features": [_ha_feature("1-1", " ", address="PARK CITY | 2769 GALLIVAN LOOP")],
    }
    mock_geometry.find_feature_by_property.return_value = None
    mock_geometry.find_containing_feature.return_value = None
    mock_geometry.find_nearest_feature.return_value = None

    output_path = str(tmp_path / "summary.html")
    summary.generate_summary(output_path=output_path)

    html = open(output_path).read()
    assert "2769 GALLIVAN LOOP" in html
    assert "1-1" in html
    assert "No parcel found" in html
    # A blank ParcelID must not be looked up: it would match the first parcel with no
    # PARCEL_ID and show another property's thumbnail.
    mock_geometry.find_feature_by_property.assert_not_called()
    mock_arcgis_public.fetch_world_imagery_crop.assert_not_called()


@patch("summary_sheet.arcgis_public")
@patch("summary_sheet.geometry")
@patch("summary_sheet.arcgis_client")
@patch("summary_sheet.time.sleep")
def test_image_fetch_failure_degrades_to_placeholder_not_crash(mock_sleep, mock_client, mock_geometry, mock_arcgis_public, tmp_path):
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {
        "features": [_ha_feature("2-23", "CEM-II-71-1AM")],
    }
    parcel = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    building = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_feature_by_property.return_value = parcel
    mock_geometry.find_nearest_feature_within.return_value = building
    mock_geometry.bbox_with_padding.return_value = (-111.6, -111.59, 40.7, 40.71)
    mock_arcgis_public.fetch_world_imagery_crop.side_effect = ImageryFetchError("imagery service down", status_code=500)

    output_path = str(tmp_path / "summary.html")
    summary.generate_summary(output_path=output_path)

    html = open(output_path).read()
    assert "2-23" in html
    assert "Imagery unavailable" in html
    # Retried before giving up (IMAGERY_RETRY_ATTEMPTS=2 -> 3 total calls), with no real delay.
    assert mock_arcgis_public.fetch_world_imagery_crop.call_count == 3
    assert mock_sleep.call_count == 2


@patch("summary_sheet.arcgis_public")
@patch("summary_sheet.geometry")
@patch("summary_sheet.arcgis_client")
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


@patch("summary_sheet.arcgis_public")
@patch("summary_sheet.geometry")
@patch("summary_sheet.arcgis_client")
def test_exception_during_resolution_degrades_to_placeholder_not_crash(mock_client, mock_geometry, mock_arcgis_public, tmp_path):
    # A raised exception (malformed geometry, file error, etc.) must degrade this one
    # row to "No parcel found", not abort the whole run and produce zero output.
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
    assert "Imagery unavailable" in html


@patch("summary_sheet.arcgis_public")
@patch("summary_sheet.geometry")
@patch("summary_sheet.arcgis_client")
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
    assert 'class="no-thumbnail"' not in html
    expected_data_uri = "data:image/png;base64," + base64.b64encode(b"fake-png-bytes").decode("ascii")
    assert expected_data_uri in html
    mock_geometry.find_nearest_feature_within.assert_called_once_with(
        fallback_parcel["geometry"], 40.682, -111.502, config.EAGLE_COVE_FOOTPRINTS_GEOJSON_PATH
    )


@patch("summary_sheet.arcgis_public")
@patch("summary_sheet.geometry")
@patch("summary_sheet.arcgis_client")
def test_blank_parcel_id_falls_back_to_the_nearest_parcel(mock_client, mock_geometry, mock_arcgis_public, tmp_path):
    # BuildingID 1-1 has ParcelID " " and its point lies just outside every parcel.
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {"features": [_ha_feature("1-1", " ")]}
    nearest_parcel = {"geometry": {"type": "Polygon", "coordinates": [[[9, 9]]]}}
    mock_geometry.find_containing_feature.return_value = None
    mock_geometry.find_nearest_feature.return_value = nearest_parcel
    mock_geometry.find_nearest_feature_within.return_value = None
    mock_geometry.bbox_with_padding.return_value = (-111.6, -111.59, 40.7, 40.71)
    mock_arcgis_public.fetch_world_imagery_crop.return_value = b"fake-png-bytes"

    output_path = str(tmp_path / "summary.html")
    summary.generate_summary(output_path=output_path)

    assert "data:image/png;base64," in open(output_path).read()
    mock_geometry.find_feature_by_property.assert_not_called()
    mock_geometry.bbox_with_padding.assert_called_once_with(nearest_parcel["geometry"], pad_m=5)


@patch("summary_sheet.arcgis_public")
@patch("summary_sheet.geometry")
@patch("summary_sheet.arcgis_client")
def test_building_fails_entirely_falls_back_to_parcel_thumbnail(mock_client, mock_geometry, mock_arcgis_public, tmp_path):
    # Parcel resolves fine, but no building footprint intersects it (a real gap in
    # the Microsoft footprints dataset for some structures) — falls back to an aerial
    # crop of the parcel itself rather than showing nothing.
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {
        "features": [_ha_feature("2-23", "CEM-II-71-1AM", address="PARK CITY | 2691 EAGLE COVE DR")],
    }
    parcel = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_feature_by_property.return_value = parcel
    mock_geometry.find_nearest_feature_within.return_value = None
    mock_geometry.bbox_with_padding.return_value = (-111.6, -111.59, 40.7, 40.71)
    mock_arcgis_public.fetch_world_imagery_crop.return_value = b"fake-png-bytes"

    output_path = str(tmp_path / "summary.html")
    summary.generate_summary(output_path=output_path)

    html = open(output_path).read()
    assert "2691 EAGLE COVE DR" in html
    assert 'class="no-thumbnail"' not in html
    expected_data_uri = "data:image/png;base64," + base64.b64encode(b"fake-png-bytes").decode("ascii")
    assert expected_data_uri in html
    mock_geometry.bbox_with_padding.assert_called_once_with(parcel["geometry"], pad_m=5)


@patch("summary_sheet.arcgis_public")
@patch("summary_sheet.geometry")
@patch("summary_sheet.arcgis_client")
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
    # 1-99's ParcelID does not match, and with no point there is no point-in-polygon
    # fallback either, so 1-99 has no thumbnail. 2-23 resolves normally.
    mock_geometry.find_feature_by_property.side_effect = (
        lambda path, key, value: parcel if value == "CEM-II-71-1AM" else None
    )
    mock_geometry.find_containing_feature.return_value = None
    mock_geometry.find_nearest_feature.return_value = None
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
    assert 'alt="Aerial view of 2-23"' in html
    assert 'alt="Aerial view of 1-99"' not in html
    assert "No parcel found" in html
    mock_geometry.find_containing_feature.assert_not_called()


@patch("summary_sheet.arcgis_public")
@patch("summary_sheet.geometry")
@patch("summary_sheet.arcgis_client")
def test_null_geometry_still_gets_parcel_thumbnail_via_parcel_id(mock_client, mock_geometry, mock_arcgis_public, tmp_path):
    # The ParcelID match does not need a point, so a null geometry must not skip it. With
    # no point to pick the nearest building, the row falls back to the parcel crop.
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {"features": [_ha_feature("1-99", "SOME-PARCEL")]}
    mock_client.fetch_all_features.return_value["features"][0]["geometry"] = None
    parcel = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_feature_by_property.return_value = parcel
    mock_geometry.bbox_with_padding.return_value = (-111.6, -111.59, 40.7, 40.71)
    mock_arcgis_public.fetch_world_imagery_crop.return_value = b"fake-png-bytes"

    output_path = str(tmp_path / "summary.html")
    summary.generate_summary(output_path=output_path)

    html = open(output_path).read()
    assert 'alt="Aerial view of 1-99"' in html
    mock_geometry.find_nearest_feature_within.assert_not_called()
    mock_geometry.bbox_with_padding.assert_called_once_with(parcel["geometry"], pad_m=5)


@patch("summary_sheet.arcgis_public")
@patch("summary_sheet.geometry")
@patch("summary_sheet.arcgis_client")
@patch("summary_sheet.time.sleep")
def test_permanent_image_fetch_error_is_not_retried(mock_sleep, mock_client, mock_geometry, mock_arcgis_public, tmp_path):
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {"features": [_ha_feature("2-23", "CEM-II-71-1AM")]}
    parcel = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_feature_by_property.return_value = parcel
    mock_geometry.find_nearest_feature_within.return_value = None
    mock_geometry.bbox_with_padding.return_value = (-111.6, -111.59, 40.7, 40.71)
    mock_arcgis_public.fetch_world_imagery_crop.side_effect = ImageryFetchError("bad bbox", status_code=400)

    output_path = str(tmp_path / "summary.html")
    summary.generate_summary(output_path=output_path)

    html = open(output_path).read()
    assert "Imagery unavailable" in html
    assert mock_arcgis_public.fetch_world_imagery_crop.call_count == 1
    mock_sleep.assert_not_called()


@patch("summary_sheet.arcgis_public")
@patch("summary_sheet.geometry")
@patch("summary_sheet.arcgis_client")
def test_assess_date_is_formatted_and_zero_risk_rate_is_shown(mock_client, mock_geometry, mock_arcgis_public, tmp_path):
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {
        "features": [_ha_feature("2-23", "CEM-II-71-1AM", assess_date=1727654400000, risk_rate=0)],
    }
    mock_geometry.find_feature_by_property.return_value = None
    mock_geometry.find_containing_feature.return_value = None
    mock_geometry.find_nearest_feature.return_value = None

    output_path = str(tmp_path / "summary.html")
    summary.generate_summary(output_path=output_path)

    html = open(output_path).read()
    assert "1727654400000" not in html
    assert "Sep 30, 2024" in html
    assert "<td>0</td>" in html


def _related_feature(building_id):
    return {"attributes": {"BuildingID": building_id}, "geometry": {"x": -111.5, "y": 40.68}}


def _fetch_by_layer(ha_features, related_by_url):
    """fetch_all_features side effect: the HA layer returns ha_features, each related
    layer URL returns its list from related_by_url (or raises it, if it's an exception)."""
    def fetch(token, layer_url, **kwargs):
        if layer_url == config.EAGLE_COVE_HA_LAYER_URL:
            return {"features": ha_features}
        result = related_by_url.get(layer_url, [])
        if isinstance(result, Exception):
            raise result
        return {"features": result}
    return fetch


def _related_cells(html, building_id):
    """The related-count cell texts in the row for building_id, in column order."""
    row = html[html.index(f"<td>{building_id}</td>"):]
    row = row[:row.index("</tr>")]
    cells = row.split('<td class="related-count">')[1:]
    return [cell[:cell.index("</td>")].strip() for cell in cells]


@patch("summary_sheet.arcgis_public")
@patch("summary_sheet.geometry")
@patch("summary_sheet.arcgis_client")
def test_related_point_counts_are_shown_per_building(mock_client, mock_geometry, mock_arcgis_public, tmp_path):
    (hardening_url, trim_url, removal_url) = [url for _, url in config.EAGLE_COVE_RELATED_LAYERS]
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.side_effect = _fetch_by_layer(
        [_ha_feature("1-3", "CEM-I-3"), _ha_feature("2-23", "CEM-II-71-1AM")],
        {
            hardening_url: [_related_feature("2-23"), _related_feature("2-23"), _related_feature("1-3")],
            # Whitespace around the BuildingID still matches; points with no BuildingID
            # aren't counted against any property.
            trim_url: [_related_feature(" 2-23 "), _related_feature(None), _related_feature("")],
            removal_url: [],
        },
    )
    mock_geometry.find_feature_by_property.return_value = None
    mock_geometry.find_containing_feature.return_value = None
    mock_geometry.find_nearest_feature.return_value = None

    output_path = str(tmp_path / "summary.html")
    summary.generate_summary(output_path=output_path)

    html = open(output_path).read()
    for label, _ in config.EAGLE_COVE_RELATED_LAYERS:
        assert f'<th class="related-count">{label}</th>' in html
    assert _related_cells(html, "1-3") == ["1", "0", "0"]
    assert _related_cells(html, "2-23") == ["2", "1", "0"]


@patch("summary_sheet.arcgis_public")
@patch("summary_sheet.geometry")
@patch("summary_sheet.arcgis_client")
def test_failed_related_layer_shows_dash_not_zero(mock_client, mock_geometry, mock_arcgis_public, tmp_path):
    (hardening_url, trim_url, _) = [url for _, url in config.EAGLE_COVE_RELATED_LAYERS]
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.side_effect = _fetch_by_layer(
        [_ha_feature("2-23", "CEM-II-71-1AM")],
        {
            hardening_url: RuntimeError("Feature layer query failed: layer not shared"),
            trim_url: [_related_feature("2-23")],
        },
    )
    mock_geometry.find_feature_by_property.return_value = None
    mock_geometry.find_containing_feature.return_value = None
    mock_geometry.find_nearest_feature.return_value = None

    output_path = str(tmp_path / "summary.html")
    summary.generate_summary(output_path=output_path)

    html = open(output_path).read()
    assert _related_cells(html, "2-23") == ["—", "1", "0"]
