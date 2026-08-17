# Elevation Hillshade Overlay Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a third generated image to the property report — a parcel-clipped hillshade (shaded relief) with elevation contour lines, parcel boundary, and building footprint overlaid — sourced from the GPXZ elevation API, matching the visual language of the existing satellite `map.png`.

**Architecture:** A new `elevation.py` module (sibling to `mapping.py`) owns all GPXZ/rendering logic and returns PNG bytes, exactly like `mapping.fetch_static_map_image` does today. `app.py`'s `generate_report()` route calls it right alongside the existing map-image step, using the same `parcel`/`building` geometries it already looked up — no new geometry lookups needed. The image is stored via a new `elevation_image_path` column on `property_reports`, following the exact migration pattern already used for `in_wui_zone` etc. in `db.py`.

**Tech Stack:** GPXZ elevation raster API (`https://api.gpxz.io/v1/elevation/raster`, needs `GPXZ_API_KEY`), numpy for hillshade math, matplotlib (`Agg` backend) for rendering, Pillow for decoding the GeoTIFF response. This has already been prototyped and validated end-to-end as a standalone script (`/Users/pfm/Documents/Projects/scripts/gpxz_hillshade.py`) against this exact property (205 Lower Evergreen Dr / parcel `SU-G-25`) — this plan ports that validated logic into the Flask app's existing patterns, it does not design it from scratch.

**Validated facts from the prototype (don't re-derive these):**
- GPXZ raster endpoint takes `bbox_left/right/bottom/top` (degrees) + `resolution_m`, header `x-api-key`, and returns a GeoTIFF (`image/tiff`) decodable with `PIL.Image.open` → `np.array`.
- Elevation values come back in **meters**. Native resolution at this address is **1m** (GPXZ's `/v1/elevation/points` endpoint reports `data_source: "us_3dep_1m"` here) — requesting finer than 1m just interpolates, so `resolution_m=1` is the honest default, not e.g. `0.5`.
- A 15m pad around the parcel bbox gives a reasonably framed image; hillshade must be computed from the **meters** array using `cellsize_m = resolution_m` (not the feet-converted array) or the slope math is wrong. Contours are converted to feet (`* 3.28084`) only for display/labels.
- Contour lines/labels need a white `path_effects.withStroke` halo or they're unreadable against the hillshade texture.
- `ax.contour(...).collections` **does not exist** on this matplotlib version — style the returned `QuadContourSet` directly (`contours.set_path_effects(...)`), not by iterating `.collections`.

---

### Task 1: Add GPXZ config

**Files:**
- Modify: `config.py`
- Modify: `.env.example`

- [ ] **Step 1: Add config values**

In `config.py`, add after the existing `AZURE_MAPS_KEY = os.environ["AZURE_MAPS_KEY"]` line:

```python
GPXZ_API_KEY = os.environ["GPXZ_API_KEY"]
GPXZ_RESOLUTION_M = float(os.environ.get("GPXZ_RESOLUTION_M", "1"))
GPXZ_PAD_M = float(os.environ.get("GPXZ_PAD_M", "15"))
GPXZ_CONTOUR_INTERVAL_FT = float(os.environ.get("GPXZ_CONTOUR_INTERVAL_FT", "5"))
```

This follows the same required-env-var convention as `AZURE_MAPS_KEY`/`GOOGLE_MAPS_KEY` — the app already fails fast at import time if those are missing, so `GPXZ_API_KEY` should behave the same way.

- [ ] **Step 2: Add to `.env.example`**

In `.env.example`, add after the `AZURE_MAPS_KEY=...` / `GOOGLE_MAPS_KEY=...` lines:

```
GPXZ_API_KEY=your_gpxz_api_key_here
# GPXZ_RESOLUTION_M=1
# GPXZ_PAD_M=15
# GPXZ_CONTOUR_INTERVAL_FT=5
```

- [ ] **Step 3: Add the real key to your local `.env`**

The key `ak_ntICfOUg_Mvt1jHYJCkbGEIe8` was already validated against GPXZ during prototyping (used for all the test renders in this conversation). Add `GPXZ_API_KEY=ak_ntICfOUg_Mvt1jHYJCkbGEIe8` to `.env` (not `.env.example`) so the app can actually run. Confirm `.env` is already gitignored (it is — `.gitignore` already excludes it).

- [ ] **Step 4: Add to test env setup**

In `tests/conftest.py`, add to the existing `os.environ.setdefault(...)` block:

```python
os.environ.setdefault("GPXZ_API_KEY", "test-gpxz-key")
```

- [ ] **Step 5: Commit**

```bash
git add config.py .env.example tests/conftest.py
git commit -m "config: add GPXZ elevation API settings"
```

---

### Task 2: Add Python dependencies

**Files:**
- Modify: `requirements.txt`

- [ ] **Step 1: Add packages**

`requirements.txt` currently has: `Flask`, `python-dotenv`, `requests`, `shapely`, `pyproj`. Add:

```
numpy
matplotlib
Pillow
```

- [ ] **Step 2: Install into the project venv**

```bash
cd /Users/pfm/Documents/Projects/wildfire
./venv/bin/pip install numpy matplotlib Pillow
```

- [ ] **Step 3: Commit**

```bash
git add requirements.txt
git commit -m "deps: add numpy, matplotlib, Pillow for elevation rendering"
```

---

### Task 3: Add `elevation_image_path` to the database

**Files:**
- Modify: `db.py`
- Test: `tests/test_db.py`

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_db.py`:

```python
def test_save_report_stores_elevation_image_path(db_path):
    db.save_report(
        db_path, 54023,
        parcel_acres=0.56, building_sqft=2781.6,
        map_image_path=None, streetview_image_path=None, streetview_status="OK",
        generated_at="2026-08-17T00:00:00",
        elevation_image_path="generated/elevation.png",
    )

    report = db.get_report(db_path, 54023)
    assert report["elevation_image_path"] == "generated/elevation.png"


def test_save_report_defaults_elevation_image_path_to_none_when_omitted(db_path):
    db.save_report(
        db_path, 54023,
        parcel_acres=0.56, building_sqft=2781.6,
        map_image_path=None, streetview_image_path=None, streetview_status="OK",
        generated_at="2026-08-17T00:00:00",
    )

    assert db.get_report(db_path, 54023)["elevation_image_path"] is None


def test_init_db_migrates_legacy_table_missing_elevation_image_path(tmp_path):
    path = str(tmp_path / "legacy2.db")
    conn = sqlite3.connect(path)
    conn.execute(
        """
        CREATE TABLE property_reports (
            objectid              INTEGER PRIMARY KEY,
            parcel_acres          REAL,
            building_sqft         REAL,
            map_image_path        TEXT,
            streetview_image_path TEXT,
            streetview_status     TEXT,
            generated_at          TEXT NOT NULL,
            in_wui_zone           INTEGER,
            fire_station_distance_mi REAL,
            fire_station_name     TEXT
        );
        """
    )
    conn.commit()
    conn.close()

    db.init_db(path)

    conn = db.get_connection(path)
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(property_reports)")}
    conn.close()

    assert "elevation_image_path" in cols
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
cd /Users/pfm/Documents/Projects/wildfire
./venv/bin/pytest tests/test_db.py -v -k elevation_image_path
```

Expected: all 3 FAIL — `save_report()` raises `TypeError: unexpected keyword argument 'elevation_image_path'`, and the migration test fails because the column doesn't exist.

- [ ] **Step 3: Implement — update the schema and migration**

In `db.py`, add `elevation_image_path TEXT` to the `CREATE TABLE property_reports` block in `SCHEMA`, right after `map_image_path`:

```python
CREATE TABLE IF NOT EXISTS property_reports (
    objectid               INTEGER PRIMARY KEY,
    parcel_acres           REAL,
    building_sqft          REAL,
    map_image_path         TEXT,
    elevation_image_path   TEXT,
    streetview_image_path  TEXT,
    streetview_status      TEXT,
    generated_at           TEXT NOT NULL,
    in_wui_zone            INTEGER,
    fire_station_distance_mi REAL,
    fire_station_name      TEXT
);
```

In `init_db()`, add a migration line alongside the existing ones:

```python
    if "elevation_image_path" not in existing_cols:
        conn.execute("ALTER TABLE property_reports ADD COLUMN elevation_image_path TEXT")
```

- [ ] **Step 4: Implement — update `save_report()`**

Add `elevation_image_path=None` to the parameter list (right after `map_image_path`), and wire it into both the `INSERT` column list / `VALUES` and the `ON CONFLICT ... DO UPDATE SET` clause:

```python
def save_report(
    db_path,
    objectid,
    parcel_acres,
    building_sqft,
    map_image_path,
    streetview_image_path,
    streetview_status,
    generated_at,
    elevation_image_path=None,
    in_wui_zone=None,
    fire_station_distance_mi=None,
    fire_station_name=None,
):
    conn = get_connection(db_path)
    conn.execute(
        """
        INSERT INTO property_reports (
            objectid, parcel_acres, building_sqft, map_image_path, elevation_image_path,
            streetview_image_path, streetview_status, generated_at, in_wui_zone,
            fire_station_distance_mi, fire_station_name
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(objectid) DO UPDATE SET
            parcel_acres              = excluded.parcel_acres,
            building_sqft             = excluded.building_sqft,
            map_image_path            = excluded.map_image_path,
            elevation_image_path      = excluded.elevation_image_path,
            streetview_image_path     = excluded.streetview_image_path,
            streetview_status         = excluded.streetview_status,
            generated_at              = excluded.generated_at,
            in_wui_zone               = excluded.in_wui_zone,
            fire_station_distance_mi  = excluded.fire_station_distance_mi,
            fire_station_name         = excluded.fire_station_name
        """,
        (
            objectid,
            parcel_acres,
            building_sqft,
            map_image_path,
            elevation_image_path,
            streetview_image_path,
            streetview_status,
            generated_at,
            in_wui_zone,
            fire_station_distance_mi,
            fire_station_name,
        ),
    )
    conn.commit()
    conn.close()
```

Note the placeholder count in `VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)` is now 11, matching the 11-column INSERT list.

- [ ] **Step 5: Run tests to verify they pass**

```bash
./venv/bin/pytest tests/test_db.py -v
```

Expected: PASS, all tests including the pre-existing ones (this is a backward-compatible additive change).

- [ ] **Step 6: Commit**

```bash
git add db.py tests/test_db.py
git commit -m "db: add elevation_image_path column to property_reports"
```

---

### Task 4: Build the `elevation.py` module

**Files:**
- Create: `elevation.py`
- Test: `tests/test_elevation.py`

- [ ] **Step 1: Write the failing tests**

Create `tests/test_elevation.py`:

```python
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
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
cd /Users/pfm/Documents/Projects/wildfire
./venv/bin/pytest tests/test_elevation.py -v
```

Expected: FAIL with `ModuleNotFoundError: No module named 'elevation'`.

- [ ] **Step 3: Implement `elevation.py`**

Create `elevation.py`:

```python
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
):
    """Fetch elevation for the parcel's padded bbox and render a hillshade + contours PNG,
    with the parcel boundary (blue) and building footprint (red, if given) overlaid.
    Returns PNG bytes."""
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
            edgecolor="red", linewidth=2,
        ))

    ax.set_xticks([])
    ax.set_yticks([])
    fig.tight_layout()

    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150)
    plt.close(fig)
    return buf.getvalue()
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
./venv/bin/pytest tests/test_elevation.py -v
```

Expected: PASS (8 tests).

- [ ] **Step 5: Commit**

```bash
git add elevation.py tests/test_elevation.py
git commit -m "feat: add elevation.py for GPXZ hillshade+contour rendering"
```

---

### Task 5: Wire elevation rendering into the report generation route

**Files:**
- Modify: `app.py`
- Test: `tests/test_app.py`

- [ ] **Step 1: Write the failing tests**

In `tests/test_app.py`, modify `test_generate_report_full_success` to also patch and assert on elevation (add `@patch("app.elevation")` to the decorator stack, add the mock param, set a return value, and assert the file was written):

```python
@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_generate_report_full_success(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    building = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = building
    mock_geometry.acres.return_value = 0.56
    mock_geometry.square_feet.return_value = 2781.6
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_elevation.render_elevation_image.return_value = b"fake-elevation-bytes"
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.return_value = True

    resp = client.post("/generate-report", follow_redirects=True)

    assert resp.status_code == 200
    assert b"Report generated" in resp.data
    report = db.get_report(config.DATABASE, app_module.DISPLAY_OBJECTID)
    assert report["parcel_acres"] == 0.56
    assert report["building_sqft"] == 2781.6
    assert report["streetview_status"] == "OK"
    assert report["elevation_image_path"] is not None
    map_path = app_module.GENERATED_DIR + "/" + app_module.MAP_IMAGE_FILENAME
    with open(map_path, "rb") as f:
        assert f.read() == b"fake-map-bytes"
    elevation_path = app_module.GENERATED_DIR + "/" + app_module.ELEVATION_IMAGE_FILENAME
    with open(elevation_path, "rb") as f:
        assert f.read() == b"fake-elevation-bytes"
    streetview_path = app_module.GENERATED_DIR + "/" + app_module.STREETVIEW_IMAGE_FILENAME
    with open(streetview_path, "rb") as f:
        assert f.read() == b"fake-streetview-bytes"
    mock_elevation.render_elevation_image.assert_called_once_with(
        parcel["geometry"], building["geometry"], config.GPXZ_API_KEY,
        resolution_m=config.GPXZ_RESOLUTION_M, pad_m=config.GPXZ_PAD_M,
        contour_interval_ft=config.GPXZ_CONTOUR_INTERVAL_FT,
    )
```

Every other existing test in `test_app.py` that patches `@patch("app.mapping")` alongside `@patch("app.geometry")` for a `/generate-report` POST (e.g. `test_generate_report_no_building_found_partial_success`) also needs `@patch("app.elevation")` added to its decorator stack and `mock_elevation` added as a parameter — otherwise the real `elevation.render_elevation_image` runs against the real network during those tests and fails/hangs. Search for every occurrence:

```bash
grep -n '@patch("app.mapping")' tests/test_app.py
```

For each one, add `@patch("app.elevation")` directly above `@patch("app.mapping")` and add `mock_elevation` as the corresponding positional parameter (mocks are injected bottom-up, so a decorator added above `mapping`'s decorator becomes the parameter immediately after `mock_mapping`). Give each a `mock_elevation.render_elevation_image.return_value = b"fake-elevation-bytes"` unless the test is specifically about a different failure mode.

Also add a new test for the failure path, mirroring how other optional steps degrade gracefully:

```python
@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_generate_report_elevation_image_failure_is_non_fatal(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    building = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = building
    mock_geometry.acres.return_value = 0.56
    mock_geometry.square_feet.return_value = 2781.6
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_elevation.render_elevation_image.side_effect = RuntimeError("GPXZ 401: API Key required")
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.return_value = True

    resp = client.post("/generate-report", follow_redirects=True)

    assert resp.status_code == 200
    assert b"elevation image failed" in resp.data
    report = db.get_report(config.DATABASE, app_module.DISPLAY_OBJECTID)
    assert report is not None
    assert report["elevation_image_path"] is None
    assert report["map_image_path"] is not None  # other steps still succeeded
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
./venv/bin/pytest tests/test_app.py -v -k generate_report
```

Expected: FAIL — `AttributeError: <module 'app'> does not have the attribute 'elevation'` (module not imported/used yet), and real network calls in the un-patched existing tests.

- [ ] **Step 3: Implement — import and constants**

In `app.py`, add `elevation` to the existing import block (alphabetically, matching the existing style):

```python
import arcgis_client
import arcgis_public
import config
import db
import elevation
import geometry
import mapping
import streetview
```

Add a filename constant next to `STREETVIEW_IMAGE_FILENAME`:

```python
MAP_IMAGE_FILENAME = "map.png"
ELEVATION_IMAGE_FILENAME = "elevation.png"
STREETVIEW_IMAGE_FILENAME = "streetview.jpg"
```

- [ ] **Step 4: Implement — generate the image in `generate_report()`**

In `app.py`, inside `generate_report()`, add a new try/except block right after the existing map-image block (after the `map_image_path = ...` / `except Exception as exc: notes.append(f"map image failed: {exc}")` block, before the streetview block):

```python
    elevation_image_path = None
    try:
        image_bytes = elevation.render_elevation_image(
            parcel["geometry"],
            building["geometry"] if building else None,
            config.GPXZ_API_KEY,
            resolution_m=config.GPXZ_RESOLUTION_M,
            pad_m=config.GPXZ_PAD_M,
            contour_interval_ft=config.GPXZ_CONTOUR_INTERVAL_FT,
        )
        with open(_generated_file_path(ELEVATION_IMAGE_FILENAME), "wb") as f:
            f.write(image_bytes)
        elevation_image_path = _static_relative_path(ELEVATION_IMAGE_FILENAME)
    except Exception as exc:
        notes.append(f"elevation image failed: {exc}")
```

Then add `elevation_image_path=elevation_image_path,` to the `db.save_report(...)` call, alongside the existing `map_image_path=map_image_path,` line.

- [ ] **Step 5: Implement — expose it in `_build_report_view()`**

In `app.py`, in `_build_report_view()`, add alongside the existing `map_image_url` block:

```python
    elevation_image_url = None
    if report_row["elevation_image_path"]:
        elevation_image_url = (
            url_for("static", filename=report_row["elevation_image_path"]) + f"?t={cache_bust}"
        )
```

And add `"elevation_image_url": elevation_image_url,` to the returned dict.

- [ ] **Step 6: Implement — include it in export copying**

In `app.py`, in `_copy_report_images()`, add a third tuple to the loop:

```python
    for url_key, filename in (
        ("map_image_url", MAP_IMAGE_FILENAME),
        ("elevation_image_url", ELEVATION_IMAGE_FILENAME),
        ("streetview_image_url", STREETVIEW_IMAGE_FILENAME),
    ):
```

- [ ] **Step 7: Run tests to verify they pass**

```bash
./venv/bin/pytest tests/test_app.py -v
```

Expected: PASS, full suite.

- [ ] **Step 8: Commit**

```bash
git add app.py tests/test_app.py
git commit -m "feat: generate and persist elevation hillshade image in report flow"
```

---

### Task 6: Show the image in the report template

**Files:**
- Modify: `templates/index.html:484-491`

- [ ] **Step 1: Add a second figure to the existing gallery block**

The existing block at `templates/index.html:484-491` is:

```html
        {% if report.map_image_url %}
          <div class="gallery">
            <figure>
              <img src="{{ report.map_image_url }}" alt="Map of parcel and building outline">
              <figcaption>Parcel &amp; footprint outline - Satellite</figcaption>
            </figure>
          </div>
        {% endif %}
```

Replace it with a single gallery div containing both figures (so they lay out side-by-side under the existing `.gallery` CSS, matching the site's existing 2-up gallery styling used elsewhere for site photos):

```html
        {% if report.map_image_url or report.elevation_image_url %}
          <div class="gallery">
            {% if report.map_image_url %}
              <figure>
                <img src="{{ report.map_image_url }}" alt="Map of parcel and building outline">
                <figcaption>Parcel &amp; footprint outline - Satellite</figcaption>
              </figure>
            {% endif %}
            {% if report.elevation_image_url %}
              <figure>
                <img src="{{ report.elevation_image_url }}" alt="Hillshade and elevation contours of parcel and building outline">
                <figcaption>Parcel &amp; footprint outline - Elevation &amp; terrain</figcaption>
              </figure>
            {% endif %}
          </div>
        {% endif %}
```

- [ ] **Step 2: Manually verify in the browser**

```bash
cd /Users/pfm/Documents/Projects/wildfire
./venv/bin/flask run
```

Visit the running app, click "Sync" then "Generate Report" (or whatever the existing UI buttons are labeled — check `templates/index.html` around the sync/generate-report forms if unsure), and confirm both images render side by side under "Reference Map and Locations of Concern".

- [ ] **Step 3: Commit**

```bash
git add templates/index.html
git commit -m "ui: show elevation hillshade image alongside satellite map in report"
```

---

### Task 7: Full verification

- [ ] **Step 1: Run the entire test suite**

```bash
cd /Users/pfm/Documents/Projects/wildfire
./venv/bin/pytest -v
```

Expected: PASS, no regressions.

- [ ] **Step 2: Run a real end-to-end generation** (uses the real GPXZ API, real network)

```bash
./venv/bin/flask run
```

In the browser: Sync → Generate Report, confirm `static/generated/elevation.png` is created and looks like the validated prototype output (hillshade + orange contour lines with white halos + blue parcel outline + red building outline, no axis clutter). Compare visually against the reference image already produced during prototyping if needed.

- [ ] **Step 3: Run Export Report and confirm the exported HTML includes the elevation image**

```bash
# via the "Export Report" button in the UI, then:
ls export/images/elevation.png
grep elevation export/index.html
```
