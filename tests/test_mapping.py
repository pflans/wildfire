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


@pytest.mark.parametrize("show_parcels, show_footprints, styles", [
    (False, True, ["lcFFFFFF"]),
    (True, False, ["lc0000FF"]),
    (False, False, []),
])
def test_build_static_map_params_leaves_hidden_layers_off_but_keeps_the_center(
        show_parcels, show_footprints, styles):
    parcel = _square_geometry(0.0, 0.0, 0.01)
    building = _square_geometry(0.009, 0.009, 0.001)
    _, shown = mapping.build_static_map_params(parcel, building)

    _, params = mapping.build_static_map_params(
        parcel, building, show_parcels=show_parcels, show_footprints=show_footprints)

    assert [path[:8] for path in params["path"]] == styles
    assert params["center"] == shown["center"]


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


@pytest.mark.parametrize("zoom", [15, 16, 17, 18, 19])
def test_scale_bar_fits_the_map_at_every_allowed_zoom(zoom):
    bar = mapping.scale_bar(39.5, zoom)

    width_ft = mapping.DEFAULT_SIZE * mapping._meters_per_pixel(39.5, zoom) * mapping.METERS_TO_FEET
    assert bar["width_pct"] == pytest.approx(2 * bar["length_ft"] / width_ft * 100)
    assert 0 < bar["width_pct"] < 100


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


@pytest.mark.parametrize("zoom", [15, 19])
def test_static_map_params_and_bbox_follow_the_zoom(zoom):
    parcel = _square_geometry(-111.6, 40.74, 0.0005)

    _, params = mapping.build_static_map_params(parcel, zoom=zoom)
    left, right, bottom, top = mapping.static_map_bbox(parcel, zoom=zoom)

    assert params["zoom"] == zoom
    default_left, default_right, _, _ = mapping.static_map_bbox(parcel)
    # Each zoom level halves the width the map covers.
    assert (right - left) == pytest.approx((default_right - default_left) * 2 ** (18 - zoom))
    assert (left + right) / 2 == pytest.approx(-111.6)
    assert (bottom + top) / 2 == pytest.approx(40.74, abs=1e-6)


def test_build_static_map_params_without_parcel_centers_on_building_with_no_parcel_path():
    building = _square_geometry(-111.6, 40.74, 0.0001)

    _, params = mapping.build_static_map_params(None, building, point=(-111.7, 40.8))

    assert params["center"] == f"{-111.6},{40.74}"
    assert params["path"] == [mapping._polygon_path_param(building, mapping.WHITE_BUILDING_STYLE)]


def test_static_map_bbox_without_parcel_or_building_centers_on_point():
    left, right, bottom, top = mapping.static_map_bbox(None, None, point=(-111.6, 40.74))

    assert (left + right) / 2 == pytest.approx(-111.6)
    assert (bottom + top) / 2 == pytest.approx(40.74, abs=1e-6)


def test_draw_reference_overlays_without_parcel_draws_no_parcel_outline():
    result = mapping.draw_reference_overlays(_fake_png_bytes(), 0.0, 0.0, 18, None)

    image = Image.open(io.BytesIO(result)).convert("RGB")
    assert image.getcolors() == [(800 * 800, (100, 120, 100))]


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


@patch("mapping.requests.get")
def test_fetch_static_map_image_with_parcels_hidden_draws_no_parcel_outlines(mock_get):
    resp = MagicMock()
    resp.headers = {"Content-Type": "image/png"}
    resp.content = _fake_png_bytes()
    mock_get.return_value = resp
    parcel = _square_geometry(0.0, 0.0, 0.0005)
    neighbor = _square_geometry(0.0, 0.00075, 0.00025)

    result = mapping.fetch_static_map_image(
        parcel, None, "test-key", surrounding_parcel_geometries=[neighbor], show_parcels=False)

    assert Image.open(io.BytesIO(result)).convert("RGB").getcolors() == [(800 * 800, (100, 120, 100))]
    assert mock_get.call_args.kwargs["params"]["path"] == []


@patch("mapping.requests.get")
def test_fetch_static_map_image_draws_the_overlays_at_the_zoom(mock_get):
    resp = MagicMock()
    resp.headers = {"Content-Type": "image/png"}
    resp.content = _fake_png_bytes()
    mock_get.return_value = resp
    parcel = _square_geometry(0.0, 0.0, 0.0005)

    with patch("mapping.draw_reference_overlays", return_value=b"png") as draw:
        mapping.fetch_static_map_image(parcel, None, "test-key", zoom=16)

    assert mock_get.call_args.kwargs["params"]["zoom"] == 16
    assert draw.call_args.args[3] == 16
