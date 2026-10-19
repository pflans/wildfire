"""Parcel lookup across the Summit and Wasatch county files (#127), with real geometry."""
import json
import logging
from types import SimpleNamespace
from unittest.mock import patch

import pytest

import config
import generation
import report_builder


def _parcel(parcel_id, center_lon, center_lat, half_size_deg=0.001):
    left, right = center_lon - half_size_deg, center_lon + half_size_deg
    bottom, top = center_lat - half_size_deg, center_lat + half_size_deg
    return {
        "type": "Feature",
        "properties": {"PARCEL_ID": parcel_id},
        "geometry": {"type": "Polygon", "coordinates": [[
            [left, bottom], [right, bottom], [right, top], [left, top], [left, bottom],
        ]]},
    }


def _write(path, features):
    path.write_text(json.dumps({"type": "FeatureCollection", "features": features}))
    return str(path)


# At this latitude 0.0001 deg of longitude is about 8.5 m. NEAR_POINT is in no parcel: SUMMIT-2's
# east edge is about 15 m west of it and WASATCH-2's west edge about 8.5 m east of it.
NEAR_POINT = (40.62, -111.48)


@pytest.fixture
def counties(tmp_path, monkeypatch):
    summit = _write(tmp_path / "summit.geojson", [
        _parcel("SUMMIT-1", -111.50, 40.68),
        _parcel("SUMMIT-2", -111.48 - 0.00018 - 0.001, 40.62),
    ])
    wasatch = _write(tmp_path / "wasatch.geojson", [
        _parcel("WASATCH-1", -111.45, 40.62),
        _parcel("WASATCH-2", -111.48 + 0.0001 + 0.001, 40.62),
    ])
    monkeypatch.setattr(config, "PARCELS_GEOJSON_PATHS", [summit, wasatch])
    return summit, wasatch


@pytest.mark.parametrize("point, parcel_id", [
    ((40.68, -111.50), "SUMMIT-1"),
    ((40.62, -111.45), "WASATCH-1"),
])
def test_point_in_either_county_finds_its_parcel(counties, point, parcel_id):
    parcel, note = report_builder.find_eagle_cove_parcel(" ", point)
    assert parcel["properties"]["PARCEL_ID"] == parcel_id
    assert note == "parcel: point-in-polygon fallback"


def test_parcel_id_matches_in_the_second_county_file(counties):
    parcel, note = report_builder.find_eagle_cove_parcel("WASATCH-1", None)
    assert parcel["properties"]["PARCEL_ID"] == "WASATCH-1"
    assert note is None


def test_point_in_no_parcel_falls_back_to_the_nearest_parcel_in_any_county(counties):
    parcel, note = report_builder.find_eagle_cove_parcel(None, NEAR_POINT)
    assert parcel["properties"]["PARCEL_ID"] == "WASATCH-2"
    assert note == "parcel: nearest parcel fallback"


def test_point_far_from_every_parcel_finds_none(counties):
    assert report_builder.find_eagle_cove_parcel(None, (41.0, -112.0)) == (None, None)


def test_missing_county_file_is_skipped_with_a_warning(counties, tmp_path, monkeypatch, caplog):
    summit, _ = counties
    missing = str(tmp_path / "no_such_county.geojson")
    monkeypatch.setattr(config, "PARCELS_GEOJSON_PATHS", [missing, summit])
    with caplog.at_level(logging.WARNING, logger="geometry"):
        parcel, _ = report_builder.find_eagle_cove_parcel(None, (40.68, -111.50))
    assert parcel["properties"]["PARCEL_ID"] == "SUMMIT-1"
    assert f"GeoJSON file {missing} not found; skipping it" in caplog.text


@pytest.mark.parametrize("point, parcel_id, notes", [
    ((40.62, -111.45), "WASATCH-1", []),
    (NEAR_POINT, "WASATCH-2", ["parcel: nearest parcel fallback"]),
])
def test_default_locate_searches_every_county(counties, point, parcel_id, notes):
    lat, lon = point
    with patch("generation.db.list_features", return_value=[{"lat": lat, "lon": lon}]), \
            patch("generation.arcgis_public.fetch_geojson_features_in_bbox", return_value=[]), \
            patch("generation.geometry.find_largest_feature_within", return_value={"geometry": {}}):
        _, _, parcel, _, found_notes = generation._locate_default(1, SimpleNamespace(db_path=None))
    assert parcel["properties"]["PARCEL_ID"] == parcel_id
    assert found_notes == notes
