import io
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

import mapping


def _fake_png_bytes(size=(800, 800)):
    buf = io.BytesIO()
    Image.new("RGB", size, color=(100, 120, 100)).save(buf, format="PNG")
    return buf.getvalue()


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
def test_fetch_static_map_image_returns_annotated_png_on_success(mock_get):
    resp = MagicMock()
    resp.headers = {"Content-Type": "image/png"}
    resp.content = _fake_png_bytes()
    mock_get.return_value = resp
    parcel = _square_geometry(0.0, 0.0, 0.01)

    result = mapping.fetch_static_map_image(parcel, None, "test-key")

    assert result[:8] == b"\x89PNG\r\n\x1a\n"
    assert Image.open(io.BytesIO(result)).size == (800, 800)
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
def test_fetch_zones_map_image_returns_annotated_png_on_success(mock_get):
    resp = MagicMock()
    resp.headers = {"Content-Type": "image/png"}
    resp.content = _fake_png_bytes()
    mock_get.return_value = resp
    parcel = _square_geometry(0.0, 0.0, 0.01)
    building = _square_geometry(0.0, 0.0, 0.001)
    zones = [_square_geometry(0.0, 0.0, s) for s in (0.003, 0.002, 0.0015)]

    result = mapping.fetch_zones_map_image(parcel, building, zones, "test-key")

    assert result[:8] == b"\x89PNG\r\n\x1a\n"
    assert Image.open(io.BytesIO(result)).size == (800, 800)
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


def test_annotate_with_arrow_and_scale_returns_same_size_valid_png():
    png_bytes = _fake_png_bytes((800, 800))

    result = mapping.annotate_with_arrow_and_scale(png_bytes, center_lat=40.7, zoom=18)

    assert result[:8] == b"\x89PNG\r\n\x1a\n"
    assert Image.open(io.BytesIO(result)).size == (800, 800)


def test_annotate_with_arrow_and_scale_draws_dark_pixels_onto_blank_image():
    png_bytes = _fake_png_bytes((800, 800))

    result = mapping.annotate_with_arrow_and_scale(png_bytes, center_lat=40.7, zoom=18)

    arr = Image.open(io.BytesIO(result)).convert("RGB")
    pixels = arr.load()
    has_dark_pixel = any(
        sum(pixels[x, y]) < 150
        for x in range(0, 800, 4)
        for y in range(0, 800, 4)
    )
    assert has_dark_pixel


def test_meters_per_pixel_shrinks_at_higher_latitude():
    equator = mapping._meters_per_pixel(0.0, 18)
    park_city = mapping._meters_per_pixel(40.7, 18)

    assert park_city < equator
