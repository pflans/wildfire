import io
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
from PIL import Image

import elevation


def _square_geometry(center_lon, center_lat, half_size):
    coords = [
        [center_lon - half_size, center_lat - half_size],
        [center_lon + half_size, center_lat - half_size],
        [center_lon + half_size, center_lat + half_size],
        [center_lon - half_size, center_lat + half_size],
        [center_lon - half_size, center_lat - half_size],
    ]
    return {"type": "Polygon", "coordinates": [coords]}


def _fake_tiff_bytes(array):
    buf = io.BytesIO()
    Image.fromarray(array.astype(np.float32), mode="F").save(buf, format="TIFF")
    return buf.getvalue()


def test_bbox_with_padding_expands_around_geometry():
    geom = _square_geometry(-111.6, 40.7, 0.001)

    left, right, bottom, top = elevation._bbox_with_padding(geom, pad_m=100)

    assert left < -111.601
    assert right > -111.599
    assert bottom < 40.699
    assert top > 40.701


def test_hillshade_returns_values_in_0_1_range():
    grid = np.tile(np.linspace(0, 10, 20), (20, 1))  # a simple ramp

    shaded = elevation.hillshade(grid, cellsize_m=1.0)

    assert shaded.shape == grid.shape
    assert np.nanmin(shaded) >= 0.0
    assert np.nanmax(shaded) <= 1.0


def test_hillshade_flat_surface_is_uniform():
    flat = np.full((10, 10), 100.0)

    shaded = elevation.hillshade(flat, cellsize_m=1.0)

    assert np.allclose(shaded, shaded[0, 0])


@patch("elevation.requests.get")
def test_fetch_elevation_raster_returns_array_on_success(mock_get):
    fake_array = np.full((4, 4), 2100.0)
    resp = MagicMock()
    resp.headers = {"Content-Type": "image/tiff; application=geotiff"}
    resp.content = _fake_tiff_bytes(fake_array)
    mock_get.return_value = resp

    result = elevation.fetch_elevation_raster((-111.61, -111.60, 40.74, 40.75), 1, "test-key")

    assert result.shape == (4, 4)
    assert result[0, 0] == pytest.approx(2100.0)
    _, kwargs = mock_get.call_args
    assert kwargs["headers"]["x-api-key"] == "test-key"


@patch("elevation.requests.get")
def test_fetch_elevation_raster_raises_on_non_image_response(mock_get):
    resp = MagicMock()
    resp.headers = {"Content-Type": "application/json"}
    resp.text = '{"status": "INVALID_REQUEST", "error": "API Key required"}'
    mock_get.return_value = resp

    with pytest.raises(RuntimeError, match="API Key required"):
        elevation.fetch_elevation_raster((-111.61, -111.60, 40.74, 40.75), 1, "bad-key")


@patch("elevation.fetch_elevation_raster")
def test_render_elevation_image_returns_png_bytes(mock_fetch):
    mock_fetch.return_value = np.tile(np.linspace(2090, 2120, 20), (20, 1))
    parcel = _square_geometry(-111.609, 40.744, 0.0003)
    building = _square_geometry(-111.609, 40.744, 0.0001)

    png_bytes = elevation.render_elevation_image(parcel, building, "test-key")

    assert png_bytes[:8] == b"\x89PNG\r\n\x1a\n"  # PNG file signature


@patch("elevation.fetch_elevation_raster")
def test_render_elevation_image_works_without_building(mock_fetch):
    mock_fetch.return_value = np.tile(np.linspace(2090, 2120, 20), (20, 1))
    parcel = _square_geometry(-111.609, 40.744, 0.0003)

    png_bytes = elevation.render_elevation_image(parcel, None, "test-key")

    assert png_bytes[:8] == b"\x89PNG\r\n\x1a\n"


@patch("elevation.fetch_elevation_raster")
def test_render_elevation_image_draws_roads_and_other_buildings(mock_fetch):
    mock_fetch.return_value = np.tile(np.linspace(2090, 2120, 20), (20, 1))
    parcel = _square_geometry(-111.609, 40.744, 0.0003)
    building = _square_geometry(-111.609, 40.744, 0.0001)
    road_features = [
        {"attributes": {"FULLNAME": "Main St"}, "geometry": {"paths": [
            [[-111.610, 40.743], [-111.608, 40.745]],
        ]}},
    ]
    other_building_geometries = [_square_geometry(-111.6095, 40.7445, 0.00005)]

    png_bytes = elevation.render_elevation_image(
        parcel, building, "test-key",
        road_features=road_features, other_building_geometries=other_building_geometries,
    )

    assert png_bytes[:8] == b"\x89PNG\r\n\x1a\n"


@patch("elevation.fetch_elevation_raster")
def test_render_elevation_image_ignores_road_features_without_paths(mock_fetch):
    mock_fetch.return_value = np.tile(np.linspace(2090, 2120, 20), (20, 1))
    parcel = _square_geometry(-111.609, 40.744, 0.0003)
    road_features = [{"attributes": {"FULLNAME": "No Geometry Rd"}, "geometry": None}]

    png_bytes = elevation.render_elevation_image(
        parcel, None, "test-key", road_features=road_features,
    )

    assert png_bytes[:8] == b"\x89PNG\r\n\x1a\n"


def test_bbox_centered_expands_symmetrically_around_center():
    left, right, bottom, top = elevation.bbox_centered(-111.6, 40.7, half_extent_m=100)

    center_lon = (left + right) / 2
    center_lat = (bottom + top) / 2
    assert center_lon == pytest.approx(-111.6)
    assert center_lat == pytest.approx(40.7)
    assert left < -111.6 < right
    assert bottom < 40.7 < top


@patch("elevation.fetch_elevation_raster")
def test_render_elevation_image_uses_explicit_center_and_extent_when_given(mock_fetch):
    mock_fetch.return_value = np.tile(np.linspace(2090, 2120, 20), (20, 1))
    parcel = _square_geometry(-111.609, 40.744, 0.0003)
    building = _square_geometry(-111.609, 40.744, 0.0001)

    elevation.render_elevation_image(
        parcel, building, "test-key", center=(-111.7, 40.8), half_extent_m=150,
    )

    bbox_arg = mock_fetch.call_args[0][0]
    left, right, bottom, top = bbox_arg
    center_lon = (left + right) / 2
    center_lat = (bottom + top) / 2
    assert center_lon == pytest.approx(-111.7, abs=1e-4)
    assert center_lat == pytest.approx(40.8, abs=1e-4)


@patch("elevation.fetch_elevation_raster")
def test_compute_site_slope_degrees_returns_correct_angle_for_uniform_slope(mock_fetch):
    # Elevation rises 1m per 1m column step everywhere -> a uniform 45 degree slope,
    # since resolution_m=1 makes the gradient (rise/run) exactly 1.0 at every cell,
    # including edges (np.gradient's one-sided edge differences are exact for a
    # perfectly linear ramp, so there's no edge-effect noise to tolerate).
    mock_fetch.return_value = np.tile(np.arange(20, dtype=float), (20, 1))
    parcel = _square_geometry(-111.609, 40.744, 0.0003)
    building = _square_geometry(-111.609, 40.744, 0.0001)

    building_slope, parcel_slope = elevation.compute_site_slope_degrees(
        parcel, building, "test-key", resolution_m=1, pad_m=15,
    )

    assert building_slope == pytest.approx(45.0, abs=0.01)
    assert parcel_slope == pytest.approx(45.0, abs=0.01)


@patch("elevation.fetch_elevation_raster")
def test_compute_site_slope_degrees_returns_none_building_slope_without_building(mock_fetch):
    mock_fetch.return_value = np.tile(np.arange(20, dtype=float), (20, 1))
    parcel = _square_geometry(-111.609, 40.744, 0.0003)

    building_slope, parcel_slope = elevation.compute_site_slope_degrees(
        parcel, None, "test-key", resolution_m=1, pad_m=15,
    )

    assert building_slope is None
    assert parcel_slope == pytest.approx(45.0, abs=0.01)


@patch("elevation.fetch_elevation_raster")
def test_compute_site_slope_degrees_returns_zero_for_flat_terrain(mock_fetch):
    mock_fetch.return_value = np.full((20, 20), 2100.0)
    parcel = _square_geometry(-111.609, 40.744, 0.0003)
    building = _square_geometry(-111.609, 40.744, 0.0001)

    building_slope, parcel_slope = elevation.compute_site_slope_degrees(
        parcel, building, "test-key", resolution_m=1, pad_m=15,
    )

    assert building_slope == pytest.approx(0.0, abs=0.01)
    assert parcel_slope == pytest.approx(0.0, abs=0.01)
