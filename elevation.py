import io

import matplotlib
matplotlib.use("Agg")
import matplotlib.patheffects as path_effects
import matplotlib.pyplot as plt
import numpy as np
import requests
from matplotlib.patches import Polygon as MplPolygon
from matplotlib.path import Path
from PIL import Image

import scalebar

RASTER_URL = "https://api.gpxz.io/v1/elevation/raster"
METERS_PER_DEGREE_LAT = 111_320
METERS_TO_FEET = 3.28084
INDEX_CONTOUR_EVERY = 5  # every 5th contour line is drawn heavier and labeled
LABEL_RADIUS_M = 175  # only place contour labels within this distance of the parcel


def _bbox_with_padding(geometry_dict, pad_m):
    """Return (left, right, bottom, top) in degrees: the geometry's bbox padded by pad_m meters."""
    ring = geometry_dict["coordinates"][0]
    lons = [pt[0] for pt in ring]
    lats = [pt[1] for pt in ring]
    center_lat = (min(lats) + max(lats)) / 2
    dlat = pad_m / METERS_PER_DEGREE_LAT
    dlon = pad_m / (METERS_PER_DEGREE_LAT * np.cos(np.radians(center_lat)))
    return (min(lons) - dlon, max(lons) + dlon, min(lats) - dlat, max(lats) + dlat)


def bbox_centered(center_lon, center_lat, half_extent_m):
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


def compute_site_slope_degrees(parcel_geometry, building_geometry, api_key, resolution_m=1, pad_m=15):
    """Fetch a small DEM raster around the parcel and return average ground slope
    (degrees from horizontal) at the building footprint and across the whole
    parcel: (building_slope_deg, parcel_slope_deg). Either is None if there's no
    building geometry, or no DEM cells fall inside that shape.

    This is a fresh gradient-based calculation, not a reuse of hillshade()'s
    internal `slope` variable — that one is pi/2 minus this angle (the tilt from
    vertical, used for its Lambertian shading formula), not slope-from-horizontal."""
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
    normalized = (shaded + 1) / 2
    # Clamp (not stretch) the extreme 5% tails so a few deep-shadow/bright-glare
    # pixels don't render as literal pure black/white; midtones are left alone.
    # render_elevation_image passes fixed vmin=0/vmax=1 to imshow so this clamp
    # isn't undone by per-image autoscaling.
    low, high = np.nanpercentile(normalized, [5, 95])
    return np.clip(normalized, low, high)


def render_elevation_image(
    parcel_geometry,
    building_geometry,
    api_key,
    resolution_m=1,
    pad_m=15,
    contour_interval_ft=5,
    center=None,
    half_extent_m=None,
    road_features=None,
    other_building_geometries=None,
):
    """Fetch elevation and render a hillshade + contours PNG, with the parcel boundary
    (blue) and building footprint (red, if given) overlaid. Returns PNG bytes.

    By default frames the parcel's own bbox padded by pad_m meters. Pass center=(lon, lat)
    and half_extent_m to instead frame an explicit square area (e.g. to match another
    generated image's scale/position).

    road_features: Esri JSON features with geometry {"paths": [...]} (as returned by
    arcgis_public.fetch_line_features_in_bbox), drawn as context lines.
    other_building_geometries: GeoJSON Polygon geometry dicts for nearby (non-subject)
    buildings, drawn as light context outlines distinct from the subject building."""
    if center is not None and half_extent_m is not None:
        bbox = bbox_centered(center[0], center[1], half_extent_m)
    else:
        bbox = _bbox_with_padding(parcel_geometry, pad_m)
    elevation_m = fetch_elevation_raster(bbox, resolution_m, api_key)
    shaded = hillshade(elevation_m, resolution_m)

    left, right, bottom, top = bbox
    center_lat = (bottom + top) / 2
    fig, ax = plt.subplots(figsize=(8, 8))
    ax.imshow(
        shaded, cmap="Greens_r", extent=(left, right, bottom, top),
        origin="upper", interpolation="bilinear", vmin=0, vmax=1,
    )
    # A degree of longitude covers less real-world distance than a degree of latitude
    # (by cos(lat)); without this, imshow treats them as equal units and the image
    # comes out squished vertically relative to the true ground shape.
    ax.set_aspect(1 / np.cos(np.radians(center_lat)))
    # Roads/other buildings can extend well beyond this bbox (a spatial-intersect
    # query returns the whole feature, not just the part inside it); without
    # locking the view here, matplotlib's autoscale would expand to fit them and
    # shrink the actual map into a corner of the figure.
    ax.set_xlim(left, right)
    ax.set_ylim(bottom, top)

    if contour_interval_ft > 0:
        elevation_ft = elevation_m * METERS_TO_FEET
        elev_min, elev_max = np.nanmin(elevation_ft), np.nanmax(elevation_ft)
        levels = np.arange(
            np.floor(elev_min), np.ceil(elev_max) + contour_interval_ft, contour_interval_ft
        )
        ax.contour(
            elevation_ft, levels=levels, extent=(left, right, bottom, top),
            origin="upper", colors="black", linewidths=1.1, alpha=0.8,
        )

        index_levels = levels[::INDEX_CONTOUR_EVERY]
        if len(index_levels) > 0:
            index_contours = ax.contour(
                elevation_ft, levels=index_levels, extent=(left, right, bottom, top),
                origin="upper", colors="black", linewidths=2.2, alpha=0.85,
            )
            index_contours.set_path_effects(
                [path_effects.withStroke(linewidth=3.5, foreground="white")]
            )
            # Only label near the parcel: place a ring of anchor points around it and
            # let clabel find the nearest index contour to each, instead of labeling
            # every occurrence of a level across the whole (much larger) frame.
            ring = parcel_geometry["coordinates"][0]
            centroid_lon = sum(p[0] for p in ring) / len(ring)
            centroid_lat = sum(p[1] for p in ring) / len(ring)
            label_dlat = LABEL_RADIUS_M / METERS_PER_DEGREE_LAT
            label_dlon = LABEL_RADIUS_M / (METERS_PER_DEGREE_LAT * np.cos(np.radians(centroid_lat)))
            anchors = [
                (centroid_lon + label_dlon * np.cos(a), centroid_lat + label_dlat * np.sin(a))
                for a in np.linspace(0, 2 * np.pi, 8, endpoint=False)
            ]
            labels = ax.clabel(
                index_contours, manual=anchors, inline=True, fontsize=9, fmt="%.0fft",
            )
            # Multiple anchors can land on the same line when only one index contour
            # passes near the parcel; keep just the first label per elevation value.
            seen_values = set()
            for label in labels:
                if label.get_text() in seen_values:
                    label.remove()
                    continue
                seen_values.add(label.get_text())
                label.set_rotation(0)
                label.set_fontweight("bold")
                label.set_path_effects(
                    [path_effects.withStroke(linewidth=2.5, foreground="white")]
                )

    for feature in road_features or []:
        for path in (feature.get("geometry") or {}).get("paths") or []:
            xs = [pt[0] for pt in path]
            ys = [pt[1] for pt in path]
            road_line = ax.plot(
                xs, ys, color="#6B4F3A", linewidth=1.3, solid_capstyle="round",
            )[0]
            road_line.set_path_effects([path_effects.withStroke(linewidth=2.6, foreground="white")])

    for other_geometry in other_building_geometries or []:
        ax.add_patch(MplPolygon(
            other_geometry["coordinates"][0], closed=True, fill=False,
            edgecolor="#555555", linewidth=1.2,
        ))

    ax.add_patch(MplPolygon(
        parcel_geometry["coordinates"][0], closed=True, fill=False,
        edgecolor="blue", linewidth=2,
    ))
    if building_geometry:
        ax.add_patch(MplPolygon(
            building_geometry["coordinates"][0], closed=True, fill=True,
            facecolor=(1, 1, 1, 0.25), edgecolor="red", linewidth=3.2,
            path_effects=[path_effects.withStroke(linewidth=4.5, foreground="white")],
        ))

    # The report page crops this square image down to a wide letterbox (object-fit:
    # cover on a ~2.5:1 container), which shows only the middle ~40% vertical band
    # (axes-fraction y roughly 0.3-0.7). Keep on-image annotations inside that band
    # or they end up cropped out of the displayed report.
    north_arrow = ax.annotate(
        "", xy=(0.90, 0.46), xytext=(0.90, 0.34), xycoords="axes fraction",
        arrowprops=dict(arrowstyle="-|>", color="black", lw=2.5, mutation_scale=20),
    )
    north_arrow.arrow_patch.set_path_effects(
        [path_effects.withStroke(linewidth=4, foreground="white")]
    )
    north_label = ax.text(
        0.90, 0.475, "N", transform=ax.transAxes, ha="center", va="bottom",
        fontsize=13, fontweight="bold", color="black",
    )
    north_label.set_path_effects([path_effects.withStroke(linewidth=3, foreground="white")])

    width_m = (right - left) * METERS_PER_DEGREE_LAT * np.cos(np.radians(center_lat))
    width_ft = width_m * METERS_TO_FEET
    bar_length_ft = scalebar.nice_length_ft(width_ft)
    bar_x0, bar_y = 0.08, 0.34
    bar_x1 = bar_x0 + (bar_length_ft / width_ft)
    tick_h = 0.012
    scale_lines = ax.plot(
        [bar_x0, bar_x1], [bar_y, bar_y], transform=ax.transAxes, color="black", lw=2.5,
    )
    for x in (bar_x0, bar_x1):
        scale_lines += ax.plot(
            [x, x], [bar_y - tick_h, bar_y + tick_h], transform=ax.transAxes,
            color="black", lw=2.5,
        )
    for line in scale_lines:
        line.set_path_effects([path_effects.withStroke(linewidth=4, foreground="white")])
    scale_label_text = (
        f"{bar_length_ft:,.0f} ft" if bar_length_ft < 5280 else f"{bar_length_ft / 5280:g} mi"
    )
    scale_label = ax.text(
        (bar_x0 + bar_x1) / 2, bar_y + 0.02, scale_label_text, transform=ax.transAxes,
        ha="center", va="bottom", fontsize=9, fontweight="bold", color="black",
    )
    scale_label.set_path_effects([path_effects.withStroke(linewidth=3, foreground="white")])

    ax.set_xticks([])
    ax.set_yticks([])
    fig.tight_layout()

    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150)
    plt.close(fig)
    return buf.getvalue()
