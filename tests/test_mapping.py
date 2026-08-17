from unittest.mock import MagicMock, patch

import pytest

import mapping


def _square_geometry(center_lon, center_lat, half_size):
    coords = [
        [center_lon - half_size, center_lat - half_size],
        [center_lon + half_size, center_lat - half_size],
        [center_lon + half_size, center_lat + half_size],
        [center_lon - half_size, center_lat + half_size],
        [center_lon - half_size, center_lat - half_size],
    ]
    return {"type": "Polygon", "coordinates": [coords]}


def test_build_static_map_params_includes_center_and_parcel_path():
    parcel = _square_geometry(0.0, 0.0, 0.01)

    url, params = mapping.build_static_map_params(parcel)

    assert url == mapping.BASE_URL
    center_lon, center_lat = (float(v) for v in params["center"].split(","))
    assert center_lon == pytest.approx(0.0)
    assert center_lat == pytest.approx(0.0)
    assert params["zoom"] == mapping.DEFAULT_ZOOM
    assert params["width"] == mapping.DEFAULT_SIZE
    assert params["height"] == mapping.DEFAULT_SIZE
    assert len(params["path"]) == 1
    assert params["path"][0].startswith("lc0000FF")
    assert "0.01 0.01" in params["path"][0]


def test_build_static_map_params_includes_building_path_when_provided():
    parcel = _square_geometry(0.0, 0.0, 0.01)
    building = _square_geometry(0.001, 0.001, 0.001)

    _, params = mapping.build_static_map_params(parcel, building)

    assert len(params["path"]) == 2
    assert params["path"][1].startswith("lcFFFFFF")


@patch("mapping.requests.get")
def test_fetch_static_map_image_returns_bytes_on_success(mock_get):
    resp = MagicMock()
    resp.headers = {"Content-Type": "image/png"}
    resp.content = b"fake-png-bytes"
    mock_get.return_value = resp
    parcel = _square_geometry(0.0, 0.0, 0.01)

    result = mapping.fetch_static_map_image(parcel, None, "test-key")

    assert result == b"fake-png-bytes"
    _, kwargs = mock_get.call_args
    assert kwargs["headers"]["subscription-key"] == "test-key"


@patch("mapping.requests.get")
def test_fetch_static_map_image_raises_on_non_image_response(mock_get):
    resp = MagicMock()
    resp.headers = {"Content-Type": "application/json"}
    resp.text = '{"error": "invalid subscription key"}'
    mock_get.return_value = resp
    parcel = _square_geometry(0.0, 0.0, 0.01)

    with pytest.raises(RuntimeError, match="invalid subscription key"):
        mapping.fetch_static_map_image(parcel, None, "bad-key")


def test_build_zones_map_params_orders_paths_largest_zone_first():
    parcel = _square_geometry(0.0, 0.0, 0.01)
    building = _square_geometry(0.0, 0.0, 0.001)
    zone_100, zone_30, zone_5 = (
        _square_geometry(0.0, 0.0, 0.003),
        _square_geometry(0.0, 0.0, 0.002),
        _square_geometry(0.0, 0.0, 0.0015),
    )

    _, params = mapping.build_zones_map_params(parcel, building, [zone_100, zone_30, zone_5])

    assert len(params["path"]) == 5
    assert params["path"][0].startswith(f"lc{mapping.ZONE_COLORS[0]}")
    assert params["path"][1].startswith(f"lc{mapping.ZONE_COLORS[1]}")
    assert params["path"][2].startswith(f"lc{mapping.ZONE_COLORS[2]}")
    assert params["path"][3].startswith("lc0000FF")
    assert params["path"][4].startswith("lcFFFFFF")


@patch("mapping.requests.get")
def test_fetch_zones_map_image_returns_bytes_on_success(mock_get):
    resp = MagicMock()
    resp.headers = {"Content-Type": "image/png"}
    resp.content = b"fake-zones-png-bytes"
    mock_get.return_value = resp
    parcel = _square_geometry(0.0, 0.0, 0.01)
    building = _square_geometry(0.0, 0.0, 0.001)
    zones = [_square_geometry(0.0, 0.0, s) for s in (0.003, 0.002, 0.0015)]

    result = mapping.fetch_zones_map_image(parcel, building, zones, "test-key")

    assert result == b"fake-zones-png-bytes"
    _, kwargs = mock_get.call_args
    assert kwargs["headers"]["subscription-key"] == "test-key"


@patch("mapping.requests.get")
def test_fetch_zones_map_image_raises_on_non_image_response(mock_get):
    resp = MagicMock()
    resp.headers = {"Content-Type": "application/json"}
    resp.text = '{"error": "invalid subscription key"}'
    mock_get.return_value = resp
    parcel = _square_geometry(0.0, 0.0, 0.01)
    building = _square_geometry(0.0, 0.0, 0.001)
    zones = [_square_geometry(0.0, 0.0, s) for s in (0.003, 0.002, 0.0015)]

    with pytest.raises(RuntimeError, match="invalid subscription key"):
        mapping.fetch_zones_map_image(parcel, building, zones, "bad-key")


def test_satellite_extent_m_matches_calibrated_constant_at_equator():
    # At the equator, cos(lat) == 1, so this is the simplest sanity check.
    # 45048.54 is calibrated against real Azure Maps output, not the textbook
    # Web Mercator ground-resolution constant (see satellite_extent_m docstring).
    extent = mapping.satellite_extent_m(0.0)

    meters_per_pixel = 45048.54 / (2 ** mapping.DEFAULT_ZOOM)
    expected = meters_per_pixel * mapping.DEFAULT_SIZE
    assert extent == pytest.approx(expected)


def test_satellite_extent_m_shrinks_at_higher_latitude():
    equator_extent = mapping.satellite_extent_m(0.0)
    park_city_extent = mapping.satellite_extent_m(40.7)

    assert park_city_extent < equator_extent
