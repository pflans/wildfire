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


def test_lonlat_to_pixel_puts_center_in_middle_of_image():
    x, y = mapping.lonlat_to_pixel(-111.6, 40.74, -111.6, 40.74, 18)
    assert (x, y) == pytest.approx((400, 400))


def test_lonlat_to_pixel_matches_meters_per_pixel_scale():
    # 100 m east of center should land 100 / meters_per_pixel px right of center.
    center_lat = 40.74
    meters_per_degree_lon = 111_320 * __import__("math").cos(__import__("math").radians(center_lat))
    x, y = mapping.lonlat_to_pixel(-111.6 + 100 / meters_per_degree_lon, center_lat, -111.6, center_lat, 18)
    assert x - 400 == pytest.approx(100 / mapping._meters_per_pixel(center_lat, 18), rel=0.01)
    assert y == pytest.approx(400)


def test_lonlat_to_pixel_north_is_up():
    _, y = mapping.lonlat_to_pixel(-111.6, 40.7401, -111.6, 40.74, 18)
    assert y < 400


def test_static_map_bbox_is_centered_on_the_map_center():
    parcel = _square_geometry(-111.6, 40.74, 0.0005)

    left, right, bottom, top = mapping.static_map_bbox(parcel)

    assert (left + right) / 2 == pytest.approx(-111.6)
    assert (bottom + top) / 2 == pytest.approx(40.74, abs=1e-6)
    assert left < -111.6005 and right > -111.5995


def _overlay_test_image(**kwargs):
    parcel = _square_geometry(0.0, 0.0, 0.0005)
    result = mapping.draw_reference_overlays(_fake_png_bytes(), 0.0, 0.0, 18, parcel, **kwargs)
    return Image.open(io.BytesIO(result)).convert("RGB")


def test_draw_reference_overlays_fills_concern_polygons_red():
    polygon = {"kind": "polygon", "number": 1, "geometry": _square_geometry(0.0003, 0.0003, 0.0001)}

    image = _overlay_test_image(locations_of_concern=[polygon])

    x, y = mapping.lonlat_to_pixel(0.00035, 0.00035, 0.0, 0.0, 18)
    r, g, b = image.getpixel((int(x), int(y)))
    assert r > g and r > b


def test_draw_reference_overlays_draws_marker_at_its_location():
    marker = {"kind": "marker", "number": 2, "geometry": {"type": "Point", "coordinates": [0.0002, -0.0002]}}

    image = _overlay_test_image(locations_of_concern=[marker])

    x, y = mapping.lonlat_to_pixel(0.0002, -0.0002, 0.0, 0.0, 18)
    # Left edge of the white marker disc (the flag sits right of center).
    assert image.getpixel((int(x) - mapping.MARKER_RADIUS_PX + 3, int(y))) == (255, 255, 255)


def test_draw_reference_overlays_skips_markers_outside_the_frame():
    marker = {"kind": "marker", "number": 1, "geometry": {"type": "Point", "coordinates": [1.0, 1.0]}}

    image = _overlay_test_image(locations_of_concern=[marker])

    assert image.size == (800, 800)


def test_draw_reference_overlays_outlines_surrounding_parcels():
    neighbor = _square_geometry(0.0, 0.00075, 0.00025)

    image = _overlay_test_image(surrounding_parcel_geometries=[neighbor])

    x, y = mapping.lonlat_to_pixel(-0.00025, 0.00075, 0.0, 0.0, 18)  # middle of its left edge
    nearby = {image.getpixel((int(x) + dx, int(y))) for dx in (-1, 0, 1)}
    assert mapping.SURROUNDING_PARCEL_RGB in nearby


@patch("mapping.requests.get")
def test_fetch_static_map_image_draws_locations_of_concern(mock_get):
    resp = MagicMock()
    resp.headers = {"Content-Type": "image/png"}
    resp.content = _fake_png_bytes()
    mock_get.return_value = resp
    parcel = _square_geometry(0.0, 0.0, 0.0005)
    polygon = {"kind": "polygon", "number": 1, "geometry": _square_geometry(0.0, -0.0002, 0.0001)}

    result = mapping.fetch_static_map_image(parcel, None, "test-key", locations_of_concern=[polygon])

    image = Image.open(io.BytesIO(result)).convert("RGB")
    x, y = mapping.lonlat_to_pixel(0.00005, -0.00025, 0.0, 0.0, 18)
    r, g, b = image.getpixel((int(x), int(y)))
    assert r > g and r > b
