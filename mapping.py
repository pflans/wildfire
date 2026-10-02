import math

import requests

import scalebar

BASE_URL = "https://atlas.microsoft.com/map/static"
API_VERSION = "2024-04-01"

PARCEL_STYLE = "lc0000FF|fc0000FF|fa0.15|lw3"
WHITE_BUILDING_STYLE = "lcFFFFFF|fcFFFFFF|fa0|lw3"

DEFAULT_ZOOM = 18
DEFAULT_SIZE = 800

METERS_TO_FEET = 3.28084


def _polygon_path_param(geometry_dict, style):
    ring = geometry_dict["coordinates"][0]
    points = "|".join(f"{lon} {lat}" for lon, lat in ring)
    return f"{style}||{points}"


def _center(geometries):
    lons = []
    lats = []
    for geometry_dict in geometries:
        for ring in geometry_dict["coordinates"]:
            for lon, lat in ring:
                lons.append(lon)
                lats.append(lat)
    return (min(lons) + max(lons)) / 2, (min(lats) + max(lats)) / 2


def build_static_map_params(parcel_geometry, building_geometry=None):
    geometries = [parcel_geometry] + ([building_geometry] if building_geometry else [])
    center_lon, center_lat = _center(geometries)

    paths = [_polygon_path_param(parcel_geometry, PARCEL_STYLE)]
    if building_geometry:
        paths.append(_polygon_path_param(building_geometry, WHITE_BUILDING_STYLE))

    params = {
        "api-version": API_VERSION,
        "center": f"{center_lon},{center_lat}",
        "zoom": DEFAULT_ZOOM,
        "width": DEFAULT_SIZE,
        "height": DEFAULT_SIZE,
        "path": paths,
        "tilesetId": "microsoft.imagery",
    }
    return BASE_URL, params


def _meters_per_pixel(center_lat, zoom):
    """Azure's static map API renders at 2x the resolution the standard Web Mercator
    per-zoom-level formula predicts (verified by calibration against real output)."""
    return (156543.03392 / 2) * math.cos(math.radians(center_lat)) / (2 ** zoom)


def scale_bar(center_lat, zoom=DEFAULT_ZOOM, size_px=DEFAULT_SIZE):
    """Scale bar for the report's reference map, drawn under the image in the
    original reports' style: L, L/2, 0, L labels across a bar spanning 2L.
    width_pct is the bar's width as a percentage of the map image's width."""
    width_ft = size_px * _meters_per_pixel(center_lat, zoom) * METERS_TO_FEET
    length_ft = scalebar.nice_length_ft(width_ft * 0.6)
    return {
        "length_ft": length_ft,
        "half_ft": length_ft / 2,
        "width_pct": 2 * length_ft / width_ft * 100,
    }


def fetch_static_map_image(parcel_geometry, building_geometry, api_key):
    url, params = build_static_map_params(parcel_geometry, building_geometry)
    response = requests.get(url, params=params, headers={"subscription-key": api_key})
    content_type = response.headers.get("Content-Type", "")
    if not content_type.startswith("image/"):
        raise RuntimeError(f"Failed to fetch static map: {response.text}")
    return response.content
