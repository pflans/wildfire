import io
import math

import requests
from matplotlib import font_manager
from PIL import Image, ImageDraw, ImageFont
from shapely.geometry import box, shape

import scalebar

BASE_URL = "https://atlas.microsoft.com/map/static"
API_VERSION = "2024-04-01"

PARCEL_STYLE = "lc0000FF|fc0000FF|fa0.15|lw3"
WHITE_BUILDING_STYLE = "lcFFFFFF|fcFFFFFF|fa0|lw3"

# Ordered outermost (100 ft) to innermost (5 ft) so smaller zones paint over larger ones.
ZONE_COLORS = ["2E7D32", "F2C200", "D32F2F"]  # green, yellow, red

# Reference map overlays, drawn locally on top of the Azure image. The legend in
# templates/index.html uses the same colors.
PARCEL_RGB = (0, 0, 255)
SURROUNDING_PARCEL_RGB = (230, 214, 172)
CONCERN_POLYGON_RGB = (229, 57, 53)
CONCERN_POLYGON_FILL_ALPHA = 120
MARKER_RADIUS_PX = 11

# Azure renders 512 px tiles, so the world is 512 * 2**zoom px wide (see _meters_per_pixel).
TILE_SIZE_PX = 512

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


def _world_px(lon, lat, zoom):
    world = TILE_SIZE_PX * 2 ** zoom
    sin_lat = math.sin(math.radians(lat))
    x = (lon + 180) / 360 * world
    y = (0.5 - math.log((1 + sin_lat) / (1 - sin_lat)) / (4 * math.pi)) * world
    return x, y


def lonlat_to_pixel(lon, lat, center_lon, center_lat, zoom, size=DEFAULT_SIZE):
    """Web Mercator (lon, lat) -> (x, y) pixel position on a size x size static map
    centered on (center_lon, center_lat) at zoom."""
    x, y = _world_px(lon, lat, zoom)
    center_x, center_y = _world_px(center_lon, center_lat, zoom)
    return x - center_x + size / 2, y - center_y + size / 2


def _pixel_to_lonlat(x, y, center_lon, center_lat, zoom, size=DEFAULT_SIZE):
    world = TILE_SIZE_PX * 2 ** zoom
    center_x, center_y = _world_px(center_lon, center_lat, zoom)
    world_x = center_x + x - size / 2
    world_y = center_y + y - size / 2
    lon = world_x / world * 360 - 180
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * world_y / world))))
    return lon, lat


def _frame_bounds(center_lon, center_lat, zoom, size=DEFAULT_SIZE):
    """(min_lon, min_lat, max_lon, max_lat) covered by a size x size static map."""
    left, top = _pixel_to_lonlat(0, 0, center_lon, center_lat, zoom, size)
    right, bottom = _pixel_to_lonlat(size, size, center_lon, center_lat, zoom, size)
    return left, bottom, right, top


def static_map_bbox(parcel_geometry, building_geometry=None):
    """(left, right, bottom, top) in degrees covered by the image fetch_static_map_image returns."""
    _, params = build_static_map_params(parcel_geometry, building_geometry)
    center_lon, center_lat = (float(v) for v in params["center"].split(","))
    left, bottom, right, top = _frame_bounds(center_lon, center_lat, params["zoom"])
    return left, right, bottom, top


def _polygon_rings(geometry_dict):
    if geometry_dict["type"] == "MultiPolygon":
        return [polygon[0] for polygon in geometry_dict["coordinates"]]
    return [geometry_dict["coordinates"][0]]


def _label_text(draw, xy, text, font):
    draw.text(xy, text, font=font, fill="white", stroke_width=3, stroke_fill="black", anchor="mm")


def _draw_marker(draw, x, y):
    """White disc with a red flag, matching the marker symbol in the example reports."""
    r = MARKER_RADIUS_PX
    draw.ellipse([x - r, y - r, x + r, y + r], fill="white", outline=(90, 90, 90), width=1)
    draw.line([(x - 3, y - 6), (x - 3, y + 6)], fill=(60, 60, 60), width=2)
    draw.polygon([(x - 2, y - 6), (x + 6, y - 3), (x - 2, y)], fill=CONCERN_POLYGON_RGB)


def draw_reference_overlays(
    image_bytes, center_lon, center_lat, zoom, parcel_geometry,
    surrounding_parcel_geometries=(), locations_of_concern=(),
):
    """Draw surrounding parcel outlines, the subject parcel outline, and the numbered
    concern polygons and markers onto a static map PNG."""
    image = Image.open(io.BytesIO(image_bytes)).convert("RGBA")
    size = image.size[0]
    to_px = lambda lon, lat: lonlat_to_pixel(lon, lat, center_lon, center_lat, zoom, size)

    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    for geometry_dict in surrounding_parcel_geometries:
        for ring in _polygon_rings(geometry_dict):
            draw.line([to_px(lon, lat) for lon, lat in ring], fill=SURROUNDING_PARCEL_RGB + (255,), width=2)
    # Redrawn over the surrounding parcels so shared edges stay parcel-blue.
    for ring in _polygon_rings(parcel_geometry):
        draw.line([to_px(lon, lat) for lon, lat in ring], fill=PARCEL_RGB + (255,), width=3)
    polygons = [loc for loc in locations_of_concern if loc["kind"] == "polygon"]
    for location in polygons:
        for ring in _polygon_rings(location["geometry"]):
            points = [to_px(lon, lat) for lon, lat in ring]
            draw.polygon(points, fill=CONCERN_POLYGON_RGB + (CONCERN_POLYGON_FILL_ALPHA,))
            draw.line(points, fill=CONCERN_POLYGON_RGB + (255,), width=2)
    image = Image.alpha_composite(image, overlay)

    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype(_BOLD_FONT_PATH, 18)
    frame = box(*_frame_bounds(center_lon, center_lat, zoom, size))
    for location in polygons:
        visible = shape(location["geometry"]).intersection(frame)
        if visible.is_empty:
            continue
        point = visible.representative_point()
        _label_text(draw, to_px(point.x, point.y), str(location["number"]), font)
    for location in locations_of_concern:
        if location["kind"] != "marker":
            continue
        lon, lat = location["geometry"]["coordinates"][:2]
        x, y = to_px(lon, lat)
        if not (0 <= x <= size and 0 <= y <= size):
            continue
        _draw_marker(draw, x, y)
        _label_text(draw, (x + MARKER_RADIUS_PX + 4, y + MARKER_RADIUS_PX + 4), str(location["number"]), font)

    buf = io.BytesIO()
    image.convert("RGB").save(buf, format="PNG")
    return buf.getvalue()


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


def fetch_static_map_image(
    parcel_geometry, building_geometry, api_key,
    surrounding_parcel_geometries=(), locations_of_concern=(),
):
    url, params = build_static_map_params(parcel_geometry, building_geometry)
    response = requests.get(url, params=params, headers={"subscription-key": api_key})
    content_type = response.headers.get("Content-Type", "")
    if not content_type.startswith("image/"):
        raise RuntimeError(f"Failed to fetch static map: {response.text}")
    center_lon, center_lat = (float(v) for v in params["center"].split(","))
    image_bytes = draw_reference_overlays(
        response.content, center_lon, center_lat, params["zoom"], parcel_geometry,
        surrounding_parcel_geometries, locations_of_concern,
    )
    return annotate_with_arrow_and_scale(image_bytes, center_lat, params["zoom"])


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
