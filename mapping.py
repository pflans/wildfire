import math

import requests

BASE_URL = "https://atlas.microsoft.com/map/static"
API_VERSION = "2024-04-01"

PARCEL_STYLE = "lc0000FF|fc0000FF|fa0.15|lw3"
WHITE_BUILDING_STYLE = "lcFFFFFF|fcFFFFFF|fa0|lw3"

# Ordered outermost (100 ft) to innermost (5 ft) so smaller zones paint over larger ones.
ZONE_COLORS = ["2E7D32", "F2C200", "D32F2F"]  # green, yellow, red

DEFAULT_ZOOM = 18
DEFAULT_SIZE = 800
ZONES_ZOOM = 18


def _polygon_path_param(geometry_dict, style):
    ring = geometry_dict["coordinates"][0]
    points = "|".join(f"{lon} {lat}" for lon, lat in ring)
    return f"{style}||{points}"


def satellite_extent_m(center_lat):
    """Real-world width/height (meters) covered by the satellite/zones map image,
    given its fixed zoom and pixel size. Used to frame other generated images
    (e.g. the elevation hillshade) to match this image's scale.

    The constant below is calibrated against real Azure Maps static-image output
    (measured parcel pixel width vs. its known real-world size) rather than the
    textbook Web Mercator ground-resolution formula (156543.03392) — that formula's
    predicted extent was ~3.5x too large compared to what Azure actually renders."""
    meters_per_pixel = 45048.54 * math.cos(math.radians(center_lat)) / (2 ** DEFAULT_ZOOM)
    return meters_per_pixel * DEFAULT_SIZE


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


def fetch_static_map_image(parcel_geometry, building_geometry, api_key):
    url, params = build_static_map_params(parcel_geometry, building_geometry)
    response = requests.get(url, params=params, headers={"subscription-key": api_key})
    content_type = response.headers.get("Content-Type", "")
    if not content_type.startswith("image/"):
        raise RuntimeError(f"Failed to fetch static map: {response.text}")
    return response.content


def build_zones_map_params(parcel_geometry, building_geometry, zone_geometries):
    """zone_geometries: [100ft, 30ft, 5ft] buffered building polygons, largest first,
    so each smaller zone paints over the larger one beneath it."""
    geometries = [parcel_geometry, building_geometry] + zone_geometries
    center_lon, center_lat = _center(geometries)

    paths = [
        _polygon_path_param(zone_geometry, f"lc{color}|fc{color}|fa0.45|lw2")
        for zone_geometry, color in zip(zone_geometries, ZONE_COLORS)
    ]
    paths.append(_polygon_path_param(parcel_geometry, PARCEL_STYLE))
    paths.append(_polygon_path_param(building_geometry, WHITE_BUILDING_STYLE))

    params = {
        "api-version": API_VERSION,
        "center": f"{center_lon},{center_lat}",
        "zoom": ZONES_ZOOM,
        "width": DEFAULT_SIZE,
        "height": DEFAULT_SIZE,
        "path": paths,
        "tilesetId": "microsoft.imagery",
    }
    return BASE_URL, params


def fetch_zones_map_image(parcel_geometry, building_geometry, zone_geometries, api_key):
    url, params = build_zones_map_params(parcel_geometry, building_geometry, zone_geometries)
    response = requests.get(url, params=params, headers={"subscription-key": api_key})
    content_type = response.headers.get("Content-Type", "")
    if not content_type.startswith("image/"):
        raise RuntimeError(f"Failed to fetch zones map: {response.text}")
    return response.content
