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
def test_fetch_static_map_image_returns_unannotated_png_on_success(mock_get):
    resp = MagicMock()
    resp.headers = {"Content-Type": "image/png"}
    resp.content = _fake_png_bytes()
    mock_get.return_value = resp
    parcel = _square_geometry(0.0, 0.0, 0.01)

    result = mapping.fetch_static_map_image(parcel, None, "test-key")

    # North arrow and scale bar are drawn by the report page, not burned in.
    assert result == resp.content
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


def test_meters_per_pixel_shrinks_at_higher_latitude():
    equator = mapping._meters_per_pixel(0.0, 18)
    park_city = mapping._meters_per_pixel(40.7, 18)

    assert park_city < equator


def test_scale_bar_spans_twice_a_round_length_as_percent_of_map_width():
    bar = mapping.scale_bar(40.7)

    width_ft = mapping.DEFAULT_SIZE * mapping._meters_per_pixel(40.7, mapping.DEFAULT_ZOOM) * mapping.METERS_TO_FEET
    assert bar["length_ft"] == 100
    assert bar["half_ft"] == 50
    assert bar["width_pct"] == pytest.approx(200 / width_ft * 100)
    assert 0 < bar["width_pct"] < 50


def test_scale_bar_grows_when_zoomed_out():
    assert mapping.scale_bar(40.7, zoom=16)["length_ft"] > mapping.scale_bar(40.7)["length_ft"]
