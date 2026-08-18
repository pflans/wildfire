# Site Slope (Real DEM-Derived Degrees) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Compute real ground slope (degrees from horizontal) from DEM elevation data and show it as two new informational Property Info rows — slope at the building footprint, and slope averaged across the whole parcel — without touching the existing manual `ac_overhang` assessor field or its scoring.

**Architecture:** A new `elevation.compute_site_slope_degrees()` fetches a small DEM raster around the parcel (reusing the existing GPXZ fetch helper), computes a per-pixel slope-in-degrees grid via the standard gradient formula, and averages it over each polygon (building, parcel) using point-in-polygon masking. `app.py` calls this during report generation, persists the two values to two new SQLite columns, and surfaces them as two new Property Info rows.

**Tech Stack:** Python, Flask, numpy, matplotlib (`matplotlib.path.Path` for point-in-polygon masking — no new dependency), SQLite.

## Global Constraints

- `ac_overhang` (the assessor's manual "Slope" entry) and its scoring in `_SLOPE_BAND_RUBRIC`/`SCORING_RUBRIC` must not be modified.
- Slope values are informational only — not wired into any scoring calculation.
- Reuse `config.GPXZ_API_KEY`, `config.GPXZ_RESOLUTION_M`, `config.GPXZ_PAD_M` — do not add new config values.
- Display values rounded to the nearest whole degree.
- Failures in the slope lookup must not block report generation — same try/except-into-`notes` pattern as the existing WUI/fire-station/historical-fire lookups in `app.py`.

---

### Task 1: `elevation.compute_site_slope_degrees`

**Files:**
- Modify: `elevation.py` (add `from matplotlib.path import Path` import; add new function after `fetch_elevation_raster`, which ends at line 57)
- Test: `tests/test_elevation.py`

**Interfaces:**
- Produces: `elevation.compute_site_slope_degrees(parcel_geometry, building_geometry, api_key, resolution_m=1, pad_m=15) -> (building_slope_deg, parcel_slope_deg)`. Both are `float` degrees or `None`. `building_slope_deg` is `None` when `building_geometry` is `None` or its mask matches zero raster cells. `parcel_slope_deg` is `None` only if the parcel mask matches zero cells (should not happen in practice).
- Consumes: `elevation.fetch_elevation_raster(bbox, resolution_m, api_key)` (existing, unchanged) and `elevation._bbox_with_padding(geometry_dict, pad_m)` (existing, unchanged).

- [ ] **Step 1: Write the failing tests**

Open `tests/test_elevation.py`. Confirm it already has `import numpy as np`, `import pytest`, `from unittest.mock import MagicMock, patch`, and the `_square_geometry(center_lon, center_lat, half_size)` helper near the top (it does — these are used by the existing `render_elevation_image` tests). Add these three tests at the end of the file:

```python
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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `source venv/bin/activate && python -m pytest tests/test_elevation.py -q -k compute_site_slope_degrees`
Expected: FAIL with `AttributeError: module 'elevation' has no attribute 'compute_site_slope_degrees'` (3 failures).

- [ ] **Step 3: Add the import**

In `elevation.py`, change:

```python
from matplotlib.patches import Polygon as MplPolygon
from PIL import Image
```

to:

```python
from matplotlib.patches import Polygon as MplPolygon
from matplotlib.path import Path
from PIL import Image
```

- [ ] **Step 4: Write the implementation**

In `elevation.py`, insert this new function immediately after `fetch_elevation_raster` (which currently ends at line 57 with `return np.array(Image.open(io.BytesIO(response.content)))`), before `def hillshade(...)`:

```python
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
    if building_geometry:
        building_mask = Path(building_geometry["coordinates"][0]).contains_points(points).reshape(rows, cols)
        if building_mask.any():
            building_slope = float(np.nanmean(slope_deg[building_mask]))

    return building_slope, parcel_slope
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `source venv/bin/activate && python -m pytest tests/test_elevation.py -q`
Expected: PASS, all tests in the file green (existing tests plus the 3 new ones).

- [ ] **Step 6: Commit**

```bash
git add elevation.py tests/test_elevation.py
git commit -m "$(cat <<'EOF'
feat: compute real site slope from DEM data

Averages a gradient-based slope-in-degrees grid over the building
footprint and parcel polygons, for the new informational Property
Info rows (does not touch the existing manual ac_overhang scoring).

Co-Authored-By: Claude Sonnet 5 <noreply@anthropic.com>
EOF
)"
```

---

### Task 2: `db.py` — persist the two slope values

**Files:**
- Modify: `db.py`
- Test: `tests/test_db.py`

**Interfaces:**
- Consumes: nothing from Task 1 (independent).
- Produces: `db.save_report(..., site_slope_building_deg=None, site_slope_parcel_deg=None)` (two new optional kwargs); `db.get_report(...)` rows gain `row["site_slope_building_deg"]` and `row["site_slope_parcel_deg"]` (both `REAL`, nullable). Task 3 relies on these exact column/kwarg names.

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_db.py` (it already has `import json`, `import sqlite3`, `import pytest`, `import db`, and the `db_path` fixture — reuse them):

```python
def test_save_report_stores_site_slope_degrees(db_path):
    db.save_report(
        db_path, 54023,
        parcel_acres=0.56, building_sqft=2781.6,
        map_image_path=None, streetview_image_path=None, streetview_status="OK",
        generated_at="2026-08-18T00:00:00",
        site_slope_building_deg=24.3, site_slope_parcel_deg=18.1,
    )

    report = db.get_report(db_path, 54023)
    assert report["site_slope_building_deg"] == pytest.approx(24.3)
    assert report["site_slope_parcel_deg"] == pytest.approx(18.1)


def test_save_report_defaults_site_slope_degrees_to_none_when_omitted(db_path):
    db.save_report(
        db_path, 54023,
        parcel_acres=0.56, building_sqft=2781.6,
        map_image_path=None, streetview_image_path=None, streetview_status="OK",
        generated_at="2026-08-18T00:00:00",
    )

    report = db.get_report(db_path, 54023)
    assert report["site_slope_building_deg"] is None
    assert report["site_slope_parcel_deg"] is None


def test_init_db_migrates_legacy_table_missing_site_slope_degrees(tmp_path):
    path = str(tmp_path / "legacy5.db")
    conn = sqlite3.connect(path)
    conn.execute(
        """
        CREATE TABLE property_reports (
            objectid              INTEGER PRIMARY KEY,
            parcel_acres          REAL,
            building_sqft         REAL,
            map_image_path        TEXT,
            elevation_image_path  TEXT,
            zones_map_image_path  TEXT,
            streetview_image_path TEXT,
            streetview_status     TEXT,
            generated_at          TEXT NOT NULL,
            in_wui_zone           INTEGER,
            fire_station_distance_mi REAL,
            fire_station_name     TEXT,
            historical_fires_json TEXT
        );
        """
    )
    conn.commit()
    conn.close()

    db.init_db(path)

    conn = db.get_connection(path)
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(property_reports)")}
    conn.close()

    assert "site_slope_building_deg" in cols
    assert "site_slope_parcel_deg" in cols
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `source venv/bin/activate && python -m pytest tests/test_db.py -q -k site_slope`
Expected: FAIL — `test_save_report_stores_site_slope_degrees` and `test_init_db_migrates_legacy_table_missing_site_slope_degrees` fail with `TypeError: save_report() got an unexpected keyword argument 'site_slope_building_deg'`; `test_save_report_defaults_site_slope_degrees_to_none_when_omitted` fails with `IndexError: No item with that key`.

- [ ] **Step 3: Add the columns to the schema**

In `db.py`, change:

```python
    fire_station_distance_mi REAL,
    fire_station_name      TEXT,
    historical_fires_json  TEXT
);
"""
```

to:

```python
    fire_station_distance_mi REAL,
    fire_station_name      TEXT,
    historical_fires_json  TEXT,
    site_slope_building_deg REAL,
    site_slope_parcel_deg  REAL
);
"""
```

- [ ] **Step 4: Add the migration guard**

In `db.py`, change:

```python
    if "historical_fires_json" not in existing_cols:
        conn.execute("ALTER TABLE property_reports ADD COLUMN historical_fires_json TEXT")
    conn.commit()
```

to:

```python
    if "historical_fires_json" not in existing_cols:
        conn.execute("ALTER TABLE property_reports ADD COLUMN historical_fires_json TEXT")
    if "site_slope_building_deg" not in existing_cols:
        conn.execute("ALTER TABLE property_reports ADD COLUMN site_slope_building_deg REAL")
    if "site_slope_parcel_deg" not in existing_cols:
        conn.execute("ALTER TABLE property_reports ADD COLUMN site_slope_parcel_deg REAL")
    conn.commit()
```

- [ ] **Step 5: Add the `save_report` parameters and SQL**

In `db.py`, change the `save_report` signature from:

```python
    fire_station_distance_mi=None,
    fire_station_name=None,
    historical_fires_json=None,
):
```

to:

```python
    fire_station_distance_mi=None,
    fire_station_name=None,
    historical_fires_json=None,
    site_slope_building_deg=None,
    site_slope_parcel_deg=None,
):
```

Change the `INSERT`/`ON CONFLICT` SQL from:

```python
        INSERT INTO property_reports (
            objectid, parcel_acres, building_sqft, map_image_path, elevation_image_path,
            zones_map_image_path, streetview_image_path, streetview_status, generated_at,
            in_wui_zone, fire_station_distance_mi, fire_station_name, historical_fires_json
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(objectid) DO UPDATE SET
            parcel_acres              = excluded.parcel_acres,
            building_sqft             = excluded.building_sqft,
            map_image_path            = excluded.map_image_path,
            elevation_image_path      = excluded.elevation_image_path,
            zones_map_image_path      = excluded.zones_map_image_path,
            streetview_image_path     = excluded.streetview_image_path,
            streetview_status         = excluded.streetview_status,
            generated_at              = excluded.generated_at,
            in_wui_zone               = excluded.in_wui_zone,
            fire_station_distance_mi  = excluded.fire_station_distance_mi,
            fire_station_name         = excluded.fire_station_name,
            historical_fires_json     = excluded.historical_fires_json
        """,
        (
            objectid,
            parcel_acres,
            building_sqft,
            map_image_path,
            elevation_image_path,
            zones_map_image_path,
            streetview_image_path,
            streetview_status,
            generated_at,
            in_wui_zone,
            fire_station_distance_mi,
            fire_station_name,
            historical_fires_json,
        ),
    )
```

to:

```python
        INSERT INTO property_reports (
            objectid, parcel_acres, building_sqft, map_image_path, elevation_image_path,
            zones_map_image_path, streetview_image_path, streetview_status, generated_at,
            in_wui_zone, fire_station_distance_mi, fire_station_name, historical_fires_json,
            site_slope_building_deg, site_slope_parcel_deg
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(objectid) DO UPDATE SET
            parcel_acres              = excluded.parcel_acres,
            building_sqft             = excluded.building_sqft,
            map_image_path            = excluded.map_image_path,
            elevation_image_path      = excluded.elevation_image_path,
            zones_map_image_path      = excluded.zones_map_image_path,
            streetview_image_path     = excluded.streetview_image_path,
            streetview_status         = excluded.streetview_status,
            generated_at              = excluded.generated_at,
            in_wui_zone               = excluded.in_wui_zone,
            fire_station_distance_mi  = excluded.fire_station_distance_mi,
            fire_station_name         = excluded.fire_station_name,
            historical_fires_json     = excluded.historical_fires_json,
            site_slope_building_deg   = excluded.site_slope_building_deg,
            site_slope_parcel_deg     = excluded.site_slope_parcel_deg
        """,
        (
            objectid,
            parcel_acres,
            building_sqft,
            map_image_path,
            elevation_image_path,
            zones_map_image_path,
            streetview_image_path,
            streetview_status,
            generated_at,
            in_wui_zone,
            fire_station_distance_mi,
            fire_station_name,
            historical_fires_json,
            site_slope_building_deg,
            site_slope_parcel_deg,
        ),
    )
```

- [ ] **Step 6: Run tests to verify they pass**

Run: `source venv/bin/activate && python -m pytest tests/test_db.py -q`
Expected: PASS, all tests in the file green.

- [ ] **Step 7: Commit**

```bash
git add db.py tests/test_db.py
git commit -m "$(cat <<'EOF'
feat: add site_slope_building_deg/site_slope_parcel_deg columns

Co-Authored-By: Claude Sonnet 5 <noreply@anthropic.com>
EOF
)"
```

---

### Task 3: `app.py` — wire the lookup into report generation and Property Info

**Files:**
- Modify: `app.py`
- Test: `tests/test_app.py`

**Interfaces:**
- Consumes: `elevation.compute_site_slope_degrees(parcel_geometry, building_geometry, api_key, resolution_m=1, pad_m=15) -> (building_slope_deg, parcel_slope_deg)` (Task 1). `db.save_report(..., site_slope_building_deg=None, site_slope_parcel_deg=None)` (Task 2).
- Produces: `app._slope_rows(report) -> list[dict]` (0-2 dicts, each `{"field": str, "value": str, "is_text": True}`), consumed by `_build_page_context` the same way `_wind_exposure_row`/`_fire_station_row` already are.

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_app.py` (it already has `import json`, `import pytest`, `from unittest.mock import patch`, `import app as app_module`, `import config`, `import db`, plus the `client` fixture, `_full_attrs()`, and `_sync_display_record()` helpers — reuse them):

```python
def test_slope_rows_empty_when_no_report():
    assert app_module._slope_rows(None) == []


def test_slope_rows_empty_when_both_values_missing():
    assert app_module._slope_rows({
        "site_slope_building_deg": None, "site_slope_parcel_deg": None,
    }) == []


def test_slope_rows_formats_both_values():
    rows = app_module._slope_rows({
        "site_slope_building_deg": 24.4, "site_slope_parcel_deg": 18.2,
    })
    assert rows == [
        {"field": "Slope at Structure", "value": "24°", "is_text": True},
        {"field": "Slope Across Parcel", "value": "18° avg", "is_text": True},
    ]


def test_slope_rows_omits_missing_building_value():
    rows = app_module._slope_rows({
        "site_slope_building_deg": None, "site_slope_parcel_deg": 18.2,
    })
    assert rows == [{"field": "Slope Across Parcel", "value": "18° avg", "is_text": True}]


@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_generate_report_stores_site_slope_degrees(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    building = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = building
    mock_geometry.acres.return_value = 0.56
    mock_geometry.square_feet.return_value = 2781.6
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_elevation.render_elevation_image.return_value = b"fake-elevation-bytes"
    mock_elevation.compute_site_slope_degrees.return_value = (24.4, 18.2)
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.return_value = False

    client.post("/generate-report")

    report = db.get_report(config.DATABASE, app_module.DISPLAY_OBJECTID)
    assert report["site_slope_building_deg"] == pytest.approx(24.4)
    assert report["site_slope_parcel_deg"] == pytest.approx(18.2)
    args, kwargs = mock_elevation.compute_site_slope_degrees.call_args
    assert args[0] == parcel["geometry"]
    assert args[1] == building["geometry"]
    assert args[2] == config.GPXZ_API_KEY
    assert kwargs["resolution_m"] == config.GPXZ_RESOLUTION_M
    assert kwargs["pad_m"] == config.GPXZ_PAD_M


@patch("app.arcgis_public")
@patch("app.streetview")
@patch("app.elevation")
@patch("app.mapping")
@patch("app.geometry")
def test_index_shows_slope_rows(mock_geometry, mock_mapping, mock_elevation, mock_streetview, mock_arcgis_public, client):
    _sync_display_record()
    parcel = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    building = {"properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_containing_feature.return_value = parcel
    mock_geometry.find_largest_feature_within.return_value = building
    mock_geometry.acres.return_value = 0.56
    mock_geometry.square_feet.return_value = 2781.6
    mock_mapping.fetch_static_map_image.return_value = b"fake-map-bytes"
    mock_elevation.render_elevation_image.return_value = b"fake-elevation-bytes"
    mock_elevation.compute_site_slope_degrees.return_value = (24.4, 18.2)
    mock_streetview.fetch_streetview_image.return_value = (b"fake-streetview-bytes", "OK")
    mock_arcgis_public.point_intersects_layer.return_value = False
    client.post("/generate-report")

    resp = client.get("/")
    text = resp.data.decode()
    property_info_idx = text.index("Property Info")
    end_idx = text.index("</table>", property_info_idx)
    property_info_html = text[property_info_idx:end_idx]

    assert "Slope at Structure" in property_info_html
    assert "24°" in property_info_html
    assert "Slope Across Parcel" in property_info_html
    assert "18° avg" in property_info_html
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `source venv/bin/activate && python -m pytest tests/test_app.py -q -k slope`
Expected: FAIL — the `_slope_rows` tests with `AttributeError: module 'app' has no attribute '_slope_rows'`; the two integration tests with `AssertionError` (or `IndexError`/`KeyError` from `report["site_slope_building_deg"]`) since nothing populates those columns yet.

- [ ] **Step 3: Add the `_slope_rows` function**

In `app.py`, add this function right after `_historical_fire_rows` (which currently ends with `return rows` before `def _build_page_context():`):

```python
def _slope_rows(report):
    if report is None:
        return []
    rows = []
    if report["site_slope_building_deg"] is not None:
        rows.append({
            "field": "Slope at Structure",
            "value": f"{report['site_slope_building_deg']:.0f}°",
            "is_text": True,
        })
    if report["site_slope_parcel_deg"] is not None:
        rows.append({
            "field": "Slope Across Parcel",
            "value": f"{report['site_slope_parcel_deg']:.0f}° avg",
            "is_text": True,
        })
    return rows
```

- [ ] **Step 4: Surface the two columns in `_build_report_view`**

In `app.py`, change:

```python
        "fire_station_distance_mi": report_row["fire_station_distance_mi"],
        "fire_station_name": report_row["fire_station_name"],
        "historical_fires": (
            json.loads(report_row["historical_fires_json"])
            if report_row["historical_fires_json"] else []
        ),
    }
```

to:

```python
        "fire_station_distance_mi": report_row["fire_station_distance_mi"],
        "fire_station_name": report_row["fire_station_name"],
        "historical_fires": (
            json.loads(report_row["historical_fires_json"])
            if report_row["historical_fires_json"] else []
        ),
        "site_slope_building_deg": report_row["site_slope_building_deg"],
        "site_slope_parcel_deg": report_row["site_slope_parcel_deg"],
    }
```

- [ ] **Step 5: Wire `_slope_rows` into `_build_page_context`**

In `app.py`, change:

```python
    fire_station_row = _fire_station_row(report)
    if identification_rows and fire_station_row:
        identification_rows.append(fire_station_row)
    if identification_rows:
        identification_rows.append(_wind_exposure_row())
    historical_fire_rows = _historical_fire_rows(report)
```

to:

```python
    fire_station_row = _fire_station_row(report)
    if identification_rows and fire_station_row:
        identification_rows.append(fire_station_row)
    if identification_rows:
        identification_rows.extend(_slope_rows(report))
        identification_rows.append(_wind_exposure_row())
    historical_fire_rows = _historical_fire_rows(report)
```

- [ ] **Step 6: Add the lookup in `generate_report()`**

In `app.py`, change:

```python
    historical_fires_json = None
    try:
        radius_m = HISTORICAL_FIRE_SEARCH_RADIUS_MI * METERS_PER_MILE
```

to:

```python
    site_slope_building_deg = None
    site_slope_parcel_deg = None
    try:
        site_slope_building_deg, site_slope_parcel_deg = elevation.compute_site_slope_degrees(
            parcel["geometry"],
            building["geometry"] if building else None,
            config.GPXZ_API_KEY,
            resolution_m=config.GPXZ_RESOLUTION_M,
            pad_m=config.GPXZ_PAD_M,
        )
    except Exception as exc:
        notes.append(f"site slope lookup failed: {exc}")

    historical_fires_json = None
    try:
        radius_m = HISTORICAL_FIRE_SEARCH_RADIUS_MI * METERS_PER_MILE
```

- [ ] **Step 7: Pass the values to `save_report`**

In `app.py`, change:

```python
        fire_station_distance_mi=fire_station_distance_mi,
        fire_station_name=fire_station_name,
        historical_fires_json=historical_fires_json,
    )
```

to:

```python
        fire_station_distance_mi=fire_station_distance_mi,
        fire_station_name=fire_station_name,
        historical_fires_json=historical_fires_json,
        site_slope_building_deg=site_slope_building_deg,
        site_slope_parcel_deg=site_slope_parcel_deg,
    )
```

- [ ] **Step 8: Run tests to verify they pass**

Run: `source venv/bin/activate && python -m pytest tests/test_app.py -q`
Expected: PASS, all tests in the file green.

- [ ] **Step 9: Run the full suite**

Run: `source venv/bin/activate && python -m pytest -q`
Expected: PASS, every test in the project green.

- [ ] **Step 10: Commit**

```bash
git add app.py tests/test_app.py
git commit -m "$(cat <<'EOF'
feat: show real site slope in Property Info

Wires elevation.compute_site_slope_degrees into report generation
and displays it as two new Property Info rows (structure + parcel
average), independent of the existing manual ac_overhang scoring.

Co-Authored-By: Claude Sonnet 5 <noreply@anthropic.com>
EOF
)"
```

---

## Final Verification

After all three tasks:

1. Run `source venv/bin/activate && python -m pytest -q` — full suite green.
2. Start the dev server and regenerate a real report (as done for every other feature in this session — `python -c "import app; app.app.run(port=5050)"`, then `POST /generate-report`), and confirm "Slope at Structure" and "Slope Across Parcel" render in Property Info with plausible degree values for the real synced property (mountainside lot — expect values well above 0°, and the parcel-wide figure typically different from the structure-only figure).
3. Confirm `ac_overhang`'s row in the Site and Access Findings and Scores table is completely unchanged (still shows the assessor's manual Y/N-severity value, not a computed one).
