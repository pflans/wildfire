import io

import matplotlib
matplotlib.use("Agg")
import matplotlib.patheffects as path_effects
import matplotlib.pyplot as plt
import numpy as np
import requests
from matplotlib.patches import Polygon as MplPolygon
from PIL import Image

RASTER_URL = "https://api.gpxz.io/v1/elevation/raster"
METERS_PER_DEGREE_LAT = 111_320
METERS_TO_FEET = 3.28084


def _bbox_with_padding(geometry_dict, pad_m):
    """Return (left, right, bottom, top) in degrees: the geometry's bbox padded by pad_m meters."""
    ring = geometry_dict["coordinates"][0]
    lons = [pt[0] for pt in ring]
    lats = [pt[1] for pt in ring]
    center_lat = (min(lats) + max(lats)) / 2
    dlat = pad_m / METERS_PER_DEGREE_LAT
    dlon = pad_m / (METERS_PER_DEGREE_LAT * np.cos(np.radians(center_lat)))
    return (min(lons) - dlon, max(lons) + dlon, min(lats) - dlat, max(lats) + dlat)


def _bbox_centered(center_lon, center_lat, half_extent_m):
    """Return (left, right, bottom, top) in degrees: a square bbox of the given
    half-extent (meters) centered on (center_lon, center_lat)."""
    dlat = half_extent_m / METERS_PER_DEGREE_LAT
    dlon = half_extent_m / (METERS_PER_DEGREE_LAT * np.cos(np.radians(center_lat)))
    return (center_lon - dlon, center_lon + dlon, center_lat - dlat, center_lat + dlat)


def fetch_elevation_raster(bbox, resolution_m, api_key):
    """Fetch a GPXZ elevation raster for bbox=(left, right, bottom, top) in degrees.
    Returns a 2D numpy array of elevation values in meters."""
    left, right, bottom, top = bbox
    params = {
        "bbox_left": left,
        "bbox_right": right,
        "bbox_bottom": bottom,
        "bbox_top": top,
        "resolution_m": resolution_m,
    }
    response = requests.get(
        RASTER_URL, params=params, headers={"x-api-key": api_key}, timeout=60
    )
    content_type = response.headers.get("Content-Type", "")
    if not content_type.startswith("image/"):
        raise RuntimeError(f"Failed to fetch elevation raster: {response.text}")
    return np.array(Image.open(io.BytesIO(response.content)))


def hillshade(elevation_m, cellsize_m, azimuth=315, altitude=45):
    """Standard hillshade: gradient-based slope/aspect shaded by a virtual light source.
    elevation_m and cellsize_m must both be in meters or the slope math is wrong."""
    dy, dx = np.gradient(elevation_m, cellsize_m, cellsize_m)
    slope = np.pi / 2.0 - np.arctan(np.sqrt(dx * dx + dy * dy))
    aspect = np.arctan2(-dx, dy)
    az_rad = np.radians(360.0 - azimuth)
    alt_rad = np.radians(altitude)
    shaded = np.sin(alt_rad) * np.sin(slope) + np.cos(alt_rad) * np.cos(slope) * np.cos(
        (az_rad - np.pi / 2.0) - aspect
    )
    return np.clip((shaded + 1) / 2, 0, 1)


def render_elevation_image(
    parcel_geometry,
    building_geometry,
    api_key,
    resolution_m=1,
    pad_m=15,
    contour_interval_ft=5,
    center=None,
    half_extent_m=None,
):
    """Fetch elevation and render a hillshade + contours PNG, with the parcel boundary
    (blue) and building footprint (white, if given) overlaid. Returns PNG bytes.

    By default frames the parcel's own bbox padded by pad_m meters. Pass center=(lon, lat)
    and half_extent_m to instead frame an explicit square area (e.g. to match another
    generated image's scale/position)."""
    if center is not None and half_extent_m is not None:
        bbox = _bbox_centered(center[0], center[1], half_extent_m)
    else:
        bbox = _bbox_with_padding(parcel_geometry, pad_m)
    elevation_m = fetch_elevation_raster(bbox, resolution_m, api_key)
    shaded = hillshade(elevation_m, resolution_m)

    left, right, bottom, top = bbox
    fig, ax = plt.subplots(figsize=(8, 8))
    ax.imshow(
        shaded, cmap="gray", extent=(left, right, bottom, top),
        origin="upper", interpolation="bilinear",
    )

    if contour_interval_ft > 0:
        elevation_ft = elevation_m * METERS_TO_FEET
        elev_min, elev_max = np.nanmin(elevation_ft), np.nanmax(elevation_ft)
        levels = np.arange(
            np.floor(elev_min), np.ceil(elev_max) + contour_interval_ft, contour_interval_ft
        )
        contours = ax.contour(
            elevation_ft, levels=levels, extent=(left, right, bottom, top),
            origin="upper", colors="darkorange", linewidths=1.4,
        )
        contours.set_path_effects([path_effects.withStroke(linewidth=3, foreground="white")])
        labels = ax.clabel(contours, inline=True, fontsize=9, fmt="%.0fft")
        for label in labels:
            label.set_fontweight("bold")
            label.set_path_effects([path_effects.withStroke(linewidth=2.5, foreground="white")])

    ax.add_patch(MplPolygon(
        parcel_geometry["coordinates"][0], closed=True, fill=False,
        edgecolor="blue", linewidth=2,
    ))
    if building_geometry:
        ax.add_patch(MplPolygon(
            building_geometry["coordinates"][0], closed=True, fill=False,
            edgecolor="white", linewidth=2,
            path_effects=[path_effects.withStroke(linewidth=3.5, foreground="black")],
        ))

    ax.set_xticks([])
    ax.set_yticks([])
    fig.tight_layout()

    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150)
    plt.close(fig)
    return buf.getvalue()
