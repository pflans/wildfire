# Eagle Cove Summary Sheet Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Generate a single printable HTML page listing all 55 Eagle Cove properties (address, BuildingID, ParcelID, Status, Assessor, Assessment Date, Risk Rating, and a small top-down aerial thumbnail of the building) as a status/tracking overview — not a fill-in-the-blanks form.

**Architecture:** A new standalone CLI script reuses the existing ArcGIS auth/fetch and parcel/building-lookup logic (from `scripts/generate_eagle_cove_reports.py`'s established pattern) to resolve each property's building footprint, then fetches a free top-down aerial crop from Esri's public World Imagery service (no API key, no cost) for each footprint's bounding box, embeds it as base64, and renders one self-contained HTML table via the existing Flask app's template engine.

**Tech Stack:** Python 3, Flask/Jinja2 (existing), `requests` (existing `arcgis_public.py` conventions), pytest + `unittest.mock`.

Builds directly on top of the already-implemented (and already committed, on this same branch) `docs/superpowers/plans/2026-09-29-eagle-cove-batch-reports.md` — reuses `config.WILDWOODRISK_CLIENT_ID`/`SECRET`, `config.EAGLE_COVE_HA_LAYER_URL`, `config.PARCELS_GEOJSON_PATH`, `config.EAGLE_COVE_FOOTPRINTS_GEOJSON_PATH`, `geometry.find_feature_by_property`, `geometry.find_containing_feature`, `geometry.find_nearest_feature_within`, `geometry.find_largest_feature_within`, and `arcgis_client.get_access_token`/`fetch_all_features` — all already shipped. No design spec doc for this smaller feature; the design was worked out directly in conversation.

---

## Key design decisions (from conversation)

- **This is a status/tracking overview, not a fill-in form.** Fields shown: Address, BuildingID, ParcelID, Status, Assessor, Assessment Date, Risk Rating — the fields that answer "is this done, and by whom," not the ~26 individual blank checklist items.
- **Every one of the 55 properties appears as a row, always** — even if parcel/building resolution fails entirely for that property (unlike the batch report script, which skips a property it can't fully process). A resolution failure degrades to a "No footprint" placeholder image, not a missing row — this is a listing of every property, not a batch of independent report artifacts.
- **Aerial thumbnail, not a locally-rendered outline.** Fetched from Esri's public World Imagery `MapServer/export` endpoint (free, no API key) — a genuine top-down photo crop, not a drawn polygon.
- **Tightly cropped to the building footprint** (user's explicit choice), with a small fixed 5-meter padding so the building isn't literally touching the image edge.
- **HTML page styled for print**, matching this app's existing pattern (the single-property reports are also print-styled HTML, not server-generated PDFs) — the user prints/saves as PDF from their browser.
- **Zero paid-API cost** — unlike the batch report script (which the user deliberately hasn't run for real yet due to Azure Maps/Street View/GPXZ cost), this feature only calls Esri's free public imagery service, so there's no cost reason to hold back a real end-to-end run once it's built.

---

## Before you start

Confirm you're on the `eagle-cove-batch-reports` branch/worktree (this plan builds on that branch's already-shipped code) and run `venv/bin/python3 -m pytest -q` to confirm the current baseline passes before making any changes.

```bash
git branch --show-current
venv/bin/python3 -m pytest -q
```
Expected: `eagle-cove-batch-reports`, and `230 passed` (this branch's baseline as of the last completed task).

---

### Task 1: `config.py` — World Imagery layer URL

**Files:**
- Modify: `config.py`

- [ ] **Step 1: Add the new setting**

Add after the existing `ROADS_LAYER_URL = os.environ.get(...)` block (end of file):

```python
WORLD_IMAGERY_LAYER_URL = os.environ.get(
    "WORLD_IMAGERY_LAYER_URL",
    "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer",
)
```

- [ ] **Step 2: Verify**

Run: `venv/bin/python3 -c "import config; print(config.WORLD_IMAGERY_LAYER_URL)"`
Expected: prints the URL, no traceback.

- [ ] **Step 3: Commit**

```bash
git add config.py
git commit -m "feat: add World Imagery layer URL config setting"
```

---

### Task 2: `geometry.bbox_with_padding`

**Files:**
- Modify: `geometry.py`
- Test: `tests/test_geometry.py`

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_geometry.py` (after the `find_nearest_feature_within` tests):

```python
def test_bbox_with_padding_expands_bbox_by_meters():
    square = _square_feature(1, 0.0, 0.0, 0.01)["geometry"]

    left, right, bottom, top = geometry.bbox_with_padding(square, pad_m=100)

    # 100m padding is roughly 0.0009 degrees of latitude — bbox must be strictly
    # larger than the tight geometry bounds (-0.01..0.01) on every side.
    assert left < -0.01
    assert right > 0.01
    assert bottom < -0.01
    assert top > 0.01


def test_bbox_with_padding_zero_padding_matches_tight_bounds():
    square = _square_feature(1, 0.0, 0.0, 0.01)["geometry"]

    left, right, bottom, top = geometry.bbox_with_padding(square, pad_m=0)

    assert left == pytest.approx(-0.01)
    assert right == pytest.approx(0.01)
    assert bottom == pytest.approx(-0.01)
    assert top == pytest.approx(0.01)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `venv/bin/python3 -m pytest tests/test_geometry.py -k bbox_with_padding -v`
Expected: FAIL with `AttributeError: module 'geometry' has no attribute 'bbox_with_padding'`

- [ ] **Step 3: Implement**

Add to `geometry.py`, after `buffer_polygon_m` (before `polygon_area_m2`):

```python
def bbox_with_padding(geometry_dict, pad_m):
    """Return (left, right, bottom, top) in degrees: the geometry's bbox padded by pad_m meters."""
    polygon = shape(geometry_dict)
    min_lon, min_lat, max_lon, max_lat = polygon.bounds
    center_lat = (min_lat + max_lat) / 2
    dlat = pad_m / METERS_PER_DEGREE_LAT
    dlon = pad_m / (METERS_PER_DEGREE_LAT * math.cos(math.radians(center_lat)))
    return (min_lon - dlon, max_lon + dlon, min_lat - dlat, max_lat + dlat)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `venv/bin/python3 -m pytest tests/test_geometry.py -k bbox_with_padding -v`
Expected: 2 passed

- [ ] **Step 5: Run the full geometry test file**

Run: `venv/bin/python3 -m pytest tests/test_geometry.py -v`
Expected: all pass

- [ ] **Step 6: Commit**

```bash
git add geometry.py tests/test_geometry.py
git commit -m "feat: add geometry.bbox_with_padding"
```

---

### Task 3: `arcgis_public.fetch_world_imagery_crop`

**Files:**
- Modify: `arcgis_public.py`
- Test: `tests/test_arcgis_public.py`

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_arcgis_public.py` (at the end of the file). This follows the existing image-fetch test pattern from `tests/test_mapping.py` (mock `response.headers`/`response.content`, not `response.json()`), not this file's own JSON-query pattern:

```python
@patch("arcgis_public.requests.get")
def test_fetch_world_imagery_crop_returns_image_bytes_on_success(mock_get):
    resp = MagicMock()
    resp.headers = {"Content-Type": "image/png"}
    resp.content = b"fake-png-bytes"
    mock_get.return_value = resp

    result = arcgis_public.fetch_world_imagery_crop(
        "https://example.com/MapServer", (-111.61, -111.59, 40.70, 40.71),
    )

    assert result == b"fake-png-bytes"


@patch("arcgis_public.requests.get")
def test_fetch_world_imagery_crop_raises_on_non_image_response(mock_get):
    resp = MagicMock()
    resp.headers = {"Content-Type": "application/json"}
    resp.text = '{"error": "bad bbox"}'
    mock_get.return_value = resp

    with pytest.raises(RuntimeError, match="bad bbox"):
        arcgis_public.fetch_world_imagery_crop(
            "https://example.com/MapServer", (-111.61, -111.59, 40.70, 40.71),
        )


@patch("arcgis_public.requests.get")
def test_fetch_world_imagery_crop_sends_correct_export_params(mock_get):
    resp = MagicMock()
    resp.headers = {"Content-Type": "image/png"}
    resp.content = b"fake-png-bytes"
    mock_get.return_value = resp

    arcgis_public.fetch_world_imagery_crop(
        "https://example.com/MapServer", (-111.61, -111.59, 40.70, 40.71), size=150,
    )

    args, kwargs = mock_get.call_args
    assert args[0] == "https://example.com/MapServer/export"
    params = kwargs["params"]
    assert params["bbox"] == "-111.61,40.7,-111.59,40.71"
    assert params["bboxSR"] == 4326
    assert params["imageSR"] == 4326
    assert params["size"] == "150,150"
    assert params["format"] == "png"
    assert params["f"] == "image"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `venv/bin/python3 -m pytest tests/test_arcgis_public.py -k world_imagery -v`
Expected: FAIL with `AttributeError: module 'arcgis_public' has no attribute 'fetch_world_imagery_crop'`

- [ ] **Step 3: Implement**

Add to `arcgis_public.py`, at the end of the file. Note this takes `layer_url` as an explicit parameter, matching every other function in this file — it does NOT import `config` directly (the caller passes `config.WORLD_IMAGERY_LAYER_URL`). `layer_url` comes first, matching the leading-`layer_url` convention every other function in this file already uses (including the structurally similar `fetch_line_features_in_bbox(layer_url, bbox, ...)`):

```python
def fetch_world_imagery_crop(layer_url, bbox, size=150):
    """Fetch a top-down aerial image crop for bbox=(left, right, bottom, top) in degrees
    (WGS84) from Esri's public World Imagery service. No API key required.
    Returns raw PNG bytes (this is the one function in this file that returns an
    image instead of parsed JSON feature data)."""
    left, right, bottom, top = bbox
    response = requests.get(
        f"{layer_url}/export",
        params={
            "bbox": f"{left},{bottom},{right},{top}",
            "bboxSR": 4326,
            "imageSR": 4326,
            "size": f"{size},{size}",
            "format": "png",
            "f": "image",
        },
    )
    content_type = response.headers.get("Content-Type", "")
    if not content_type.startswith("image/"):
        raise RuntimeError(f"Failed to fetch aerial imagery (status {response.status_code}): {response.text[:200]}")
    return response.content
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `venv/bin/python3 -m pytest tests/test_arcgis_public.py -k world_imagery -v`
Expected: 3 passed

- [ ] **Step 5: Run the full arcgis_public test file**

Run: `venv/bin/python3 -m pytest tests/test_arcgis_public.py -v`
Expected: all pass

- [ ] **Step 6: Commit**

```bash
git add arcgis_public.py tests/test_arcgis_public.py
git commit -m "feat: add arcgis_public.fetch_world_imagery_crop"
```

---

### Task 4: `templates/eagle_cove_summary.html`

**Files:**
- Create: `templates/eagle_cove_summary.html`

This is a fresh, self-contained template — this app has no shared base/layout template (`templates/index.html` is also fully self-contained with its own `<style>` block), so this one gets its own minimal styling. Unlike `templates/index.html`, this template does NOT call `get_flashed_messages()` or `url_for(...)` anywhere, so it can be rendered with just `app.app_context()` (no request context needed) — a deliberate simplification checked in Task 5.

- [ ] **Step 1: Create the template**

```html
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Eagle Cove Summary Sheet</title>
  <style>
    @page { size: landscape; margin: 0.5in; }
    body {
      font-family: -apple-system, "Segoe UI", Arial, sans-serif;
      color: #1a1a1a;
      margin: 0;
    }
    h1 {
      font-size: 1.3rem;
      margin: 0 0 1rem;
    }
    table {
      width: 100%;
      border-collapse: collapse;
      font-size: 0.8rem;
    }
    thead {
      display: table-header-group;
    }
    th, td {
      border: 0.5pt solid #ccc;
      padding: 0.35rem 0.5rem;
      text-align: left;
      vertical-align: middle;
    }
    th {
      background: #f2f2f2;
    }
    tr {
      break-inside: avoid;
    }
    .thumbnail {
      width: 100px;
      height: 100px;
      object-fit: cover;
      display: block;
    }
    .no-thumbnail {
      width: 100px;
      height: 100px;
      display: flex;
      align-items: center;
      justify-content: center;
      background: #f2f2f2;
      color: #888;
      font-size: 0.7rem;
      text-align: center;
    }
  </style>
</head>
<body>
  <h1>Eagle Cove Property Summary</h1>
  <table>
    <thead>
      <tr>
        <th>Address</th>
        <th>Building ID</th>
        <th>Parcel ID</th>
        <th>Status</th>
        <th>Assessor</th>
        <th>Assessment Date</th>
        <th>Risk Rating</th>
        <th>Site</th>
      </tr>
    </thead>
    <tbody>
      {% for row in rows %}
        <tr>
          <td>{{ row.address }}</td>
          <td>{{ row.building_id }}</td>
          <td>{{ row.parcel_id }}</td>
          <td>{{ row.status or "—" }}</td>
          <td>{{ row.assessor or "—" }}</td>
          <td>{{ row.assess_date or "—" }}</td>
          <td>{{ row.risk_rate or "—" }}</td>
          <td>
            {% if row.thumbnail_data_uri %}
              <img class="thumbnail" src="{{ row.thumbnail_data_uri }}" alt="Aerial view of {{ row.building_id }}">
            {% else %}
              <div class="no-thumbnail">No footprint</div>
            {% endif %}
          </td>
        </tr>
      {% endfor %}
    </tbody>
  </table>
</body>
</html>
```

- [ ] **Step 2: Commit**

```bash
git add templates/eagle_cove_summary.html
git commit -m "feat: add eagle_cove_summary.html template"
```

---

### Task 5: `scripts/generate_eagle_cove_summary.py`

**Files:**
- Create: `scripts/generate_eagle_cove_summary.py`
- Test: `tests/test_generate_eagle_cove_summary.py`

- [ ] **Step 1: Write the failing tests**

Create `tests/test_generate_eagle_cove_summary.py`:

```python
import base64
from unittest.mock import MagicMock, patch

import pytest

import scripts.generate_eagle_cove_summary as summary


def _ha_feature(building_id, parcel_id, address="PARK CITY | 2691 EAGLE COVE DR",
                 status=None, assessor=None, assess_date=None, risk_rate=None,
                 lat=40.682, lon=-111.502):
    return {
        "attributes": {
            "BuildingID": building_id, "ParcelID": parcel_id, "UTAddPtID": address,
            "Status": status, "assessor": assessor, "assess_date": assess_date,
            "risk_rate": risk_rate,
        },
        "geometry": {"x": lon, "y": lat},
    }


@patch("scripts.generate_eagle_cove_summary.arcgis_public")
@patch("scripts.generate_eagle_cove_summary.geometry")
@patch("scripts.generate_eagle_cove_summary.arcgis_client")
def test_generates_one_row_per_property_sorted_by_address(mock_client, mock_geometry, mock_arcgis_public, tmp_path):
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {
        "features": [
            _ha_feature("2-1", "CEM-II-109-1AM", address="PARK CITY | 2688 EAGLE COVE DR"),
            _ha_feature("2-23", "CEM-II-71-1AM", address="PARK CITY | 2691 EAGLE COVE DR"),
        ],
    }
    parcel = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    building = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_feature_by_property.return_value = parcel
    mock_geometry.find_nearest_feature_within.return_value = building
    mock_geometry.bbox_with_padding.return_value = (-111.6, -111.59, 40.7, 40.71)
    mock_arcgis_public.fetch_world_imagery_crop.return_value = b"fake-png-bytes"

    output_path = str(tmp_path / "summary.html")
    summary.generate_summary(output_path=output_path)

    html = open(output_path).read()
    first_idx = html.index("2688 EAGLE COVE DR")
    second_idx = html.index("2691 EAGLE COVE DR")
    assert first_idx < second_idx  # sorted by address
    assert "2-1" in html and "2-23" in html
    expected_data_uri = "data:image/png;base64," + base64.b64encode(b"fake-png-bytes").decode("ascii")
    assert expected_data_uri in html


@patch("scripts.generate_eagle_cove_summary.arcgis_public")
@patch("scripts.generate_eagle_cove_summary.geometry")
@patch("scripts.generate_eagle_cove_summary.arcgis_client")
def test_property_with_no_resolvable_parcel_still_gets_a_row(mock_client, mock_geometry, mock_arcgis_public, tmp_path):
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {
        "features": [_ha_feature("1-1", " ", address="PARK CITY | 2769 GALLIVAN LOOP")],
    }
    mock_geometry.find_feature_by_property.return_value = None
    mock_geometry.find_containing_feature.return_value = None

    output_path = str(tmp_path / "summary.html")
    summary.generate_summary(output_path=output_path)

    html = open(output_path).read()
    assert "2769 GALLIVAN LOOP" in html
    assert "1-1" in html
    assert "No footprint" in html
    mock_arcgis_public.fetch_world_imagery_crop.assert_not_called()


@patch("scripts.generate_eagle_cove_summary.arcgis_public")
@patch("scripts.generate_eagle_cove_summary.geometry")
@patch("scripts.generate_eagle_cove_summary.arcgis_client")
def test_image_fetch_failure_degrades_to_placeholder_not_crash(mock_client, mock_geometry, mock_arcgis_public, tmp_path):
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {
        "features": [_ha_feature("2-23", "CEM-II-71-1AM")],
    }
    parcel = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    building = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_feature_by_property.return_value = parcel
    mock_geometry.find_nearest_feature_within.return_value = building
    mock_geometry.bbox_with_padding.return_value = (-111.6, -111.59, 40.7, 40.71)
    mock_arcgis_public.fetch_world_imagery_crop.side_effect = RuntimeError("imagery service down")

    output_path = str(tmp_path / "summary.html")
    summary.generate_summary(output_path=output_path)

    html = open(output_path).read()
    assert "2-23" in html
    assert "No footprint" in html


@patch("scripts.generate_eagle_cove_summary.arcgis_public")
@patch("scripts.generate_eagle_cove_summary.geometry")
@patch("scripts.generate_eagle_cove_summary.arcgis_client")
def test_bbox_padded_around_building_footprint_not_parcel(mock_client, mock_geometry, mock_arcgis_public, tmp_path):
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {"features": [_ha_feature("2-23", "CEM-II-71-1AM")]}
    parcel = {"geometry": {"type": "Polygon", "coordinates": [[[9, 9]]]}}
    building = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_feature_by_property.return_value = parcel
    mock_geometry.find_nearest_feature_within.return_value = building
    mock_geometry.bbox_with_padding.return_value = (-111.6, -111.59, 40.7, 40.71)
    mock_arcgis_public.fetch_world_imagery_crop.return_value = b"fake-png-bytes"

    output_path = str(tmp_path / "summary.html")
    summary.generate_summary(output_path=output_path)

    mock_geometry.bbox_with_padding.assert_called_once_with(building["geometry"], pad_m=5)


@patch("scripts.generate_eagle_cove_summary.arcgis_public")
@patch("scripts.generate_eagle_cove_summary.geometry")
@patch("scripts.generate_eagle_cove_summary.arcgis_client")
def test_exception_during_resolution_degrades_to_placeholder_not_crash(mock_client, mock_geometry, mock_arcgis_public, tmp_path):
    # A raised exception (malformed geometry, file error, etc.) must degrade this one
    # row to "No footprint", not abort the whole run and produce zero output.
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {
        "features": [_ha_feature("2-23", "CEM-II-71-1AM", address="PARK CITY | 2691 EAGLE COVE DR")],
    }
    mock_geometry.find_feature_by_property.side_effect = RuntimeError("malformed geometry")

    output_path = str(tmp_path / "summary.html")
    summary.generate_summary(output_path=output_path)

    html = open(output_path).read()
    assert "2691 EAGLE COVE DR" in html
    assert "2-23" in html
    assert "No footprint" in html


@patch("scripts.generate_eagle_cove_summary.arcgis_public")
@patch("scripts.generate_eagle_cove_summary.geometry")
@patch("scripts.generate_eagle_cove_summary.arcgis_client")
def test_parcel_fallback_to_point_in_polygon_succeeds(mock_client, mock_geometry, mock_arcgis_public, tmp_path):
    # Exact ParcelID match fails; point-in-polygon fallback succeeds — the fallback's
    # result must be the one actually used (not silently dropped).
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {"features": [_ha_feature("2-23", "CEM-II-71-1AM")]}
    fallback_parcel = {"geometry": {"type": "Polygon", "coordinates": [[[9, 9]]]}}
    building = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_feature_by_property.return_value = None
    mock_geometry.find_containing_feature.return_value = fallback_parcel
    mock_geometry.find_nearest_feature_within.return_value = building
    mock_geometry.bbox_with_padding.return_value = (-111.6, -111.59, 40.7, 40.71)
    mock_arcgis_public.fetch_world_imagery_crop.return_value = b"fake-png-bytes"

    output_path = str(tmp_path / "summary.html")
    summary.generate_summary(output_path=output_path)

    html = open(output_path).read()
    assert "No footprint" not in html
    expected_data_uri = "data:image/png;base64," + base64.b64encode(b"fake-png-bytes").decode("ascii")
    assert expected_data_uri in html
    mock_geometry.find_nearest_feature_within.assert_called_once_with(
        fallback_parcel["geometry"], 40.682, -111.502, config.EAGLE_COVE_FOOTPRINTS_GEOJSON_PATH
    )


@patch("scripts.generate_eagle_cove_summary.arcgis_public")
@patch("scripts.generate_eagle_cove_summary.geometry")
@patch("scripts.generate_eagle_cove_summary.arcgis_client")
def test_building_fails_entirely_still_gets_a_row(mock_client, mock_geometry, mock_arcgis_public, tmp_path):
    # Parcel resolves fine, but neither building lookup finds anything — still a row,
    # with a placeholder instead of a thumbnail.
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {
        "features": [_ha_feature("2-23", "CEM-II-71-1AM", address="PARK CITY | 2691 EAGLE COVE DR")],
    }
    parcel = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_feature_by_property.return_value = parcel
    mock_geometry.find_nearest_feature_within.return_value = None
    mock_geometry.find_largest_feature_within.return_value = None

    output_path = str(tmp_path / "summary.html")
    summary.generate_summary(output_path=output_path)

    html = open(output_path).read()
    assert "2691 EAGLE COVE DR" in html
    assert "No footprint" in html
    mock_arcgis_public.fetch_world_imagery_crop.assert_not_called()


@patch("scripts.generate_eagle_cove_summary.arcgis_public")
@patch("scripts.generate_eagle_cove_summary.geometry")
@patch("scripts.generate_eagle_cove_summary.arcgis_client")
def test_building_fallback_to_largest_in_parcel_succeeds(mock_client, mock_geometry, mock_arcgis_public, tmp_path):
    # Nearest-to-point building lookup fails; largest-in-parcel fallback succeeds — the
    # fallback's result must be the one actually used to produce a thumbnail.
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {"features": [_ha_feature("2-23", "CEM-II-71-1AM")]}
    parcel = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    fallback_building = {"geometry": {"type": "Polygon", "coordinates": [[[7, 7]]]}}
    mock_geometry.find_feature_by_property.return_value = parcel
    mock_geometry.find_nearest_feature_within.return_value = None
    mock_geometry.find_largest_feature_within.return_value = fallback_building
    mock_geometry.bbox_with_padding.return_value = (-111.6, -111.59, 40.7, 40.71)
    mock_arcgis_public.fetch_world_imagery_crop.return_value = b"fake-png-bytes"

    output_path = str(tmp_path / "summary.html")
    summary.generate_summary(output_path=output_path)

    html = open(output_path).read()
    assert "No footprint" not in html
    expected_data_uri = "data:image/png;base64," + base64.b64encode(b"fake-png-bytes").decode("ascii")
    assert expected_data_uri in html
    mock_geometry.bbox_with_padding.assert_called_once_with(fallback_building["geometry"], pad_m=5)


@patch("scripts.generate_eagle_cove_summary.arcgis_public")
@patch("scripts.generate_eagle_cove_summary.geometry")
@patch("scripts.generate_eagle_cove_summary.arcgis_client")
def test_null_geometry_on_one_property_does_not_abort_the_whole_run(mock_client, mock_geometry, mock_arcgis_public, tmp_path):
    # A record with missing/null geometry (which ArcGIS can return) must degrade to a
    # placeholder row like any other resolution failure -- not crash before any output
    # is written, taking every other property down with it.
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {
        "features": [
            _ha_feature("1-99", "SOME-PARCEL", address="PARK CITY | 1 BROKEN GEOMETRY LN"),
            _ha_feature("2-23", "CEM-II-71-1AM", address="PARK CITY | 2691 EAGLE COVE DR"),
        ],
    }
    mock_client.fetch_all_features.return_value["features"][0]["geometry"] = None
    parcel = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    building = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_feature_by_property.return_value = parcel
    mock_geometry.find_nearest_feature_within.return_value = building
    mock_geometry.bbox_with_padding.return_value = (-111.6, -111.59, 40.7, 40.71)
    mock_arcgis_public.fetch_world_imagery_crop.return_value = b"fake-png-bytes"

    output_path = str(tmp_path / "summary.html")
    summary.generate_summary(output_path=output_path)

    html = open(output_path).read()
    assert "1-99" in html
    assert "1 BROKEN GEOMETRY LN" in html
    assert "2-23" in html
    assert "2691 EAGLE COVE DR" in html
```

Note: `test_parcel_fallback_to_point_in_polygon_succeeds` needs `import config` and `import base64` at the top of the test file alongside the existing imports (`base64` is already imported for the earlier test; add `import config` for the `config.EAGLE_COVE_FOOTPRINTS_GEOJSON_PATH` reference).

- [ ] **Step 2: Run tests to verify they fail**

Run: `venv/bin/python3 -m pytest tests/test_generate_eagle_cove_summary.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'scripts.generate_eagle_cove_summary'`

- [ ] **Step 3: Implement `scripts/generate_eagle_cove_summary.py`**

```python
import base64
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import arcgis_client
import arcgis_public
import config
import geometry
from app import app

FOOTPRINT_PAD_M = 5
THUMBNAIL_SIZE = 150


def _build_row(feature):
    attrs = feature.get("attributes") or {}
    ut_add_pt_id = attrs.get("UTAddPtID") or ""
    address = ut_add_pt_id.split("|", 1)[1].strip() if "|" in ut_add_pt_id else ut_add_pt_id.strip()

    row = {
        "address": address,
        "building_id": attrs.get("BuildingID"),
        "parcel_id": attrs.get("ParcelID"),
        "status": attrs.get("Status"),
        "assessor": attrs.get("assessor"),
        "assess_date": attrs.get("assess_date"),
        "risk_rate": attrs.get("risk_rate"),
        "thumbnail_data_uri": None,
    }

    # Every property must appear as a row, always — even if geometry is missing/null, or
    # parcel/building resolution itself raises (a malformed geometry, a missing key, a
    # file error), not just when a lookup cleanly returns None. `row` is already fully
    # built from attrs above (using .get() throughout, never a bare subscript), so
    # wrapping everything else in one try guarantees this function never raises.
    try:
        lat, lon = feature["geometry"]["y"], feature["geometry"]["x"]

        parcel = geometry.find_feature_by_property(config.PARCELS_GEOJSON_PATH, "PARCEL_ID", attrs.get("ParcelID"))
        if parcel is None:
            parcel = geometry.find_containing_feature(lat, lon, config.PARCELS_GEOJSON_PATH)
        if parcel is None:
            return row

        building = geometry.find_nearest_feature_within(
            parcel["geometry"], lat, lon, config.EAGLE_COVE_FOOTPRINTS_GEOJSON_PATH
        )
        if building is None:
            building = geometry.find_largest_feature_within(
                parcel["geometry"], config.EAGLE_COVE_FOOTPRINTS_GEOJSON_PATH
            )
        if building is None:
            return row

        bbox = geometry.bbox_with_padding(building["geometry"], pad_m=FOOTPRINT_PAD_M)
        image_bytes = arcgis_public.fetch_world_imagery_crop(
            config.WORLD_IMAGERY_LAYER_URL, bbox, size=THUMBNAIL_SIZE
        )
        row["thumbnail_data_uri"] = "data:image/png;base64," + base64.b64encode(image_bytes).decode("ascii")
    except Exception as exc:
        print(f"BuildingID {row['building_id']}: footprint/imagery resolution failed: {exc}")

    return row


def generate_summary(output_path="export/eagle_cove_summary.html"):
    token = arcgis_client.get_access_token(config.WILDWOODRISK_CLIENT_ID, config.WILDWOODRISK_CLIENT_SECRET)
    result = arcgis_client.fetch_all_features(token, config.EAGLE_COVE_HA_LAYER_URL, where="1=1")
    features = result["features"]

    rows = []
    for i, feature in enumerate(features, 1):
        row = _build_row(feature)
        rows.append(row)
        status = "with thumbnail" if row["thumbnail_data_uri"] else "no thumbnail"
        print(f"[{i}/{len(features)}] BuildingID {row['building_id']} ({status})")

    rows.sort(key=lambda r: r["address"])

    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    with app.app_context():
        from flask import render_template
        html = render_template("eagle_cove_summary.html", rows=rows)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html)

    print(f"\nWrote {len(rows)} rows to {output_path}")


def main():
    generate_summary()


if __name__ == "__main__":
    main()
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `venv/bin/python3 -m pytest tests/test_generate_eagle_cove_summary.py -v`
Expected: 9 passed

- [ ] **Step 5: Run the full suite**

Run: `venv/bin/python3 -m pytest -q`
Expected: all pass (230 [prior plan's baseline] + 2 geometry + 3 arcgis_public + 0 template + 9 summary-script = 244)

- [ ] **Step 6: Commit**

```bash
git add scripts/generate_eagle_cove_summary.py tests/test_generate_eagle_cove_summary.py
git commit -m "feat: add scripts/generate_eagle_cove_summary.py"
```

---

### Task 6: Real end-to-end verification (safe — zero paid-API cost)

Unlike the batch property-report script, this feature only calls Esri's free public imagery service — there's no cost reason to hold back a full real run.

**Files:** none (verification only)

- [ ] **Step 1: Run it for real against all 55 live records**

```bash
venv/bin/python3 scripts/generate_eagle_cove_summary.py
```
Expected: a progress line per property, ending in `Wrote 55 rows to export/eagle_cove_summary.html`.

- [ ] **Step 2: Open the result and inspect it**

Open `export/eagle_cove_summary.html` in a browser. Confirm: 55 rows, sorted by address; most rows show a real aerial thumbnail of a building; the one known data-gap property (BuildingID `1-1`, blank `ParcelID`, from the batch-report plan's Task 11 verification) shows "No footprint" rather than breaking the page or being silently dropped.

- [ ] **Step 3: Report back**

Note any properties beyond the known `1-1` gap that show "No footprint," and whether the aerial crops look reasonably centered on each building (a few degrees of sloppy centering is fine; if crops look systematically offset, that's a real bug to investigate before calling this done).
