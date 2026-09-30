# Eagle Cove Batch Property Reports Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Generate a standalone HTML property report for each of the 55 `BuildingID`s in the `wildwoodrisk` org's `EagleMountainsHA` ArcGIS layer, without touching the existing single-property demo app's behavior.

**Architecture:** Extract the pure report-building logic (assessment scoring/labels, WUI/fire-station/slope/historical-fire lookups, image rendering) out of `app.py`'s Flask routes into a new `report_builder.py` module that has no Flask dependency. `app.py` re-exports and calls into it unchanged (verified via the full existing test suite passing with zero test edits). A new standalone CLI script, `scripts/generate_eagle_cove_reports.py`, imports the same module to loop over all 55 records.

**Tech Stack:** Python 3, Flask, Shapely/pyproj (existing `geometry.py`), `requests` (existing `arcgis_client.py`), pytest + `unittest.mock`.

Full design rationale: `docs/superpowers/specs/2026-09-29-eagle-cove-batch-reports-design.md`.

---

## Before you start

Confirm you're on the `wildfire` repo with a clean working tree (`git status`) and that `.env` already contains `WILDWOODRISK_CLIENT_ID`/`WILDWOODRISK_CLIENT_SECRET` (added in an earlier session). Run `pytest` once up front and confirm the full suite passes before making any changes — this is your baseline.

```bash
pytest -q
```
Expected: all tests pass (this is the pre-refactor baseline you'll diff against after every task).

---

### Task 1: Config additions

**Files:**
- Modify: `config.py`

- [ ] **Step 1: Add the new optional settings**

Open `config.py` and add these lines after the existing `ROADS_LAYER_URL = os.environ.get(...)` block (end of file):

```python
WILDWOODRISK_CLIENT_ID = os.environ.get("WILDWOODRISK_CLIENT_ID")
WILDWOODRISK_CLIENT_SECRET = os.environ.get("WILDWOODRISK_CLIENT_SECRET")
EAGLE_COVE_HA_LAYER_URL = os.environ.get(
    "EAGLE_COVE_HA_LAYER_URL",
    "https://services3.arcgis.com/Bn78EB0yY7n555O9/arcgis/rest/services/EagleMountainsHA/FeatureServer/3",
)
EAGLE_COVE_FOOTPRINTS_GEOJSON_PATH = os.environ.get(
    "EAGLE_COVE_FOOTPRINTS_GEOJSON_PATH", "data/building_footprints_eagle_cove.geojson"
)
```

These use `.get()` (not `[...]`), so any environment without `WILDWOODRISK_CLIENT_ID`/`SECRET` set still starts `app.py` fine — those two just come back `None`.

- [ ] **Step 2: Verify config still imports cleanly**

Run: `python3 -c "import config; print(config.EAGLE_COVE_HA_LAYER_URL)"`
Expected: prints the layer URL, no traceback.

- [ ] **Step 3: Commit**

```bash
git add config.py
git commit -m "feat: add wildwoodrisk/Eagle Cove config settings"
```

---

### Task 2: Regenerate the Eagle Cove building footprints extract

**Files:**
- Create: `data/building_footprints_eagle_cove.geojson` (generated, not hand-written)

- [ ] **Step 1: Run the existing filter script against the Eagle Cove Dr cluster**

```bash
python3 scripts/filter_building_footprints.py data/Utah.geojson data/building_footprints_eagle_cove.geojson --lat 40.68411 --lon -111.4993 --radius-deg 0.006
```
Expected output: `Wrote 154 features to data/building_footprints_eagle_cove.geojson` (this was verified during design).

- [ ] **Step 2: Verify the file is valid GeoJSON with the expected feature count**

```bash
python3 -c "
import json
data = json.load(open('data/building_footprints_eagle_cove.geojson'))
assert data['type'] == 'FeatureCollection'
print('feature count:', len(data['features']))
"
```
Expected: `feature count: 154`

- [ ] **Step 3: Commit**

```bash
git add data/building_footprints_eagle_cove.geojson
git commit -m "data: add Eagle Cove building footprints extract"
```

---

### Task 3: `geometry.find_feature_by_property`

**Files:**
- Modify: `geometry.py`
- Test: `tests/test_geometry.py`

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_geometry.py` (after the `find_largest_feature_within` tests, i.e. after the block ending at line 105):

```python
def test_find_feature_by_property_returns_match(tmp_path):
    features = [
        _square_feature(1, 0.0, 0.0, 0.01),
        _square_feature(2, 5.0, 5.0, 0.01),
    ]
    features[0]["properties"]["PARCEL_ID"] = "AAA-1"
    features[1]["properties"]["PARCEL_ID"] = "BBB-2"
    path = _write_geojson(tmp_path, features)

    result = geometry.find_feature_by_property(path, "PARCEL_ID", "BBB-2")

    assert result is not None
    assert result["properties"]["OBJECTID"] == 2


def test_find_feature_by_property_returns_none_when_no_match(tmp_path):
    features = [_square_feature(1, 0.0, 0.0, 0.01)]
    features[0]["properties"]["PARCEL_ID"] = "AAA-1"
    path = _write_geojson(tmp_path, features)

    result = geometry.find_feature_by_property(path, "PARCEL_ID", "ZZZ-9")

    assert result is None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_geometry.py -k find_feature_by_property -v`
Expected: FAIL with `AttributeError: module 'geometry' has no attribute 'find_feature_by_property'`

- [ ] **Step 3: Implement**

Add to `geometry.py`, after `find_containing_feature` (after line 36):

```python
def find_feature_by_property(geojson_path, property_name, value):
    for feature in _load_features(geojson_path):
        if feature["properties"].get(property_name) == value:
            return feature
    return None
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_geometry.py -k find_feature_by_property -v`
Expected: 2 passed

- [ ] **Step 5: Commit**

```bash
git add geometry.py tests/test_geometry.py
git commit -m "feat: add geometry.find_feature_by_property"
```

---

### Task 4: `geometry.find_nearest_feature_within`

**Files:**
- Modify: `geometry.py`
- Test: `tests/test_geometry.py`

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_geometry.py` (after the tests from Task 3):

```python
def test_find_nearest_feature_within_picks_closest_of_two_intersecting(tmp_path):
    parcel = _square_feature(1, 0.0, 0.0, 0.02)["geometry"]
    near_building = _square_feature(2, 0.005, 0.005, 0.001)
    far_building = _square_feature(3, 0.015, 0.015, 0.001)
    path = _write_geojson(tmp_path, [near_building, far_building])

    result = geometry.find_nearest_feature_within(parcel, lat=0.005, lon=0.005, geojson_path=path)

    assert result["properties"]["OBJECTID"] == 2


def test_find_nearest_feature_within_returns_none_when_nothing_intersects(tmp_path):
    parcel = _square_feature(1, 0.0, 0.0, 0.01)["geometry"]
    outside_building = _square_feature(2, 5.0, 5.0, 0.01)
    path = _write_geojson(tmp_path, [outside_building])

    result = geometry.find_nearest_feature_within(parcel, lat=0.0, lon=0.0, geojson_path=path)

    assert result is None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_geometry.py -k find_nearest_feature_within -v`
Expected: FAIL with `AttributeError: module 'geometry' has no attribute 'find_nearest_feature_within'`

- [ ] **Step 3: Implement**

Add to `geometry.py`, after `find_largest_feature_within` (after line 72):

```python
def find_nearest_feature_within(parcel_geometry_dict, lat, lon, geojson_path):
    """Among features in geojson_path that intersect parcel_geometry_dict, return
    the one closest to (lat, lon). Returns None if none intersect."""
    parcel_polygon = shape(parcel_geometry_dict)
    point = Point(lon, lat)
    best_feature = None
    best_distance = None

    for feature in _load_features(geojson_path):
        candidate = shape(feature["geometry"])
        if not parcel_polygon.intersects(candidate):
            continue
        nearest = nearest_points(candidate, point)[0]
        _, _, distance_m = _GEOD.inv(lon, lat, nearest.x, nearest.y)
        if best_distance is None or distance_m < best_distance:
            best_distance = distance_m
            best_feature = feature

    return best_feature
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_geometry.py -k find_nearest_feature_within -v`
Expected: 2 passed

- [ ] **Step 5: Run the full geometry test file to make sure nothing else broke**

Run: `pytest tests/test_geometry.py -v`
Expected: all pass

- [ ] **Step 6: Commit**

```bash
git add geometry.py tests/test_geometry.py
git commit -m "feat: add geometry.find_nearest_feature_within"
```

---

### Task 5: Extract pure report-view builders into `report_builder.py`

This moves constants and pure functions out of `app.py` verbatim (no logic changes) into a new module, then re-exports them back into `app.py` so **no existing test needs to change**. This is a deliberate, load-bearing re-export (not a compatibility shim for dead code) — `app.py`'s own internal calls and ~46 existing test assertions in `tests/test_app.py` keep reaching these names through `app_module.X` exactly as before.

**Files:**
- Create: `report_builder.py`
- Modify: `app.py:1-358` (remove the moved definitions, add the re-export import)
- Test: existing `tests/test_app.py` and `tests/test_geometry.py` must pass unchanged (no test file edits in this task)

- [ ] **Step 1: Create `report_builder.py` with the moved constants and functions**

Create `report_builder.py` with this exact content (this is `app.py` lines 51-357 and 456-524, moved verbatim — same names, same bodies):

```python
from datetime import datetime, timezone

METERS_PER_MILE = 1609.344
FEET_PER_METER = 3.28084
ZONE_DISTANCES_FT = [100, 30, 5]  # outermost to innermost, matches mapping.ZONE_COLORS order
ELEVATION_IMAGE_WIDTH_MILES = 1.0
HISTORICAL_FIRE_SEARCH_RADIUS_MI = 5
MAX_HISTORICAL_FIRES_SHOWN = 10

REPORT_ASSETS_DIR = "static/report_assets"
REPORT_ASSET_FILENAMES = [
    "circle_logo.png",
    "wildwood_logo.png",
    "zones_diagram.png",
    "wildfire_ignition_infographic.png",
    "home_hardening_checklist.png",
]

ASSESSMENT_GROUPS = [
    ("Site and Access", "SITE AND ACCESS", "score_acc", ["ac_encroach", "ac_overhang", "ac_address"]),
    ("Structural Hardening and Ember Resistance", "STRUCTURAL HARDENING AND EMBER RESISTANCE", "score_str", ["st_gutters", "st_roofgood", "st_valleys", "st_garagegap", "st_wallstore", "st_cushions", "st_leafhome", "st_openings"]),
    ("Zone 1", "ZONE 1 (0-5 ft) Immediate Ignition Zone", "score_z1", ["z1_mulch", "z1_comb_veg", "z1_firewood", "z1_meter_comb", "z1_fence_att", "z1_underdeck"]),
    ("Zone 2", "ZONE 2 (5-30 ft) Intermediate Ignition Zone", "score_z2", ["z2_denseveg", "z2_ladder", "z2_crowns", "z2_eavesveg", "z2_firewood", "z2_deadtrees"]),
    ("Zone 3", "ZONE 3 (30-100 ft) Extended Zone", "score_z3", ["z3_contveg", "z3_deadwoody", "z3_stressed"]),
]
TEXT_FIELDS = {"UTAddPtID", "ParcelID", "assessor", "assess_date", "comments"}
SCORE_COMPONENT_FIELDS = ["score_z1", "score_z2", "score_z3", "score_str", "score_acc"]

SEVERITY_SCALE_FIELDS = {
    "ac_overhang",
    "z1_mulch", "z1_comb_veg", "z1_firewood", "z1_meter_comb", "z1_fence_att", "z1_underdeck",
    "z2_denseveg", "z2_ladder", "z2_crowns", "z2_eavesveg", "z2_firewood", "z2_deadtrees",
    "z3_contveg", "z3_deadwoody", "z3_stressed",
}
SEVERITY_WORDS = {1: "Low", 2: "Moderate", 3: "High"}


def _item_condition_label(field, value, severity_scale_fields=SEVERITY_SCALE_FIELDS):
    if value is None or value <= 0:
        return "N"
    if field in severity_scale_fields:
        return f"Y {SEVERITY_WORDS.get(value, 'High')}"
    return "Y"


_BINARY_RUBRIC = [
    {"lead": "Yes", "text": "(condition present) = 1 point"},
    {"lead": "No", "text": "(condition not present) = 0 points"},
]

_SEVERITY_RUBRIC = [
    {"lead": "No", "text": "(condition is not present) = 0 points"},
    {"lead": "Yes", "text": "(condition is present)"},
    {"lead": "1 point (Low):", "text": "contributes to risk but typically secondary"},
    {"lead": "2 points (Moderate):", "text": "increases exposure but usually needs compounding factors"},
    {"lead": "3 points (High severity):", "text": "common ignition pathways, direct ember/flame vulnerability close to structure."},
]

_SLOPE_BAND_RUBRIC = [
    {"lead": "Slope", "text": ""},
    {"lead": "Less than 10°", "text": "= 0 points"},
    {"lead": "10°-20°", "text": "= 1 point"},
    {"lead": "20°-30°", "text": "= 2 points"},
    {"lead": "Greater than 30°", "text": "= 3 points"},
]

SCORING_RUBRIC = {
    "Site and Access": _SLOPE_BAND_RUBRIC + _BINARY_RUBRIC,
    "Structural Hardening and Ember Resistance": _BINARY_RUBRIC,
    "Zone 1": _SEVERITY_RUBRIC,
    "Zone 2": _SEVERITY_RUBRIC,
    "Zone 3": _SEVERITY_RUBRIC,
}

ATTRIBUTE_LABELS = {
    # Identification
    "OBJECTID": "Object ID",
    "UTAddPtID": "Address",
    "ParcelID": "Parcel ID",
    "assessor": "Assessor",
    "assess_date": "Assessment Date",
    "comments": "Comments",

    # Scores
    "risk_rate": "Overall Ignition Vulnerability Rating",
    "score_z1": "Zone 1",
    "score_z2": "Zone 2",
    "score_z3": "Zone 3",
    "score_str": "Structural Hardening and Ember Resistance",
    "score_acc": "Site and Access",
    "score_tot": "Total Score",
    "auto_high": "Automatic High-Risk Flag",

    # Zone 1 · 0–5 ft (Immediate Ignition Zone)
    "z1_mulch": "Bark mulch or other combustible ground cover present",
    "z1_comb_veg": "Combustible landscaping vegetation present",
    "z1_firewood": "Firewood storage present",
    "z1_meter_comb": "Combustible material adjacent to natural gas service meter",
    "z1_fence_att": "Combustible fencing attached directly to structure",
    "z1_underdeck": "Combustible material stored on or beneath deck or stairs",

    # Zone 2 · 5–30 ft (Intermediate Ignition Zone)
    "z2_denseveg": "Landscape vegetation dense and continuous",
    "z2_ladder": "Significant ladder fuels present (shrubs beneath tree canopies)",
    "z2_crowns": "Tree crowns lack adequate horizontal spacing",
    "z2_eavesveg": "Shrubs or tall grass located beneath eaves or windows",
    "z2_firewood": "Firewood storage 5 - 30 feet of home",
    "z2_deadtrees": "Standing dead or visibly declining trees present",

    # Zone 3 · 30–100 ft (Extended Zone)
    "z3_contveg": "Continuous vegetation without openings present",
    "z3_deadwoody": "Heavy dead or woody material present",
    "z3_stressed": "Standing dead or visibly declining trees present",

    # Structural Hardening and Ember Resistance
    "st_gutters": "Gutters contain combustible debris",
    "st_roofgood": "Roof materials or condition contribute to elevated ignition vulnerability",
    "st_valleys": "Roof valleys contain leaf and needle litter",
    "st_garagegap": "Garage door gaps visible along sides and bottom",
    "st_wallstore": "Combustible material stored against exterior walls",
    "st_cushions": "Patio furniture cushions stored adjacent to structure",
    "st_leafhome": "Leaves/needles against home, under stairs, or beneath deck",
    "st_openings": "Unsealed openings or gaps are present at the foundation or siding",

    # Site and Access
    "ac_encroach": "Driveway access width is compromised by vegetation encroachment.",
    "ac_overhang": "Slope",
    "ac_address": "Nearest fire hydrant is not clearly visible.",
}

FIELD_RECOMMENDATIONS = {
    "ac_encroach": "Clear vegetation encroaching on the driveway to restore full access width for emergency vehicles.",
    "ac_overhang": "Where slope increases fire behavior potential, extend defensible space distances and prioritize fuels reduction on the downslope side of the structure.",
    "ac_address": "Ensure the nearest fire hydrant is clearly marked and visible from the street for responding fire crews.",

    "st_gutters": "Clear leaves and needles from gutters and maintain them regularly to reduce ember ignition potential.",
    "st_roofgood": "Upgrade to a Class A fire-rated roofing material and repair any damaged roofing to reduce ember ignition potential.",
    "st_valleys": "Clear leaf and needle litter from roof valleys and maintain them regularly.",
    "st_garagegap": "Seal gaps along the sides and bottom of the garage door to prevent ember intrusion.",
    "st_wallstore": "Relocate combustible materials away from exterior walls to eliminate direct flame contact points.",
    "st_cushions": "Store patio furniture cushions and other combustible items away from the structure, especially during fire season.",
    "st_leafhome": "Remove leaves and needles accumulated against the home, under stairs, or beneath the deck.",
    "st_openings": "Seal unsealed openings and gaps at the foundation and siding with 1/8-inch metal mesh or appropriate sealant to prevent ember intrusion.",

    "z1_mulch": "Replace combustible mulch in the first 0–5 feet with noncombustible ground cover such as gravel, rock, or hardscape.",
    "z1_comb_veg": "Remove or relocate flammable landscaping vegetation and replace with noncombustible ground cover or low growing, well spaced plants.",
    "z1_firewood": "Relocate firewood storage at least 30 feet from the structure.",
    "z1_meter_comb": "Clear combustible material from around the natural gas service meter.",
    "z1_fence_att": "Replace the section of combustible fencing attached to the structure with a noncombustible material or add a metal transition segment.",
    "z1_underdeck": "Remove combustible material stored on or beneath the deck or stairs.",

    "z2_denseveg": "Reduce continuous vegetation by creating separation breaks and reducing shrub density and continuity.",
    "z2_ladder": "Remove or thin shrubs beneath tree canopies and limb lower branches as needed to increase vertical clearance between surface vegetation and tree crowns.",
    "z2_crowns": "Thin trees to increase crown spacing and reduce canopy continuity.",
    "z2_eavesveg": "Remove shrubs/tall grass beneath eaves and windows; keep vegetation below window height and away from walls.",
    "z2_firewood": "Relocate firewood storage outside the 5–30 foot zone or at least 30 feet from the structure.",
    "z2_deadtrees": "Remove standing dead or visibly declining trees, while considering wildlife habitat where appropriate.",

    "z3_contveg": "Create openings through selective removal and clumping of vegetation to reduce horizontal fuel continuity while maintaining a natural appearance.",
    "z3_deadwoody": "Remove the majority of downed woody debris, while retaining heavily decomposed material where appropriate.",
    "z3_stressed": "Remove standing dead or visibly declining trees, while considering wildlife habitat where appropriate.",
}


def _field_label(field, include_raw=True, attribute_labels=ATTRIBUTE_LABELS):
    label = attribute_labels.get(field)
    if not label:
        return field
    return f"{label} ({field})" if include_raw else label


def _slugify(label):
    return label.lower().replace(" ", "-")


def _format_value(field, value):
    if value is None:
        return "—"
    if field == "assess_date" and isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000, tz=timezone.utc).strftime("%b %-d, %Y")
    return value


def _score_color(value):
    if value is None:
        return None
    if value <= 0:
        return "green"
    if value <= 3:
        return "yellow"
    return "red"


def _score_label(value):
    if value is None:
        return None
    if value <= 0:
        return "Low"
    if value <= 3:
        return "Medium"
    return "High"


def _total_score_color(value):
    if value is None:
        return None
    if value <= 14:
        return "green"
    if value <= 29:
        return "yellow"
    return "red"


def _total_score_label(value):
    if value is None:
        return None
    if value <= 14:
        return "Low"
    if value <= 29:
        return "Moderate"
    return "High"


def _total_score(attrs):
    numeric_values = [
        attrs[field] for field in SCORE_COMPONENT_FIELDS if isinstance(attrs.get(field), (int, float))
    ]
    if not numeric_values:
        return None
    return sum(numeric_values)


def _field_row(field, attrs, include_raw=True, show_score=False, attribute_labels=ATTRIBUTE_LABELS):
    value = attrs.get(field)
    numeric = show_score and isinstance(value, (int, float))
    return {
        "field": _field_label(field, include_raw=include_raw, attribute_labels=attribute_labels),
        "value": _format_value(field, value),
        "is_text": field in TEXT_FIELDS,
        "score_color": _score_color(value) if numeric else None,
        "score_label": _score_label(value) if numeric else None,
    }


def _build_header_view(attrs):
    ut_add_pt_id = attrs.get("UTAddPtID") or ""
    if "|" in ut_add_pt_id:
        city, street = (part.strip() for part in ut_add_pt_id.split("|", 1))
    else:
        city, street = "", ut_add_pt_id.strip()
    return {
        "street": street or "Unknown address",
        "city": city.title(),
        "zip_code": attrs.get("ZipCode"),
        "state": attrs.get("State"),
        "parcel_id": attrs.get("ParcelID"),
        "assess_date": _format_value("assess_date", attrs.get("assess_date")),
        "assessor": attrs.get("assessor"),
    }


def _build_identification_rows(attrs, lat=None, lon=None):
    rows = [
        _field_row(field, attrs, include_raw=False)
        for field in ["UTAddPtID", "ParcelID"]
    ]
    zip_state = ", ".join(v for v in [attrs.get("ZipCode"), attrs.get("State")] if v)
    rows.append({"field": "ZipCode / State", "value": zip_state or "—", "is_text": True})
    if lat is not None and lon is not None:
        rows.append({"field": "Latitude / Longitude", "value": f"{lat:.6f}, {lon:.6f}", "is_text": True})
    rows += [
        _field_row(field, attrs, include_raw=False)
        for field in ["comments"]
    ]
    return rows


SCORE_BREAKDOWN_FIELDS = ["score_acc", "score_str", "score_z1", "score_z2", "score_z3"]


def _build_score_breakdown(attrs, total_score, assessment_groups=ASSESSMENT_GROUPS):
    section_labels = [label for label, *_ in assessment_groups]
    rows = [
        {**_field_row(field, attrs, include_raw=False, show_score=True), "href": f"#{_slugify(label)}"}
        for field, label in zip(SCORE_BREAKDOWN_FIELDS, section_labels)
    ]
    rows.append({
        "field": "Overall Ignition Vulnerability Rating",
        "value": total_score if total_score is not None else "—",
        "is_text": False,
        "score_color": _total_score_color(total_score),
        "score_label": _total_score_label(total_score),
        "highlight": True,
    })
    return rows


def _build_assessment_groups(
    attrs,
    assessment_groups=ASSESSMENT_GROUPS,
    attribute_labels=ATTRIBUTE_LABELS,
    field_recommendations=FIELD_RECOMMENDATIONS,
    severity_scale_fields=SEVERITY_SCALE_FIELDS,
    scoring_rubric=SCORING_RUBRIC,
):
    groups = []
    for label, table_header, total_field, fields in assessment_groups:
        rows = [
            {
                "field": _field_label(field, include_raw=False, attribute_labels=attribute_labels),
                "condition": _item_condition_label(field, attrs.get(field), severity_scale_fields=severity_scale_fields),
                "value": _format_value(field, attrs.get(field)),
            }
            for field in fields
        ]
        recommendations = [
            field_recommendations[field]
            for field in fields
            if isinstance(attrs.get(field), (int, float)) and attrs.get(field) > 0
        ]
        total_value = attrs.get(total_field)
        groups.append({
            "label": label,
            "anchor": _slugify(label),
            "table_header": table_header,
            "rubric": scoring_rubric[label],
            "rows": rows,
            "total": {"value": total_value if total_value is not None else "—"},
            "recommendations": recommendations,
        })
    return groups


def _wui_zone_row(report):
    if report is None or report["in_wui_zone"] is None:
        return None
    return {
        "field": "High-Risk Wildland-Urban-Interface Zone",
        "value": "Yes" if report["in_wui_zone"] else "No",
        "is_text": True,
    }


def _fire_station_row(report):
    if report is None or report["fire_station_distance_mi"] is None:
        return None
    return {
        "field": "Distance to Nearest Fire Station",
        "value": f"{report['fire_station_distance_mi']:.1f} mi ({report['fire_station_name']})",
        "is_text": True,
    }


WIND_EXPOSURE_TEXT = (
    "Site features a high-elevation, mountain-slope wind exposure profile. The property "
    "experiences moderate average winds around 8 mph, but its ridge and canyon topography "
    "leaves it vulnerable to strong seasonal gusts, particularly from passing frontal "
    "systems funneled through the Wasatch Range."
)


def _wind_exposure_row():
    return {
        "field": "Wind Exposure",
        "value": WIND_EXPOSURE_TEXT,
        "is_text": True,
    }


def _historical_fire_rows(report):
    if report is None or not report["historical_fires"]:
        return []
    rows = []
    for fire in report["historical_fires"]:
        distance_mi = fire["distance_mi"]
        acres = fire.get("acres")
        rows.append({
            "name": fire.get("name") or "Unnamed fire",
            "year": str(fire["year"]) if fire.get("year") else "—",
            "distance": "In perimeter" if distance_mi <= 0 else f"{distance_mi:.1f} mi",
            "acres": f"{acres:,.0f}" if acres else "—",
        })
    return rows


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

- [ ] **Step 2: Remove the moved definitions from `app.py`**

In `app.py`, delete these blocks (they now live only in `report_builder.py`):
- Lines 21 (`MAX_RECORDS_PER_SYNC`/`SYNC_WHERE_CLAUSE`/`DISPLAY_OBJECTID` stay — do NOT delete those), but delete line 24 (`METERS_PER_MILE = 1609.344`)
- Lines 32-36 (`FEET_PER_METER`, `ZONE_DISTANCES_FT`, `ELEVATION_IMAGE_WIDTH_MILES`, `HISTORICAL_FIRE_SEARCH_RADIUS_MI`, `MAX_HISTORICAL_FIRES_SHOWN`)
- Lines 42-49 (`REPORT_ASSETS_DIR`, `REPORT_ASSET_FILENAMES`)
- Lines 51-357 (`ASSESSMENT_GROUPS` through `_build_assessment_groups`, everything shown above from `ASSESSMENT_GROUPS` down through the end of `_build_assessment_groups`)
- Lines 456-524 (`_wui_zone_row` through `_slope_rows`, i.e. `_wui_zone_row`, `_fire_station_row`, `WIND_EXPOSURE_TEXT`, `_wind_exposure_row`, `_historical_fire_rows`, `_slope_rows`)

- [ ] **Step 3: Add the re-export import to `app.py`**

At the top of `app.py`, after the existing `import streetview` line, add:

```python
from report_builder import (
    METERS_PER_MILE, FEET_PER_METER, ZONE_DISTANCES_FT, ELEVATION_IMAGE_WIDTH_MILES,
    HISTORICAL_FIRE_SEARCH_RADIUS_MI, MAX_HISTORICAL_FIRES_SHOWN,
    REPORT_ASSETS_DIR, REPORT_ASSET_FILENAMES,
    ASSESSMENT_GROUPS, ATTRIBUTE_LABELS, FIELD_RECOMMENDATIONS, SEVERITY_SCALE_FIELDS,
    TEXT_FIELDS, SCORE_COMPONENT_FIELDS, SCORE_BREAKDOWN_FIELDS, SCORING_RUBRIC,
    WIND_EXPOSURE_TEXT,
    _item_condition_label, _field_label, _slugify, _format_value, _score_color, _score_label,
    _total_score_color, _total_score_label, _total_score, _field_row,
    _build_header_view, _build_identification_rows, _build_score_breakdown, _build_assessment_groups,
    _wui_zone_row, _fire_station_row, _wind_exposure_row, _historical_fire_rows, _slope_rows,
)
```

Also remove `import os` if it's no longer used elsewhere in `app.py` after this change — check with `grep -n "os\." app.py`; if other usages remain (e.g. `os.makedirs`, `os.path.join`), keep the import.

- [ ] **Step 4: Run the full test suite to verify zero breakage**

Run: `pytest -q`
Expected: all tests pass, identical to the Task-0 baseline. If anything fails, it means a moved definition's body diverged from the original — diff against the `app.py` git history (`git show HEAD:app.py`) to find the mismatch before proceeding.

- [ ] **Step 5: Commit**

```bash
git add app.py report_builder.py
git commit -m "refactor: extract pure report-view builders into report_builder.py"
```

---

### Task 6: Extract `compute_report()` into `report_builder.py`

This moves the WUI/fire-station/site-slope/historical-fire/image-rendering block out of `generate_report()` in `app.py` into `report_builder.py`, parameterized on `image_dir`. The five modules the existing tests mock (`geometry`, `mapping`, `elevation`, `streetview`, `arcgis_public`) are passed in as explicit keyword arguments defaulting to `report_builder`'s own imports — `app.py` passes its own (test-patchable) references through, so **no existing test's `@patch("app.X")` target changes**.

**Files:**
- Modify: `report_builder.py` (add `compute_report`)
- Modify: `app.py:601-799` (`generate_report()` route body)
- Test: existing `tests/test_app.py` generate_report tests must pass unchanged

- [ ] **Step 1: Add imports and `compute_report` to `report_builder.py`**

At the top of `report_builder.py`, add:

```python
import json
import os
import shutil

import arcgis_public
import config
import elevation
import geometry
import mapping
import streetview
```

Then add this function (place it after the constants, before `_item_condition_label`):

```python
def compute_report(
    lat, lon, parcel_geometry, building_geometry, image_dir,
    geometry=geometry, mapping=mapping, elevation=elevation,
    streetview=streetview, arcgis_public=arcgis_public,
):
    """Compute all derived property data and render the map/elevation/zones/street-view
    images into image_dir (fixed filenames: map.png, elevation.png, zones_map.png,
    streetview.jpg). Returns a dict matching the property_reports row shape (historical_fires
    as a list, not JSON) plus a "notes" list of any lookup failures. Never raises — every
    external lookup is wrapped so one failure doesn't block the rest, matching the
    fail-soft behavior generate_report() has always had."""
    notes = []
    os.makedirs(image_dir, exist_ok=True)

    parcel_acres = geometry.acres(geometry.polygon_area_m2(parcel_geometry))

    building_sqft = None
    if building_geometry is not None:
        building_sqft = geometry.square_feet(geometry.polygon_area_m2(building_geometry))
    else:
        notes.append("no building footprint found")

    in_wui_zone = None
    try:
        in_wui_zone = arcgis_public.point_intersects_layer(lat, lon, config.WUI_LAYER_URL)
    except Exception as exc:
        notes.append(f"WUI zone check failed: {exc}")

    fire_station_distance_mi = None
    fire_station_name = None
    try:
        stations = arcgis_public.fetch_point_features(config.FIRE_STATIONS_LAYER_URL)
        points = [
            (station["geometry"]["y"], station["geometry"]["x"], station["attributes"].get("NAME"))
            for station in stations
            if station.get("geometry")
        ]
        nearest = geometry.nearest_point_m(lat, lon, points)
        if nearest is not None:
            distance_m, fire_station_name = nearest
            fire_station_distance_mi = distance_m / METERS_PER_MILE
    except Exception as exc:
        notes.append(f"fire station lookup failed: {exc}")

    site_slope_building_deg = None
    site_slope_parcel_deg = None
    try:
        site_slope_building_deg, site_slope_parcel_deg = elevation.compute_site_slope_degrees(
            parcel_geometry,
            building_geometry,
            config.GPXZ_API_KEY,
            resolution_m=config.GPXZ_RESOLUTION_M,
            pad_m=config.GPXZ_PAD_M,
        )
    except Exception as exc:
        notes.append(f"site slope lookup failed: {exc}")

    historical_fires = []
    try:
        radius_m = HISTORICAL_FIRE_SEARCH_RADIUS_MI * METERS_PER_MILE
        perimeters = arcgis_public.fetch_polygon_features_near(
            config.FIRE_PERIMETERS_LAYER_URL, lat, lon, radius_m,
            out_fields="INCIDENT,FIRE_YEAR_INT,GIS_ACRES",
        )
        nearby = geometry.polygons_sorted_by_distance_m(lat, lon, perimeters)
        historical_fires = [
            {
                "distance_mi": distance_m / METERS_PER_MILE,
                "name": feature["attributes"].get("INCIDENT"),
                "year": feature["attributes"].get("FIRE_YEAR_INT"),
                "acres": feature["attributes"].get("GIS_ACRES"),
            }
            for distance_m, feature in nearby[:MAX_HISTORICAL_FIRES_SHOWN]
        ]
    except Exception as exc:
        notes.append(f"historical fire perimeter lookup failed: {exc}")

    map_image_path = None
    try:
        image_bytes = mapping.fetch_static_map_image(
            parcel_geometry, building_geometry, config.AZURE_MAPS_KEY,
        )
        with open(os.path.join(image_dir, "map.png"), "wb") as f:
            f.write(image_bytes)
        map_image_path = "images/map.png"
    except Exception as exc:
        notes.append(f"map image failed: {exc}")

    elevation_image_path = None
    try:
        frame_geometries = [parcel_geometry] + ([building_geometry] if building_geometry else [])
        center_lon, center_lat = geometry.bbox_center(frame_geometries)
        half_extent_m = ELEVATION_IMAGE_WIDTH_MILES * METERS_PER_MILE / 2
        frame_bbox = elevation.bbox_centered(center_lon, center_lat, half_extent_m)

        road_features = []
        try:
            road_features = arcgis_public.fetch_line_features_in_bbox(config.ROADS_LAYER_URL, frame_bbox)
        except Exception as exc:
            notes.append(f"roads lookup failed: {exc}")

        other_building_geometries = []
        try:
            other_building_geometries = [
                nearby["geometry"]
                for nearby in geometry.features_within_bbox(config.BUILDING_FOOTPRINTS_PATH, frame_bbox)
                if nearby["geometry"] != building_geometry
            ]
        except Exception as exc:
            notes.append(f"nearby buildings lookup failed: {exc}")

        image_bytes = elevation.render_elevation_image(
            parcel_geometry, building_geometry, config.GPXZ_API_KEY,
            resolution_m=config.GPXZ_RESOLUTION_M,
            pad_m=config.GPXZ_PAD_M,
            contour_interval_ft=config.GPXZ_CONTOUR_INTERVAL_FT,
            center=(center_lon, center_lat),
            half_extent_m=half_extent_m,
            road_features=road_features,
            other_building_geometries=other_building_geometries,
        )
        with open(os.path.join(image_dir, "elevation.png"), "wb") as f:
            f.write(image_bytes)
        elevation_image_path = "images/elevation.png"
    except Exception as exc:
        notes.append(f"elevation image failed: {exc}")

    zones_map_image_path = None
    if building_geometry is not None:
        try:
            zone_geometries = [
                geometry.buffer_polygon_m(building_geometry, distance_ft / FEET_PER_METER)
                for distance_ft in ZONE_DISTANCES_FT
            ]
            image_bytes = mapping.fetch_zones_map_image(
                parcel_geometry, building_geometry, zone_geometries, config.AZURE_MAPS_KEY,
            )
            with open(os.path.join(image_dir, "zones_map.png"), "wb") as f:
                f.write(image_bytes)
            zones_map_image_path = "images/zones_map.png"
        except Exception as exc:
            notes.append(f"zones map failed: {exc}")

    streetview_image_path = None
    streetview_status = None
    try:
        image_bytes, streetview_status = streetview.fetch_streetview_image(
            lat, lon, config.GOOGLE_MAPS_KEY
        )
        if image_bytes is not None:
            with open(os.path.join(image_dir, "streetview.jpg"), "wb") as f:
                f.write(image_bytes)
            streetview_image_path = "images/streetview.jpg"
        else:
            notes.append(f"street view: {streetview_status}")
    except Exception as exc:
        notes.append(f"street view failed: {exc}")

    return {
        "parcel_acres": parcel_acres,
        "building_sqft": building_sqft,
        "in_wui_zone": in_wui_zone,
        "fire_station_distance_mi": fire_station_distance_mi,
        "fire_station_name": fire_station_name,
        "historical_fires": historical_fires,
        "site_slope_building_deg": site_slope_building_deg,
        "site_slope_parcel_deg": site_slope_parcel_deg,
        "map_image_path": map_image_path,
        "elevation_image_path": elevation_image_path,
        "zones_map_image_path": zones_map_image_path,
        "streetview_image_path": streetview_image_path,
        "streetview_status": streetview_status,
        "notes": notes,
    }
```

Note: image paths returned are always `"images/<filename>"` relative to `image_dir` — this matches the export convention. `app.py`'s route will translate these into its own `GENERATED_DIR`-relative paths in the next step (it already writes into `GENERATED_DIR` directly by passing that as `image_dir`, so the returned `"images/map.png"` needs a small adapter — handled below by having `app.py` pass `GENERATED_DIR` as `image_dir` and then stripping the `"images/"` prefix before storing, OR simpler: have `app.py` pass `image_dir=GENERATED_DIR` and use `_static_relative_path(MAP_IMAGE_FILENAME)` as before, ignoring the `"images/..."` value from the dict for the live route. Since the live route already has its own `_static_relative_path` helper, do that — see Step 2.

- [ ] **Step 2: Update `app.py`'s `generate_report()` to call `compute_report`**

Replace `app.py` lines 610-774 (from `lat, lon = rows[0]["lat"], rows[0]["lon"]` through the end of the street view `try/except` block, i.e. everything between parcel/building resolution and the `map_image_path = None` ... down through streetview) with:

```python
    lat, lon = rows[0]["lat"], rows[0]["lon"]
    notes = []

    parcel = geometry.find_containing_feature(lat, lon, config.PARCELS_GEOJSON_PATH)
    if parcel is None:
        parcel = geometry.find_nearest_feature(lat, lon, config.PARCELS_GEOJSON_PATH)
    if parcel is None:
        flash("Could not find a parcel for this property.")
        return redirect(url_for("index"))

    building = geometry.find_largest_feature_within(
        parcel["geometry"], config.BUILDING_FOOTPRINTS_PATH
    )
    if building is None:
        notes.append("no building footprint found")

    computed = report_builder.compute_report(
        lat, lon, parcel["geometry"], building["geometry"] if building else None, GENERATED_DIR,
        geometry=geometry, mapping=mapping, elevation=elevation,
        streetview=streetview, arcgis_public=arcgis_public,
    )
    notes.extend(n for n in computed["notes"] if n != "no building footprint found")

    parcel_acres = computed["parcel_acres"]
    building_sqft = computed["building_sqft"]
    in_wui_zone = computed["in_wui_zone"]
    fire_station_distance_mi = computed["fire_station_distance_mi"]
    fire_station_name = computed["fire_station_name"]
    historical_fires_json = json.dumps(computed["historical_fires"]) if computed["historical_fires"] else None
    site_slope_building_deg = computed["site_slope_building_deg"]
    site_slope_parcel_deg = computed["site_slope_parcel_deg"]
    map_image_path = _static_relative_path(MAP_IMAGE_FILENAME) if computed["map_image_path"] else None
    elevation_image_path = _static_relative_path(ELEVATION_IMAGE_FILENAME) if computed["elevation_image_path"] else None
    zones_map_image_path = _static_relative_path(ZONES_MAP_IMAGE_FILENAME) if computed["zones_map_image_path"] else None
    streetview_image_path = _static_relative_path(STREETVIEW_IMAGE_FILENAME) if computed["streetview_image_path"] else None
    streetview_status = computed["streetview_status"]
```

Note the de-duplication of `"no building footprint found"` — `compute_report` also appends that note when `building_geometry is None`, so without the filter it would appear twice. This keeps `generate_report()`'s existing single-note behavior for that case (verified by `tests/test_app.py`'s flash-message assertions, which check for substring presence, not exact note count — but avoiding the duplicate keeps behavior identical to today, not just "close enough").

Leave everything from `generated_at = datetime.now(timezone.utc).isoformat()` onward (the `db.save_report(...)` call, the summary flash, the redirect) exactly as it is today — the variable names it references (`parcel_acres`, `building_sqft`, etc.) now come from `computed` instead of being computed inline, but they're the same names.

Add `import report_builder` to `app.py`'s import block (alphabetically, after `import mapping`).

- [ ] **Step 3: Run the generate_report tests**

Run: `pytest tests/test_app.py -k generate_report -v`
Expected: all pass, unchanged from baseline.

- [ ] **Step 4: Run the full suite**

Run: `pytest -q`
Expected: all tests pass.

- [ ] **Step 5: Commit**

```bash
git add app.py report_builder.py
git commit -m "refactor: extract compute_report into report_builder.py"
```

---

### Task 7: Extract `copy_report_assets()` into `report_builder.py`

**Files:**
- Modify: `report_builder.py` (add `copy_report_assets`)
- Modify: `app.py:380-385` (remove `_copy_report_assets`, update its one call site)

- [ ] **Step 1: Add `copy_report_assets` to `report_builder.py`**

Add near the bottom of `report_builder.py` (`shutil` is already imported at the top from Task 6):

```python
def copy_report_assets(dest_images_dir):
    """Copy the shared branding images (logo, infographic, checklist, zones diagram)
    into dest_images_dir, which must already exist."""
    for filename in REPORT_ASSET_FILENAMES:
        shutil.copyfile(
            f"{REPORT_ASSETS_DIR}/{filename}", f"{dest_images_dir}/{filename}"
        )
```

- [ ] **Step 2: Remove `_copy_report_assets` from `app.py` and update its call site**

Delete the `_copy_report_assets` function definition (`app.py:380-385`).

In `export_report()`, change:
```python
    _copy_report_assets()
```
to:
```python
    os.makedirs(os.path.join(EXPORT_DIR, "images"), exist_ok=True)
    report_builder.copy_report_assets(os.path.join(EXPORT_DIR, "images"))
```

- [ ] **Step 3: Run the export tests**

Run: `pytest tests/test_app.py -k export -v`
Expected: all pass.

- [ ] **Step 4: Run the full suite**

Run: `pytest -q`
Expected: all tests pass.

- [ ] **Step 5: Commit**

```bash
git add app.py report_builder.py
git commit -m "refactor: extract copy_report_assets into report_builder.py"
```

---

### Task 8: Eagle Cove field mapping tables

**Files:**
- Modify: `report_builder.py` (add `EAGLE_COVE_*` tables)
- Test: `tests/test_report_builder.py` (new file)

- [ ] **Step 1: Write the failing tests**

Create `tests/test_report_builder.py`:

```python
import report_builder


def test_eagle_cove_normalize_attrs_inverts_roof_intact():
    # st_roof_intact=1 means "roof IS intact" (good) — normalizing must flip it to 0
    # ("no risk"), since downstream scoring treats a positive value as "risk present".
    assert report_builder._eagle_cove_normalize_attrs({"st_roof_intact": 1})["st_roof_intact"] == 0
    # st_roof_intact=0 means "roof is NOT intact" (bad) — normalizing must flip it to 1
    # ("risk present").
    assert report_builder._eagle_cove_normalize_attrs({"st_roof_intact": 0})["st_roof_intact"] == 1
    # Fields not in EAGLE_COVE_INVERTED_FIELDS pass through unchanged.
    assert report_builder._eagle_cove_normalize_attrs({"st_gutters_debris": 1})["st_gutters_debris"] == 1


def test_eagle_cove_roof_intact_recommendation_fires_on_zero_not_positive():
    # Raw attrs, as they'd arrive from the ArcGIS layer — st_roof_intact=0 means "not intact"
    # (a real defect), so the recommendation should fire once inverted_fields is passed.
    attrs = {"st_roof_intact": 0, "st_gutters_debris": 0, "st_roof_valleys_litter": 0,
             "st_vents_no_screen": 0, "st_garage_gaps": 0, "st_wall_storage": 0,
             "st_patio_cushions": 0, "st_leaves_against": 0, "st_openings_unsealed": 0,
             "score_str": None}
    groups = report_builder._build_assessment_groups(
        attrs,
        assessment_groups=report_builder.EAGLE_COVE_ASSESSMENT_GROUPS,
        attribute_labels=report_builder.EAGLE_COVE_ATTRIBUTE_LABELS,
        field_recommendations=report_builder.EAGLE_COVE_FIELD_RECOMMENDATIONS,
        severity_scale_fields=report_builder.EAGLE_COVE_SEVERITY_SCALE_FIELDS,
        inverted_fields=report_builder.EAGLE_COVE_INVERTED_FIELDS,
    )
    structural_group = next(g for g in groups if g["label"] == "Structural Hardening and Ember Resistance")
    assert any("roof" in rec.lower() for rec in structural_group["recommendations"])

    # Without inverted_fields, no normalization happens — raw 0 reads as "not present",
    # so the recommendation must NOT fire. This pins the frozenset() default as a no-op.
    groups_uninverted = report_builder._build_assessment_groups(
        attrs,
        assessment_groups=report_builder.EAGLE_COVE_ASSESSMENT_GROUPS,
        attribute_labels=report_builder.EAGLE_COVE_ATTRIBUTE_LABELS,
        field_recommendations=report_builder.EAGLE_COVE_FIELD_RECOMMENDATIONS,
        severity_scale_fields=report_builder.EAGLE_COVE_SEVERITY_SCALE_FIELDS,
    )
    structural_group_uninverted = next(g for g in groups_uninverted if g["label"] == "Structural Hardening and Ember Resistance")
    assert not any("roof" in rec.lower() for rec in structural_group_uninverted["recommendations"])


def test_eagle_cove_reclassified_binary_fields_do_not_show_severity_words():
    # z1_firewood is YesNo in the new schema, not a 0-3 severity scale like the old schema.
    condition = report_builder._item_condition_label(
        "z1_firewood", 1,
        severity_scale_fields=report_builder.EAGLE_COVE_SEVERITY_SCALE_FIELDS,
    )
    assert condition == "Y"  # not "Y Low"


def test_eagle_cove_vents_no_screen_has_a_recommendation():
    assert "vent" in report_builder.EAGLE_COVE_FIELD_RECOMMENDATIONS["st_vents_no_screen"].lower()


def test_eagle_cove_assessment_groups_cover_all_renamed_fields():
    all_fields = [f for _, _, _, fields in report_builder.EAGLE_COVE_ASSESSMENT_GROUPS for f in fields]
    for expected in [
        "ac_driveway_encroach", "ac_slope_score", "ac_hydrant_far",
        "st_gutters_debris", "st_roof_intact", "st_roof_valleys_litter", "st_vents_no_screen",
        "st_garage_gaps", "st_wall_storage", "st_patio_cushions", "st_leaves_against", "st_openings_unsealed",
        "z1_mulch", "z1_comb_landscape", "z1_firewood", "z1_meter_comb", "z1_fence_attached", "z1_underdeck_storage",
        "z2_denseveg", "z2_ladder", "z2_crowns", "z2_eaves_shrubs", "z2_firewood", "z2_deadtrees",
        "z3_contveg", "z3_deadwoody", "z3_stressed",
    ]:
        assert expected in all_fields, f"{expected} missing from EAGLE_COVE_ASSESSMENT_GROUPS"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_report_builder.py -v`
Expected: FAIL with `AttributeError: module 'report_builder' has no attribute 'EAGLE_COVE_SEVERITY_SCALE_FIELDS'` (and similar for the other new names).

- [ ] **Step 3: Implement the Eagle Cove field mapping tables**

Add to `report_builder.py` (after `FIELD_RECOMMENDATIONS`):

```python
EAGLE_COVE_ASSESSMENT_GROUPS = [
    ("Site and Access", "SITE AND ACCESS", "score_acc", ["ac_driveway_encroach", "ac_slope_score", "ac_hydrant_far"]),
    ("Structural Hardening and Ember Resistance", "STRUCTURAL HARDENING AND EMBER RESISTANCE", "score_str",
     ["st_gutters_debris", "st_roof_intact", "st_roof_valleys_litter", "st_vents_no_screen",
      "st_garage_gaps", "st_wall_storage", "st_patio_cushions", "st_leaves_against", "st_openings_unsealed"]),
    ("Zone 1", "ZONE 1 (0-5 ft) Immediate Ignition Zone", "score_z1",
     ["z1_mulch", "z1_comb_landscape", "z1_firewood", "z1_meter_comb", "z1_fence_attached", "z1_underdeck_storage"]),
    ("Zone 2", "ZONE 2 (5-30 ft) Intermediate Ignition Zone", "score_z2",
     ["z2_denseveg", "z2_ladder", "z2_crowns", "z2_eaves_shrubs", "z2_firewood", "z2_deadtrees"]),
    ("Zone 3", "ZONE 3 (30-100 ft) Extended Zone", "score_z3", ["z3_contveg", "z3_deadwoody", "z3_stressed"]),
]

# Fields where the new EagleMountainsHA domain is a 0-3 severity scale ("Score123": None/Low/Moderate/High),
# confirmed against ArcGIS field domain metadata — NOT copied from the old schema's SEVERITY_SCALE_FIELDS,
# since several fields that were severity-scaled in the old schema are plain Yes/No here.
EAGLE_COVE_SEVERITY_SCALE_FIELDS = {
    "z1_comb_landscape",
    "z2_denseveg", "z2_crowns", "z2_deadtrees",
    "z3_contveg", "z3_deadwoody", "z3_stressed",
}

# st_roof_intact: 1 = "roof IS intact" (no risk) — opposite polarity from every other Yes/No
# field here, where 1 = "condition present" (risk). _build_assessment_groups/_item_condition_label
# don't know about this inversion, so the value is pre-inverted before it reaches them (see
# EAGLE_COVE_ATTRIBUTE_LABELS/_eagle_cove_normalize_attrs below).
EAGLE_COVE_INVERTED_FIELDS = {"st_roof_intact"}


def _eagle_cove_normalize_attrs(attrs):
    """Return a copy of attrs with EAGLE_COVE_INVERTED_FIELDS flipped (1<->0) so downstream
    scoring/recommendation logic can treat every field's 1 as "risk condition present"."""
    normalized = dict(attrs)
    for field in EAGLE_COVE_INVERTED_FIELDS:
        value = normalized.get(field)
        if isinstance(value, (int, float)):
            normalized[field] = 1 - value
    return normalized


EAGLE_COVE_ATTRIBUTE_LABELS = {
    "OBJECTID": "Object ID",
    "UTAddPtID": "Address",
    "ParcelID": "Parcel ID",
    "assessor": "Assessor",
    "assess_date": "Assessment Date",
    "comments": "General Notes",

    "risk_rate": "Overall Ignition Vulnerability Rating",
    "score_z1": "Zone 1",
    "score_z2": "Zone 2",
    "score_z3": "Zone 3",
    "score_str": "Structural Hardening and Ember Resistance",
    "score_acc": "Site and Access",
    "score_tot": "Total Score",

    "z1_mulch": "Bark mulch or combustible ground cover present",
    "z1_comb_landscape": "Combustible landscaping vegetation present",
    "z1_firewood": "Firewood storage present",
    "z1_meter_comb": "Combustible material adjacent to natural gas meter",
    "z1_fence_attached": "Combustible fencing attached to structure",
    "z1_underdeck_storage": "Combustible material stored under deck/stairs",

    "z2_denseveg": "Landscape vegetation dense and continuous",
    "z2_ladder": "Significant ladder fuels present",
    "z2_crowns": "Tree crowns lack adequate horizontal spacing",
    "z2_eaves_shrubs": "Shrubs/tall grass beneath eaves or windows",
    "z2_firewood": "Firewood storage within 30 ft",
    "z2_deadtrees": "Standing dead trees present",

    "z3_contveg": "Continuous vegetation without openings",
    "z3_deadwoody": "Heavy dead or woody material present",
    "z3_stressed": "Standing dead or drought/insect-stressed tree present",

    "st_gutters_debris": "Gutters contain combustible debris",
    "st_roof_intact": "Roof coverings appear intact and in good shape",
    "st_roof_valleys_litter": "Roof valleys contain combustible debris",
    "st_vents_no_screen": "Vents lack 1/8-inch metal screens",
    "st_garage_gaps": "Garage door gaps visible",
    "st_wall_storage": "Combustible material stored against exterior wall",
    "st_patio_cushions": "Patio furniture adjacent to structure",
    "st_leaves_against": "Leaves/needles against home, under stairs, or beneath deck",
    "st_openings_unsealed": "Visible openings/unsealed penetrations",

    "ac_slope_score": "Slope",
    "ac_driveway_encroach": "Driveway corridor encroached by vegetation",
    "ac_hydrant_far": "Fire hydrant >800ft from home or obscured by vegetation",
}

EAGLE_COVE_FIELD_RECOMMENDATIONS = {
    "ac_driveway_encroach": "Clear vegetation encroaching on the driveway to restore full access width for emergency vehicles.",
    "ac_slope_score": "Where slope increases fire behavior potential, extend defensible space distances and prioritize fuels reduction on the downslope side of the structure.",
    "ac_hydrant_far": "Ensure the nearest fire hydrant is clearly marked and visible from the street for responding fire crews.",

    "st_gutters_debris": "Clear leaves and needles from gutters and maintain them regularly to reduce ember ignition potential.",
    "st_roof_intact": "Upgrade to a Class A fire-rated roofing material and repair any damaged roofing to reduce ember ignition potential.",
    "st_roof_valleys_litter": "Clear leaf and needle litter from roof valleys and maintain them regularly.",
    "st_vents_no_screen": "Install 1/8-inch metal mesh screens on all attic, foundation, and eave vents to block ember intrusion.",
    "st_garage_gaps": "Seal gaps along the sides and bottom of the garage door to prevent ember intrusion.",
    "st_wall_storage": "Relocate combustible materials away from exterior walls to eliminate direct flame contact points.",
    "st_patio_cushions": "Store patio furniture cushions and other combustible items away from the structure, especially during fire season.",
    "st_leaves_against": "Remove leaves and needles accumulated against the home, under stairs, or beneath the deck.",
    "st_openings_unsealed": "Seal unsealed openings and gaps at the foundation and siding with 1/8-inch metal mesh or appropriate sealant to prevent ember intrusion.",

    "z1_mulch": "Replace combustible mulch in the first 0–5 feet with noncombustible ground cover such as gravel, rock, or hardscape.",
    "z1_comb_landscape": "Remove or relocate flammable landscaping vegetation and replace with noncombustible ground cover or low growing, well spaced plants.",
    "z1_firewood": "Relocate firewood storage at least 30 feet from the structure.",
    "z1_meter_comb": "Clear combustible material from around the natural gas service meter.",
    "z1_fence_attached": "Replace the section of combustible fencing attached to the structure with a noncombustible material or add a metal transition segment.",
    "z1_underdeck_storage": "Remove combustible material stored on or beneath the deck or stairs.",

    "z2_denseveg": "Reduce continuous vegetation by creating separation breaks and reducing shrub density and continuity.",
    "z2_ladder": "Remove or thin shrubs beneath tree canopies and limb lower branches as needed to increase vertical clearance between surface vegetation and tree crowns.",
    "z2_crowns": "Thin trees to increase crown spacing and reduce canopy continuity.",
    "z2_eaves_shrubs": "Remove shrubs/tall grass beneath eaves and windows; keep vegetation below window height and away from walls.",
    "z2_firewood": "Relocate firewood storage outside the 5–30 foot zone or at least 30 feet from the structure.",
    "z2_deadtrees": "Remove standing dead or visibly declining trees, while considering wildlife habitat where appropriate.",

    "z3_contveg": "Create openings through selective removal and clumping of vegetation to reduce horizontal fuel continuity while maintaining a natural appearance.",
    "z3_deadwoody": "Remove the majority of downed woody debris, while retaining heavily decomposed material where appropriate.",
    "z3_stressed": "Remove standing dead or visibly declining trees, while considering wildlife habitat where appropriate.",
}
```

Then update `_build_assessment_groups` to apply the polarity inversion before scoring — change its first line from:
```python
def _build_assessment_groups(
    attrs,
    assessment_groups=ASSESSMENT_GROUPS,
    attribute_labels=ATTRIBUTE_LABELS,
    field_recommendations=FIELD_RECOMMENDATIONS,
    severity_scale_fields=SEVERITY_SCALE_FIELDS,
    scoring_rubric=SCORING_RUBRIC,
):
    groups = []
```
to:
```python
def _build_assessment_groups(
    attrs,
    assessment_groups=ASSESSMENT_GROUPS,
    attribute_labels=ATTRIBUTE_LABELS,
    field_recommendations=FIELD_RECOMMENDATIONS,
    severity_scale_fields=SEVERITY_SCALE_FIELDS,
    scoring_rubric=SCORING_RUBRIC,
    inverted_fields=frozenset(),
):
    if inverted_fields:
        attrs = _eagle_cove_normalize_attrs(attrs) if inverted_fields == EAGLE_COVE_INVERTED_FIELDS else attrs
    groups = []
```

(The `inverted_fields == EAGLE_COVE_INVERTED_FIELDS` check keeps this generic-looking parameter simple for this one real use case without over-engineering a fully generic inversion system for a single field — see the "Out of scope" note in the design spec about YAGNI here.)

The Eagle Cove batch script (Task 11) calls `_build_assessment_groups(attrs, assessment_groups=EAGLE_COVE_ASSESSMENT_GROUPS, attribute_labels=EAGLE_COVE_ATTRIBUTE_LABELS, field_recommendations=EAGLE_COVE_FIELD_RECOMMENDATIONS, severity_scale_fields=EAGLE_COVE_SEVERITY_SCALE_FIELDS, inverted_fields=EAGLE_COVE_INVERTED_FIELDS)`.

- [ ] **Step 4: Run the new tests**

Run: `pytest tests/test_report_builder.py -v`
Expected: all pass.

- [ ] **Step 5: Run the full suite to confirm the default-parameter change didn't affect the existing schema**

Run: `pytest -q`
Expected: all pass (the `inverted_fields=frozenset()` default is a no-op for every existing call site).

- [ ] **Step 6: Commit**

```bash
git add report_builder.py tests/test_report_builder.py
git commit -m "feat: add EagleMountainsHA field mapping with roof-polarity fix"
```

---

### Task 9: Assessor notes block

**Files:**
- Modify: `report_builder.py` is not touched — `assessor_notes` is a plain `attrs.get("recommendations")` passthrough, generic enough to live in `app.py`/the batch script directly
- Modify: `app.py` (`_build_page_context`)
- Modify: `templates/index.html`
- Test: `tests/test_app.py`

- [ ] **Step 1: Write the failing test**

Add to `tests/test_app.py` (near the other `test_index_shows_*` tests, e.g. after `test_index_shows_wind_exposure_row`):

```python
def test_index_shows_assessor_notes_when_present(client):
    _sync_display_record(_full_attrs(recommendations="Trim the large pine near the east wall."))

    resp = client.get("/")

    assert b"Trim the large pine near the east wall." in resp.data


def test_index_hides_assessor_notes_when_absent(client):
    _sync_display_record()

    resp = client.get("/")

    assert b"Assessor Notes" not in resp.data
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_app.py -k assessor_notes -v`
Expected: FAIL (`"Trim the large pine..."` not found — nothing renders it yet).

- [ ] **Step 3: Wire `assessor_notes` into `_build_page_context`**

In `app.py`'s `_build_page_context()`, after the line `attrs = json.loads(rows[0]["attributes"])`, add:
```python
        assessor_notes = attrs.get("recommendations")
```
and add `"assessor_notes": assessor_notes if rows else None,` to the returned dict (alongside the existing `"header"`, `"identification_rows"`, etc. keys).

In the `index()` route, no change needed — it already does `**_build_page_context()`, which now includes `assessor_notes`.

In `export_report()`, no change needed either — it already spreads `**context` (which includes `_build_page_context()`'s output) into `render_template`.

- [ ] **Step 4: Add the template block**

In `templates/index.html`, after line 654 (the `{% endfor %}` that closes the `{% for group in assessment_groups %}` loop) and before line 656 (`{% endif %}` that closes `{% if assessment_groups %}`), add:

```html
          {% if assessor_notes %}
            <div class="recommendations-box">
              <p class="recommendations-label">Assessor Notes:</p>
              <p>{{ assessor_notes }}</p>
            </div>
          {% endif %}
```

This reuses the existing `.recommendations-box`/`.recommendations-label` CSS classes already defined in this file — no new styles needed.

- [ ] **Step 5: Run the tests**

Run: `pytest tests/test_app.py -k assessor_notes -v`
Expected: 2 passed.

- [ ] **Step 6: Run the full suite**

Run: `pytest -q`
Expected: all pass.

- [ ] **Step 7: Commit**

```bash
git add app.py templates/index.html tests/test_app.py
git commit -m "feat: show assessor notes in Property Info when present"
```

---

### Task 10: `scripts/generate_eagle_cove_reports.py`

**Files:**
- Create: `scripts/generate_eagle_cove_reports.py`
- Test: `tests/test_generate_eagle_cove_reports.py`

- [ ] **Step 1: Write the failing tests**

Create `tests/test_generate_eagle_cove_reports.py`:

```python
import json
from unittest.mock import MagicMock, patch

import pytest

import scripts.generate_eagle_cove_reports as batch


def _ha_feature(building_id, parcel_id, lat=40.682, lon=-111.502):
    return {
        "attributes": {"BuildingID": building_id, "ParcelID": parcel_id, "UTAddPtID": "PARK CITY | X"},
        "geometry": {"x": lon, "y": lat},
    }


@patch("scripts.generate_eagle_cove_reports.report_builder")
@patch("scripts.generate_eagle_cove_reports.geometry")
@patch("scripts.generate_eagle_cove_reports.arcgis_client")
def test_generates_one_output_dir_per_building_id(mock_client, mock_geometry, mock_report_builder, tmp_path):
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {
        "features": [_ha_feature("2-23", "CEM-II-71-1AM"), _ha_feature("2-1", "CEM-II-109-1AM")],
    }
    parcel = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    building = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_feature_by_property.return_value = parcel
    mock_geometry.find_nearest_feature_within.return_value = building
    mock_report_builder.compute_report.return_value = {
        "parcel_acres": 0.5, "building_sqft": 2000, "in_wui_zone": True,
        "fire_station_distance_mi": 1.0, "fire_station_name": "Station 1",
        "historical_fires": [], "site_slope_building_deg": 10, "site_slope_parcel_deg": 8,
        "map_image_path": "images/map.png", "elevation_image_path": "images/elevation.png",
        "zones_map_image_path": "images/zones_map.png", "streetview_image_path": "images/streetview.jpg",
        "streetview_status": "OK", "notes": [],
    }

    with patch("scripts.generate_eagle_cove_reports.render_report_html", return_value="<html></html>"):
        results = batch.generate_all(output_root=str(tmp_path))

    assert (tmp_path / "2-23" / "index.html").exists()
    assert (tmp_path / "2-1" / "index.html").exists()
    assert len(results["succeeded"]) == 2
    assert results["failed"] == []


@patch("scripts.generate_eagle_cove_reports.report_builder")
@patch("scripts.generate_eagle_cove_reports.geometry")
@patch("scripts.generate_eagle_cove_reports.arcgis_client")
def test_one_failure_does_not_stop_the_batch(mock_client, mock_geometry, mock_report_builder, tmp_path):
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {
        "features": [_ha_feature("2-23", "CEM-II-71-1AM"), _ha_feature("2-1", "CEM-II-109-1AM")],
    }
    mock_geometry.find_feature_by_property.side_effect = [None, {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}]
    mock_geometry.find_containing_feature.return_value = None
    mock_geometry.find_nearest_feature_within.return_value = None
    mock_report_builder.compute_report.return_value = {
        "parcel_acres": 0.5, "building_sqft": None, "in_wui_zone": None,
        "fire_station_distance_mi": None, "fire_station_name": None,
        "historical_fires": [], "site_slope_building_deg": None, "site_slope_parcel_deg": None,
        "map_image_path": None, "elevation_image_path": None,
        "zones_map_image_path": None, "streetview_image_path": None,
        "streetview_status": None, "notes": [],
    }

    with patch("scripts.generate_eagle_cove_reports.render_report_html", return_value="<html></html>"):
        results = batch.generate_all(output_root=str(tmp_path))

    assert len(results["failed"]) == 1
    assert results["failed"][0]["building_id"] == "2-23"
    assert len(results["succeeded"]) == 1


@patch("scripts.generate_eagle_cove_reports.report_builder")
@patch("scripts.generate_eagle_cove_reports.geometry")
@patch("scripts.generate_eagle_cove_reports.arcgis_client")
def test_only_flag_generates_a_single_building(mock_client, mock_geometry, mock_report_builder, tmp_path):
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {
        "features": [_ha_feature("2-23", "CEM-II-71-1AM"), _ha_feature("2-1", "CEM-II-109-1AM")],
    }
    parcel = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_feature_by_property.return_value = parcel
    mock_geometry.find_nearest_feature_within.return_value = None
    mock_report_builder.compute_report.return_value = {
        "parcel_acres": 0.5, "building_sqft": None, "in_wui_zone": None,
        "fire_station_distance_mi": None, "fire_station_name": None,
        "historical_fires": [], "site_slope_building_deg": None, "site_slope_parcel_deg": None,
        "map_image_path": None, "elevation_image_path": None,
        "zones_map_image_path": None, "streetview_image_path": None,
        "streetview_status": None, "notes": [],
    }

    with patch("scripts.generate_eagle_cove_reports.render_report_html", return_value="<html></html>"):
        results = batch.generate_all(output_root=str(tmp_path), only_building_id="2-23")

    assert len(results["succeeded"]) == 1
    assert results["succeeded"][0] == "2-23"
    assert not (tmp_path / "2-1").exists()


@patch("scripts.generate_eagle_cove_reports.report_builder")
@patch("scripts.generate_eagle_cove_reports.geometry")
@patch("scripts.generate_eagle_cove_reports.arcgis_client")
def test_dry_run_never_calls_compute_report(mock_client, mock_geometry, mock_report_builder, tmp_path):
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {"features": [_ha_feature("2-23", "CEM-II-71-1AM")]}
    parcel = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    mock_geometry.find_feature_by_property.return_value = parcel
    mock_geometry.find_nearest_feature_within.return_value = None

    with patch("scripts.generate_eagle_cove_reports.render_report_html", return_value="<html></html>"):
        results = batch.generate_all(output_root=str(tmp_path), dry_run=True)

    mock_report_builder.compute_report.assert_not_called()
    assert len(results["succeeded"]) == 1


@patch("scripts.generate_eagle_cove_reports.report_builder")
@patch("scripts.generate_eagle_cove_reports.geometry")
@patch("scripts.generate_eagle_cove_reports.arcgis_client")
def test_parcel_fallback_to_point_in_polygon_is_used_when_parcel_id_match_fails(mock_client, mock_geometry, mock_report_builder, tmp_path):
    # Safety-critical ordering: ParcelID exact match is tried first; point-in-polygon is
    # only a fallback, and when it's the one that succeeds, ITS geometry must be what
    # actually gets used for the report — not silently dropped.
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {"features": [_ha_feature("2-23", "CEM-II-71-1AM")]}
    fallback_parcel = {"geometry": {"type": "Polygon", "coordinates": [[[9, 9]]]}}
    mock_geometry.find_feature_by_property.return_value = None
    mock_geometry.find_containing_feature.return_value = fallback_parcel
    mock_geometry.find_nearest_feature_within.return_value = None
    mock_geometry.find_largest_feature_within.return_value = None
    mock_report_builder.compute_report.return_value = {
        "parcel_acres": 0.5, "building_sqft": None, "in_wui_zone": None,
        "fire_station_distance_mi": None, "fire_station_name": None,
        "historical_fires": [], "site_slope_building_deg": None, "site_slope_parcel_deg": None,
        "map_image_path": None, "elevation_image_path": None,
        "zones_map_image_path": None, "streetview_image_path": None,
        "streetview_status": None, "notes": [],
    }

    with patch("scripts.generate_eagle_cove_reports.render_report_html", return_value="<html></html>"):
        results = batch.generate_all(output_root=str(tmp_path))

    assert results["succeeded"] == ["2-23"]
    args, kwargs = mock_report_builder.compute_report.call_args
    assert args[2] == fallback_parcel["geometry"]


@patch("scripts.generate_eagle_cove_reports.report_builder")
@patch("scripts.generate_eagle_cove_reports.geometry")
@patch("scripts.generate_eagle_cove_reports.arcgis_client")
def test_building_fallback_to_largest_in_parcel_is_used_when_nearest_fails(mock_client, mock_geometry, mock_report_builder, tmp_path):
    # Safety-critical ordering: nearest-to-point is tried first (this development can have
    # multiple buildings per parcel); largest-in-parcel is only a fallback, and when it's
    # the one that succeeds, ITS geometry must be what actually gets used.
    mock_client.get_access_token.return_value = "fake-token"
    mock_client.fetch_all_features.return_value = {"features": [_ha_feature("2-23", "CEM-II-71-1AM")]}
    parcel = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}
    fallback_building = {"geometry": {"type": "Polygon", "coordinates": [[[7, 7]]]}}
    mock_geometry.find_feature_by_property.return_value = parcel
    mock_geometry.find_nearest_feature_within.return_value = None
    mock_geometry.find_largest_feature_within.return_value = fallback_building
    mock_report_builder.compute_report.return_value = {
        "parcel_acres": 0.5, "building_sqft": 2000, "in_wui_zone": None,
        "fire_station_distance_mi": None, "fire_station_name": None,
        "historical_fires": [], "site_slope_building_deg": None, "site_slope_parcel_deg": None,
        "map_image_path": None, "elevation_image_path": None,
        "zones_map_image_path": None, "streetview_image_path": None,
        "streetview_status": None, "notes": [],
    }

    with patch("scripts.generate_eagle_cove_reports.render_report_html", return_value="<html></html>"):
        results = batch.generate_all(output_root=str(tmp_path))

    assert results["succeeded"] == ["2-23"]
    args, kwargs = mock_report_builder.compute_report.call_args
    assert args[3] == fallback_building["geometry"]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_generate_eagle_cove_reports.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'scripts.generate_eagle_cove_reports'`

- [ ] **Step 3: Implement `scripts/generate_eagle_cove_reports.py`**

(`scripts/` already works as an implicit namespace package with no `__init__.py` — confirmed by the existing `tests/test_filter_building_footprints.py`, which already does `from scripts.filter_building_footprints import ...`. Don't add an `__init__.py`; it isn't needed and isn't this codebase's existing pattern.)

```python
import argparse
import json
import os

import arcgis_client
import config
import geometry
import report_builder
from app import app


def render_report_html(building_id, attrs, lat, lon, computed, output_dir):
    normalized_attrs = dict(attrs)
    total_score = report_builder._total_score(normalized_attrs)
    normalized_attrs["score_tot"] = total_score
    header = report_builder._build_header_view(normalized_attrs)
    identification_rows = report_builder._build_identification_rows(normalized_attrs, lat, lon)
    assessment_groups = report_builder._build_assessment_groups(
        normalized_attrs,
        assessment_groups=report_builder.EAGLE_COVE_ASSESSMENT_GROUPS,
        attribute_labels=report_builder.EAGLE_COVE_ATTRIBUTE_LABELS,
        field_recommendations=report_builder.EAGLE_COVE_FIELD_RECOMMENDATIONS,
        severity_scale_fields=report_builder.EAGLE_COVE_SEVERITY_SCALE_FIELDS,
        inverted_fields=report_builder.EAGLE_COVE_INVERTED_FIELDS,
    )
    score_breakdown = report_builder._build_score_breakdown(
        normalized_attrs, total_score, assessment_groups=report_builder.EAGLE_COVE_ASSESSMENT_GROUPS,
    )
    risk_rate = normalized_attrs.get("risk_rate")

    report_view = {
        "parcel_acres": computed["parcel_acres"],
        "building_sqft": computed["building_sqft"],
        "map_image_url": computed["map_image_path"],
        "elevation_image_url": computed["elevation_image_path"],
        "zones_map_image_url": computed["zones_map_image_path"],
        "streetview_image_url": computed["streetview_image_path"] if computed["streetview_status"] == "OK" else None,
        "streetview_status": computed["streetview_status"],
        "generated_at": None,
        "in_wui_zone": computed["in_wui_zone"],
        "fire_station_distance_mi": computed["fire_station_distance_mi"],
        "fire_station_name": computed["fire_station_name"],
        "historical_fires": computed["historical_fires"],
        "site_slope_building_deg": computed["site_slope_building_deg"],
        "site_slope_parcel_deg": computed["site_slope_parcel_deg"],
    }
    wui_row = report_builder._wui_zone_row(report_view)
    if identification_rows and wui_row:
        identification_rows.append(wui_row)
    fire_station_row = report_builder._fire_station_row(report_view)
    if identification_rows and fire_station_row:
        identification_rows.append(fire_station_row)
    if identification_rows:
        identification_rows.extend(report_builder._slope_rows(report_view))
        identification_rows.append(report_builder._wind_exposure_row())
    historical_fire_rows = report_builder._historical_fire_rows(report_view)

    with app.test_request_context():
        from flask import render_template
        return render_template(
            "index.html",
            is_export=True,
            report_assets={name: f"images/{name}" for name in report_builder.REPORT_ASSET_FILENAMES},
            header=header,
            identification_rows=identification_rows,
            assessment_groups=assessment_groups,
            score_breakdown=score_breakdown,
            report=report_view,
            risk_rate=risk_rate,
            total_score=total_score,
            historical_fire_rows=historical_fire_rows,
            assessor_notes=normalized_attrs.get("recommendations"),
        )


def generate_all(output_root="export/eagle_cove", only_building_id=None, dry_run=False):
    succeeded = []
    failed = []

    token = arcgis_client.get_access_token(config.WILDWOODRISK_CLIENT_ID, config.WILDWOODRISK_CLIENT_SECRET)
    result = arcgis_client.fetch_all_features(token, config.EAGLE_COVE_HA_LAYER_URL, where="1=1")
    features = result["features"]

    for i, feature in enumerate(features, 1):
        attrs = feature["attributes"]
        building_id = attrs["BuildingID"]
        if only_building_id is not None and building_id != only_building_id:
            continue

        try:
            lat, lon = feature["geometry"]["y"], feature["geometry"]["x"]
            output_dir = os.path.join(output_root, building_id)
            image_dir = os.path.join(output_dir, "images")

            parcel = geometry.find_feature_by_property(
                config.PARCELS_GEOJSON_PATH, "PARCEL_ID", attrs["ParcelID"]
            )
            if parcel is None:
                parcel = geometry.find_containing_feature(lat, lon, config.PARCELS_GEOJSON_PATH)
            if parcel is None:
                raise RuntimeError(f"no parcel found for ParcelID={attrs['ParcelID']!r}")

            building = geometry.find_nearest_feature_within(
                parcel["geometry"], lat, lon, config.EAGLE_COVE_FOOTPRINTS_GEOJSON_PATH
            )
            if building is None:
                building = geometry.find_largest_feature_within(
                    parcel["geometry"], config.EAGLE_COVE_FOOTPRINTS_GEOJSON_PATH
                )

            os.makedirs(image_dir, exist_ok=True)

            if dry_run:
                computed = {
                    "parcel_acres": None, "building_sqft": None, "in_wui_zone": None,
                    "fire_station_distance_mi": None, "fire_station_name": None,
                    "historical_fires": [], "site_slope_building_deg": None, "site_slope_parcel_deg": None,
                    "map_image_path": None, "elevation_image_path": None,
                    "zones_map_image_path": None, "streetview_image_path": None,
                    "streetview_status": None, "notes": ["dry run: images/lookups skipped"],
                }
            else:
                computed = report_builder.compute_report(
                    lat, lon, parcel["geometry"], building["geometry"] if building else None, image_dir,
                )
                report_builder.copy_report_assets(image_dir)

            html = render_report_html(building_id, attrs, lat, lon, computed, output_dir)
            with open(os.path.join(output_dir, "index.html"), "w", encoding="utf-8") as f:
                f.write(html)

            succeeded.append(building_id)
            print(f"[{i}/{len(features)}] BuildingID {building_id} -> {output_dir}/ (ok)")
        except Exception as exc:
            failed.append({"building_id": building_id, "error": str(exc)})
            print(f"[{i}/{len(features)}] BuildingID {building_id} (failed: {exc})")

    print(f"\n{len(succeeded)} succeeded, {len(failed)} failed.")
    if failed:
        print("Failed:", json.dumps(failed, indent=2))

    return {"succeeded": succeeded, "failed": failed}


def main():
    parser = argparse.ArgumentParser(description="Generate a property report per BuildingID for the Eagle Cove development.")
    parser.add_argument("--only", dest="only_building_id", default=None, help="Generate a single BuildingID instead of all 55.")
    parser.add_argument("--dry-run", action="store_true", help="Resolve parcel/building geometry and render HTML but skip paid image API calls.")
    parser.add_argument("--output-root", default="export/eagle_cove", help="Directory to write per-building report folders into.")
    args = parser.parse_args()

    generate_all(output_root=args.output_root, only_building_id=args.only_building_id, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_generate_eagle_cove_reports.py -v`
Expected: 6 passed.

- [ ] **Step 5: Run the full suite**

Run: `pytest -q`
Expected: all pass.

- [ ] **Step 6: Commit**

```bash
git add scripts/generate_eagle_cove_reports.py tests/test_generate_eagle_cove_reports.py
git commit -m "feat: add scripts/generate_eagle_cove_reports.py batch script"
```

---

### Task 11: Dry-run verification against the real 55 records (no paid API calls, no cost)

This is the "build now, run later" checkpoint — it proves the real `wildwoodrisk` auth, the real `EagleMountainsHA` fetch, and the real parcel/footprint resolution work end-to-end for all 55 buildings, without spending any Azure Maps / Google Street View / GPXZ quota.

**Files:** none (verification only)

- [ ] **Step 1: Run the dry-run for all 55 buildings**

```bash
python3 scripts/generate_eagle_cove_reports.py --dry-run --output-root /tmp/eagle_cove_dry_run
```
Expected: a line per `BuildingID` ending in `(ok)` or `(failed: ...)`, and a final summary line `N succeeded, M failed.`

- [ ] **Step 2: Investigate any failures**

If any building shows `(failed: no parcel found for ParcelID=...)`, check whether that `ParcelID` exists in `data/Parcels_Summit_County-1708208589039504075.geojson` — a genuinely missing parcel is a data gap to report back, not a code bug. Any other failure (a traceback, an import error) is a real bug — fix it and re-run Step 1 before proceeding.

- [ ] **Step 3: Spot-check one real (non-dry-run) building**

Once the dry run is clean, generate exactly one real report to confirm the paid-API path also works end-to-end, spending the absolute minimum quota:

```bash
python3 scripts/generate_eagle_cove_reports.py --only 2-23
```
Expected: `[1/1] BuildingID 2-23 -> export/eagle_cove/2-23/ (ok)`. Open `export/eagle_cove/2-23/index.html` in a browser and confirm it renders like the existing single-property export, with real map/elevation/zones/street-view images.

- [ ] **Step 4: Report back to the user**

Do not run the full batch (all 55, real APIs) — that's a separate, explicit decision for the user to make given the API cost, per the design's "build now, run later" decision. Report the dry-run and single-building results and let the user decide when to run the full batch.

---

## Self-review notes

- **Spec coverage:** all decisions from the spec are implemented — additive parallel workflow (Tasks 1-2, 10 don't touch the existing UI), shared `report_builder.py` (Tasks 5-7), `ParcelID`-exact-match parcel lookup (Task 10's `generate_all`, falling back to `find_containing_feature`), nearest-footprint-within-parcel building lookup (Task 4, used in Task 10), field mapping with the roof-polarity fix (Task 8), CLI script with `--only`/`--dry-run` (Task 10), all 55 included regardless of `Status` (Task 10 has no status filter), build-now-run-later (Task 11 stops short of the full live batch).
- **Placeholder scan:** no TBD/TODO; every step has complete code or an exact command with expected output.
- **Type/name consistency:** `compute_report`'s return dict keys are used identically in `app.py` (Task 6) and `render_report_html` (Task 10). `EAGLE_COVE_*` names are spelled identically everywhere they're referenced (Tasks 8, 10). Verified the `_build_assessment_groups`/`_build_score_breakdown` parameter names added in Task 8 match how Task 10 calls them.
