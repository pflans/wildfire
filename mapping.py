import io
import math

import requests
from matplotlib import font_manager
from PIL import Image, ImageDraw, ImageFont

import scalebar

BASE_URL = "https://atlas.microsoft.com/map/static"
API_VERSION = "2024-04-01"

PARCEL_STYLE = "lc0000FF|fc0000FF|fa0.15|lw3"
WHITE_BUILDING_STYLE = "lcFFFFFF|fcFFFFFF|fa0|lw3"

# Ordered outermost (100 ft) to innermost (5 ft) so smaller zones paint over larger ones.
ZONE_COLORS = ["2E7D32", "F2C200", "D32F2F"]  # green, yellow, red

DEFAULT_ZOOM = 18
DEFAULT_SIZE = 800
ZONES_ZOOM = 18

METERS_TO_FEET = 3.28084
_BOLD_FONT_PATH = font_manager.findfont(font_manager.FontProperties(weight="bold"))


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


def _halo_line(draw, p0, p1, width):
    draw.line([p0, p1], fill="white", width=width + 4)
    draw.line([p0, p1], fill="black", width=width)


def _halo_polygon(draw, points, scale=1.6):
    cx = sum(p[0] for p in points) / len(points)
    cy = sum(p[1] for p in points) / len(points)
    halo = [(cx + (x - cx) * scale, cy + (y - cy) * scale) for x, y in points]
    draw.polygon(halo, fill="white")
    draw.polygon(points, fill="black")


def annotate_with_arrow_and_scale(image_bytes, center_lat, zoom):
    """Draw a north arrow and a distance scale bar onto a satellite/zones map PNG.
    Kept within the middle ~40% vertical band of the square image, since the report
    page displays it cropped to a wide letterbox (object-fit: cover)."""
    image = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    width_px, height_px = image.size
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype(_BOLD_FONT_PATH, 20)
    small_font = ImageFont.truetype(_BOLD_FONT_PATH, 15)

    arrow_x = width_px * 0.90
    arrow_tail_y = height_px * 0.46
    arrow_head_y = height_px * 0.34
    _halo_line(draw, (arrow_x, arrow_tail_y), (arrow_x, arrow_head_y + 10), width=4)
    _halo_polygon(draw, [
        (arrow_x, arrow_head_y - 4),
        (arrow_x - 9, arrow_head_y + 12),
        (arrow_x + 9, arrow_head_y + 12),
    ])
    draw.text(
        (arrow_x, arrow_head_y - 10), "N", font=font, fill="black",
        stroke_width=3, stroke_fill="white", anchor="mb",
    )

    meters_per_pixel = _meters_per_pixel(center_lat, zoom)
    width_ft = width_px * meters_per_pixel * METERS_TO_FEET
    bar_length_ft = scalebar.nice_length_ft(width_ft)
    bar_px = (bar_length_ft / METERS_TO_FEET) / meters_per_pixel

    bar_x0 = width_px * 0.08
    bar_y = height_px * 0.34
    bar_x1 = bar_x0 + bar_px
    _halo_line(draw, (bar_x0, bar_y), (bar_x1, bar_y), width=4)
    tick_h = height_px * 0.012
    for x in (bar_x0, bar_x1):
        _halo_line(draw, (x, bar_y - tick_h), (x, bar_y + tick_h), width=4)
    label = f"{bar_length_ft:,.0f} ft" if bar_length_ft < 5280 else f"{bar_length_ft / 5280:g} mi"
    draw.text(
        ((bar_x0 + bar_x1) / 2, bar_y + 8), label, font=small_font, fill="black",
        stroke_width=3, stroke_fill="white", anchor="ma",
    )

    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


def fetch_static_map_image(parcel_geometry, building_geometry, api_key):
    url, params = build_static_map_params(parcel_geometry, building_geometry)
    response = requests.get(url, params=params, headers={"subscription-key": api_key})
    content_type = response.headers.get("Content-Type", "")
    if not content_type.startswith("image/"):
        raise RuntimeError(f"Failed to fetch static map: {response.text}")
    center_lat = float(params["center"].split(",")[1])
    return annotate_with_arrow_and_scale(response.content, center_lat, params["zoom"])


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
    center_lat = float(params["center"].split(",")[1])
    return annotate_with_arrow_and_scale(response.content, center_lat, params["zoom"])
