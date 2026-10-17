import json

import pytest

import geometry


def _write_geojson(tmp_path, features):
    path = tmp_path / "test.geojson"
    path.write_text(json.dumps({"type": "FeatureCollection", "features": features}))
    return str(path)


def _square_feature(objectid, center_lon, center_lat, half_size_deg):
    coords = [
        [center_lon - half_size_deg, center_lat - half_size_deg],
        [center_lon + half_size_deg, center_lat - half_size_deg],
        [center_lon + half_size_deg, center_lat + half_size_deg],
        [center_lon - half_size_deg, center_lat + half_size_deg],
        [center_lon - half_size_deg, center_lat - half_size_deg],
    ]
    return {
        "type": "Feature",
        "properties": {"OBJECTID": objectid},
        "geometry": {"type": "Polygon", "coordinates": [coords]},
    }


def test_find_containing_feature_returns_match(tmp_path):
    features = [_square_feature(1, 0.0, 0.0, 0.01)]
    path = _write_geojson(tmp_path, features)

    result = geometry.find_containing_feature(0.0, 0.0, path)

    assert result is not None
    assert result["properties"]["OBJECTID"] == 1


def test_find_containing_feature_returns_none_when_outside(tmp_path):
    features = [_square_feature(1, 0.0, 0.0, 0.01)]
    path = _write_geojson(tmp_path, features)

    result = geometry.find_containing_feature(5.0, 5.0, path)

    assert result is None


def test_find_nearest_feature_returns_close_match(tmp_path):
    features = [_square_feature(1, 0.0, 0.0, 0.01)]
    path = _write_geojson(tmp_path, features)

    result = geometry.find_nearest_feature(0.0, 0.0101, path, max_distance_m=25)

    assert result is not None
    assert result["properties"]["OBJECTID"] == 1


def test_find_nearest_feature_returns_none_when_too_far(tmp_path):
    features = [_square_feature(1, 0.0, 0.0, 0.01)]
    path = _write_geojson(tmp_path, features)

    result = geometry.find_nearest_feature(0.0, 1.0, path, max_distance_m=25)

    assert result is None


def test_polygon_area_m2_matches_expected_for_equator_square(tmp_path):
    feature = _square_feature(1, 0.0, 0.0, 0.01)

    area = geometry.polygon_area_m2(feature["geometry"])

    side_m = 0.02 * 111320
    expected = side_m ** 2
    assert area == pytest.approx(expected, rel=0.02)


def test_acres_conversion():
    assert geometry.acres(4046.8564224) == pytest.approx(1.0)


def test_square_feet_conversion():
    assert geometry.square_feet(0.09290304) == pytest.approx(1.0)


def test_find_largest_feature_within_picks_biggest_intersecting_building(tmp_path):
    parcel = _square_feature(1, 0.0, 0.0, 0.01)["geometry"]
    small_building = _square_feature(10, 0.003, 0.003, 0.001)  # small, inside parcel
    large_building = _square_feature(20, -0.003, -0.003, 0.003)  # bigger, inside parcel
    outside_building = _square_feature(30, 0.5, 0.5, 0.002)  # far outside parcel
    path = _write_geojson(tmp_path, [small_building, large_building, outside_building])

    result = geometry.find_largest_feature_within(parcel, path)

    assert result is not None
    assert result["properties"]["OBJECTID"] == 20


def test_find_largest_feature_within_returns_none_when_nothing_intersects(tmp_path):
    parcel = _square_feature(1, 0.0, 0.0, 0.01)["geometry"]
    outside_building = _square_feature(30, 0.5, 0.5, 0.002)
    path = _write_geojson(tmp_path, [outside_building])

    result = geometry.find_largest_feature_within(parcel, path)

    assert result is None


def test_find_largest_feature_within_accepts_feature_list():
    parcel = _square_feature(1, 0.0, 0.0, 0.01)["geometry"]
    small_building = _square_feature(10, 0.003, 0.003, 0.001)
    large_building = _square_feature(20, -0.003, -0.003, 0.003)
    larger_outside_building = _square_feature(30, 0.5, 0.5, 0.005)

    result = geometry.find_largest_feature_within(
        parcel, features=[small_building, large_building, larger_outside_building],
    )

    assert result["properties"]["OBJECTID"] == 20


def test_find_largest_feature_within_empty_feature_list_returns_none():
    parcel = _square_feature(1, 0.0, 0.0, 0.01)["geometry"]

    assert geometry.find_largest_feature_within(parcel, features=[]) is None


def test_find_feature_by_property_returns_match(tmp_path):
    features = [
        _square_feature(1, 0.0, 0.0, 0.01),
        _square_feature(2, 5.0, 5.0, 0.01),
    ]
    features[0]["properties"]["PARCEL_ID"] = "AAA-1"
    features[1]["properties"]["PARCEL_ID"] = "BBB-2"
    path = _write_geojson(tmp_path, features)

    result = geometry.find_feature_by_property(path, "PARCEL_ID", "BBB-2")

    assert result is not None
    assert result["properties"]["OBJECTID"] == 2


def test_find_feature_by_property_returns_none_when_no_match(tmp_path):
    features = [_square_feature(1, 0.0, 0.0, 0.01)]
    features[0]["properties"]["PARCEL_ID"] = "AAA-1"
    path = _write_geojson(tmp_path, features)

    result = geometry.find_feature_by_property(path, "PARCEL_ID", "ZZZ-9")

    assert result is None


def test_nearest_point_m_picks_closest_point():
    points = [
        (40.8, -111.6, "far"),
        (40.701, -111.6, "near"),
        (41.5, -111.6, "farthest"),
    ]

    distance_m, payload = geometry.nearest_point_m(40.7, -111.6, points)

    assert payload == "near"
    assert distance_m == pytest.approx(111.2, rel=0.05)


def test_nearest_point_m_returns_none_for_empty_list():
    assert geometry.nearest_point_m(40.7, -111.6, []) is None


def test_polygons_sorted_by_distance_m_orders_nearest_first():
    near = _square_feature(1, 0.0, 0.0, 0.001)
    far = _square_feature(2, 1.0, 1.0, 0.001)
    features = [
        {"attributes": far["properties"], "geometry": {"rings": far["geometry"]["coordinates"]}},
        {"attributes": near["properties"], "geometry": {"rings": near["geometry"]["coordinates"]}},
    ]

    results = geometry.polygons_sorted_by_distance_m(0.002, 0.002, features)

    assert [feature["attributes"]["OBJECTID"] for _, feature in results] == [1, 2]
    assert results[0][0] < results[1][0]


def test_polygons_sorted_by_distance_m_zero_distance_when_point_inside():
    inside = _square_feature(1, 0.0, 0.0, 0.01)
    features = [
        {"attributes": inside["properties"], "geometry": {"rings": inside["geometry"]["coordinates"]}},
    ]

    results = geometry.polygons_sorted_by_distance_m(0.0, 0.0, features)

    assert results[0][0] == pytest.approx(0.0, abs=1e-6)


def test_polygons_sorted_by_distance_m_returns_empty_list_for_no_features():
    assert geometry.polygons_sorted_by_distance_m(0.0, 0.0, []) == []


def test_polygons_sorted_by_distance_m_skips_features_without_geometry():
    features = [{"attributes": {"OBJECTID": 1}, "geometry": None}]

    assert geometry.polygons_sorted_by_distance_m(0.0, 0.0, features) == []


def test_find_nearest_feature_within_picks_closest_of_two_intersecting(tmp_path):
    parcel = _square_feature(1, 0.0, 0.0, 0.02)["geometry"]
    near_building = _square_feature(2, 0.005, 0.005, 0.001)
    far_building = _square_feature(3, 0.015, 0.015, 0.001)
    path = _write_geojson(tmp_path, [near_building, far_building])

    result = geometry.find_nearest_feature_within(parcel, lat=0.005, lon=0.005, geojson_path=path)

    assert result["properties"]["OBJECTID"] == 2


def test_find_nearest_feature_within_returns_none_when_nothing_intersects(tmp_path):
    parcel = _square_feature(1, 0.0, 0.0, 0.01)["geometry"]
    outside_building = _square_feature(2, 5.0, 5.0, 0.01)
    path = _write_geojson(tmp_path, [outside_building])

    result = geometry.find_nearest_feature_within(parcel, lat=0.0, lon=0.0, geojson_path=path)

    assert result is None


def test_find_nearest_feature_within_accepts_loaded_features():
    area = _square_feature(1, 0.0, 0.0, 0.02)["geometry"]
    near_building = _square_feature(2, 0.005, 0.005, 0.001)
    far_building = _square_feature(3, 0.015, 0.015, 0.001)

    result = geometry.find_nearest_feature_within(
        area, lat=0.005, lon=0.005, features=[far_building, near_building])

    assert result["properties"]["OBJECTID"] == 2


def test_point_buffer_is_a_closed_ring_radius_meters_from_the_point():
    lat, lon = 40.6, -111.5
    buffer = geometry.point_buffer(lat, lon, 30)

    ring = buffer["coordinates"][0]
    assert buffer["type"] == "Polygon" and ring[0] == ring[-1]
    for point_lon, point_lat in ring:
        _, _, distance_m = geometry._GEOD.inv(lon, lat, point_lon, point_lat)
        assert distance_m == pytest.approx(30, rel=0.01)


def test_bbox_with_padding_expands_bbox_by_meters():
    square = _square_feature(1, 0.0, 0.0, 0.01)["geometry"]

    left, right, bottom, top = geometry.bbox_with_padding(square, pad_m=100)

    # 100m padding is roughly 0.0009 degrees of latitude — bbox must be strictly
    # larger than the tight geometry bounds (-0.01..0.01) on every side.
    assert left < -0.01
    assert right > 0.01
    assert bottom < -0.01
    assert top > 0.01


def test_bbox_with_padding_zero_padding_matches_tight_bounds():
    square = _square_feature(1, 0.0, 0.0, 0.01)["geometry"]

    left, right, bottom, top = geometry.bbox_with_padding(square, pad_m=0)

    assert left == pytest.approx(-0.01)
    assert right == pytest.approx(0.01)
    assert bottom == pytest.approx(-0.01)
    assert top == pytest.approx(0.01)


def test_features_within_bbox_returns_intersecting_features(tmp_path):
    inside = _square_feature(1, 0.0, 0.0, 0.001)
    outside = _square_feature(2, 5.0, 5.0, 0.001)
    path = _write_geojson(tmp_path, [inside, outside])

    result = geometry.features_within_bbox(path, (-0.01, 0.01, -0.01, 0.01))

    assert [f["properties"]["OBJECTID"] for f in result] == [1]


def test_features_within_bbox_returns_empty_list_when_nothing_intersects(tmp_path):
    outside = _square_feature(1, 5.0, 5.0, 0.001)
    path = _write_geojson(tmp_path, [outside])

    result = geometry.features_within_bbox(path, (-0.01, 0.01, -0.01, 0.01))

    assert result == []


def test_features_within_bbox_includes_features_partially_overlapping_edge(tmp_path):
    straddling = _square_feature(1, 0.009, 0.0, 0.005)  # spans 0.004..0.014, crosses bbox edge at 0.01
    path = _write_geojson(tmp_path, [straddling])

    result = geometry.features_within_bbox(path, (-0.01, 0.01, -0.01, 0.01))

    assert [f["properties"]["OBJECTID"] for f in result] == [1]


def test_load_features_parses_each_file_once(tmp_path, monkeypatch):
    path = _write_geojson(tmp_path, [_square_feature(1, 0.0, 0.0, 0.01)])
    parses = []
    real_load = json.load
    monkeypatch.setattr(geometry.json, "load", lambda f: parses.append(f.name) or real_load(f))

    assert geometry.find_containing_feature(0.0, 0.0, path)["properties"]["OBJECTID"] == 1
    assert geometry.find_feature_by_property(path, "OBJECTID", 1) is not None
    assert parses == [path]


def test_load_features_rereads_a_changed_file(tmp_path):
    path = _write_geojson(tmp_path, [_square_feature(1, 0.0, 0.0, 0.01)])
    assert geometry.find_containing_feature(0.0, 0.0, path)["properties"]["OBJECTID"] == 1

    _write_geojson(tmp_path, [_square_feature(22, 0.0, 0.0, 0.01)])
    assert geometry.find_containing_feature(0.0, 0.0, path)["properties"]["OBJECTID"] == 22
