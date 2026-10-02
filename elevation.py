import io

import numpy as np
import requests
from matplotlib.path import Path
from PIL import Image

RASTER_URL = "https://api.gpxz.io/v1/elevation/raster"
METERS_PER_DEGREE_LAT = 111_320


def _bbox_with_padding(geometry_dict, pad_m):
    """Return (left, right, bottom, top) in degrees: the geometry's bbox padded by pad_m meters."""
    ring = geometry_dict["coordinates"][0]
    lons = [pt[0] for pt in ring]
    lats = [pt[1] for pt in ring]
    center_lat = (min(lats) + max(lats)) / 2
    dlat = pad_m / METERS_PER_DEGREE_LAT
    dlon = pad_m / (METERS_PER_DEGREE_LAT * np.cos(np.radians(center_lat)))
    return (min(lons) - dlon, max(lons) + dlon, min(lats) - dlat, max(lats) + dlat)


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


def compute_site_slope_degrees(parcel_geometry, building_geometry, api_key, resolution_m=1, pad_m=15):
    """Fetch a small DEM raster around the parcel and return average ground slope
    (degrees from horizontal) at the building footprint and across the whole
    parcel: (building_slope_deg, parcel_slope_deg). Either is None if there's no
    building geometry, or no DEM cells fall inside that shape."""
    bbox = _bbox_with_padding(parcel_geometry, pad_m)
    elevation_m = fetch_elevation_raster(bbox, resolution_m, api_key)
    left, right, bottom, top = bbox
    rows, cols = elevation_m.shape

    lons = np.linspace(left, right, cols)
    lats = np.linspace(top, bottom, rows)  # origin="upper": row 0 = top = max latitude
    grid_lon, grid_lat = np.meshgrid(lons, lats)
    points = np.column_stack([grid_lon.ravel(), grid_lat.ravel()])

    dy, dx = np.gradient(elevation_m, resolution_m, resolution_m)
    slope_deg = np.degrees(np.arctan(np.sqrt(dx * dx + dy * dy)))

    parcel_mask = Path(parcel_geometry["coordinates"][0]).contains_points(points).reshape(rows, cols)
    parcel_slope = float(np.nanmean(slope_deg[parcel_mask])) if parcel_mask.any() else None

    building_slope = None
    if building_geometry is not None:
        building_mask = Path(building_geometry["coordinates"][0]).contains_points(points).reshape(rows, cols)
        if building_mask.any():
            building_slope = float(np.nanmean(slope_deg[building_mask]))

    return building_slope, parcel_slope
