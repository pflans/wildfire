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

DEFAULT_ZOOM = 18
# Zoom levels a report may pick (#134). Azure serves microsoft.imagery up to 19; below 15 the
# property is too small to see.
MIN_ZOOM = 15
MAX_ZOOM = 19
DEFAULT_SIZE = 800

METERS_TO_FEET = 3.28084
_BOLD_FONT_PATH = font_manager.findfont(font_manager.FontProperties(weight="bold"))

# Reference map overlays, drawn locally on top of the Azure image. The legend in
# templates/index.html uses the same colors.
PARCEL_RGB = (0, 0, 255)
SURROUNDING_PARCEL_RGB = (230, 214, 172)
CONCERN_POLYGON_RGB = (229, 57, 53)
CONCERN_POLYGON_FILL_ALPHA = 120
MARKER_RADIUS_PX = 11

# Azure renders 512 px tiles, so the world is 512 * 2**zoom px wide (see _meters_per_pixel).
TILE_SIZE_PX = 512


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


def build_static_map_params(parcel_geometry, building_geometry=None, point=None,
                            show_parcels=True, show_footprints=True, zoom=DEFAULT_ZOOM):
    """Static map request centered on the parcel and building. With neither (a property
    with no parcel or footprint, #139) it centers on point=(lon, lat). show_parcels and
    show_footprints=False leave those outlines off the map without moving its center (#133)."""
    geometries = [g for g in (parcel_geometry, building_geometry) if g]
    center_lon, center_lat = _center(geometries) if geometries else point

    paths = []
    if parcel_geometry and show_parcels:
        paths.append(_polygon_path_param(parcel_geometry, PARCEL_STYLE))
    if building_geometry and show_footprints:
        paths.append(_polygon_path_param(building_geometry, WHITE_BUILDING_STYLE))

    params = {
        "api-version": API_VERSION,
        "center": f"{center_lon},{center_lat}",
        "zoom": zoom,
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


def static_map_bbox(parcel_geometry, building_geometry=None, point=None, zoom=DEFAULT_ZOOM):
    """(left, right, bottom, top) in degrees covered by the image fetch_static_map_image returns."""
    _, params = build_static_map_params(parcel_geometry, building_geometry, point, zoom=zoom)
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
    """Draw surrounding parcel outlines, the subject parcel outline (if any), and the numbered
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
    for ring in _polygon_rings(parcel_geometry) if parcel_geometry else []:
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


def fetch_static_map_image(
    parcel_geometry, building_geometry, api_key,
    surrounding_parcel_geometries=(), locations_of_concern=(), point=None,
    show_parcels=True, show_footprints=True, zoom=DEFAULT_ZOOM,
):
    """The reference map PNG at zoom. show_parcels=False leaves off the subject and surrounding
    parcel outlines, show_footprints=False the building footprint (#133)."""
    url, params = build_static_map_params(
        parcel_geometry, building_geometry, point, show_parcels, show_footprints, zoom)
    response = requests.get(url, params=params, headers={"subscription-key": api_key})
    content_type = response.headers.get("Content-Type", "")
    if not content_type.startswith("image/"):
        raise RuntimeError(f"Failed to fetch static map: {response.text}")
    center_lon, center_lat = (float(v) for v in params["center"].split(","))
    return draw_reference_overlays(
        response.content, center_lon, center_lat, params["zoom"],
        parcel_geometry if show_parcels else None,
        surrounding_parcel_geometries if show_parcels else (), locations_of_concern,
    )
