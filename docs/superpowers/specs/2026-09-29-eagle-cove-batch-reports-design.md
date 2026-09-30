# Eagle Cove Batch Property Reports (wildwoodrisk / EagleMountainsHA)

## Context

The user asked for reports to be generated "from the Eagle Mountain map," one per `BuildingID`. Investigation showed this isn't the city of Eagle Mountain, UT — it's a subdivision on Eagle Cove Dr in Park City (Summit County), tracked in a separate ArcGIS Online org called `wildwoodrisk` (distinct from the org the existing single-property demo uses). The web map (`item 2d9e44dc56e34de6b97a190d9cd6eb45`) resolves to 8 operational layers; the relevant one is `EagleMountainsHA` (55 point records), a schema cousin of the existing `Home_Assessments_F1` layer but with renamed fields, a `BuildingID` field, and no assessment data filled in yet (all score/`st_`/`z1_`/`z2_`/`z3_`/`ac_` fields are null across all 55 records — only identification fields are populated).

The user confirmed multiple buildings can share one parcel in this development, and every building needs its own report — parcel-level geometry must not be conflated with building-level geometry.

## Decisions (from brainstorming)

- **Additive, parallel workflow.** The existing single-property app (`DISPLAY_OBJECTID`, hardcoded sync filter, one index page, one export) is untouched. A new standalone CLI script handles the batch.
- **CLI script, not a web route.** 55 properties × several external API calls each is a poor fit for a synchronous Flask request.
- **Shared `report_builder.py` module.** The per-property computation logic (parcel acres, building sqft, WUI check, fire-station distance, site slope, historical fires, map/elevation/zones/street-view images) and the pure template-context builders (header, identification rows, assessment groups, score breakdown) move out of `app.py` into a new module that both the existing routes and the new script import. No duplicated logic.
- **Parcel lookup by exact `ParcelID` match**, not point-in-polygon, for this dataset only. Verified empirically: point-in-polygon against the local `Parcels_Summit_County` file returns the *wrong* parcel for these tightly-packed townhome lots (found `CEM-III-5` at 29 Gallivan Ct instead of `CEM-II-71-1AM` at 2691 Eagle Cove Dr for the same coordinates), while exact `ParcelID` match against the same file's `PARCEL_ID` field is correct. The existing single-property Flask flow keeps using point-in-polygon (`find_containing_feature`) — it isn't broken for that one demo address, so it isn't changed.
- **Building footprint lookup by nearest-point-within-parcel**, not "largest footprint in parcel." Verified empirically: of 55 test parcels, 1 already has 2 separate building footprint polygons inside its boundary. `geometry.find_largest_feature_within` would return the same (largest) footprint for every building sharing that parcel — wrong for a project where multiple buildings share parcels. A new function picks the footprint nearest to that specific `BuildingID`'s own lat/lon point instead.
- **Field-name remapping for the new schema is done now**, even though it isn't visibly testable today (no records have assessment data yet), so reports are correct the moment assessors start filling in `EagleMountainsHA`. Mapping is derived from ArcGIS field aliases and coded-value domains (authoritative), not guessed from name similarity.
- **All 55 `BuildingID`s are included**, regardless of `Status` (`Scheduled` / `Assessment Complete` / `Report Sent`).
- **Build now, run later.** All code below gets written and unit-tested, but the batch script is not executed against the live 55 records in this pass — that means 55× calls to paid APIs (Azure Maps, Google Street View, GPXZ elevation), which the user wants to hold off on until the code has been verified more cheaply (via `--dry-run` / `--only`).

## Config changes

`.env` (already added):
```
WILDWOODRISK_CLIENT_ID=...
WILDWOODRISK_CLIENT_SECRET=...
```

`config.py` — new **optional** settings (`.get()`, not `[...]`, so existing setups without these keys don't break):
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
`arcgis_client.py` needs no changes — `get_access_token`/`fetch_all_features` already take `client_id`/`client_secret`/`layer_url` as parameters, with no org-specific coupling.

## Building footprint data

Regenerate an Eagle Cove-specific extract (does not touch the existing `data/building_footprints_extract.geojson`, which stays scoped to the single demo property):
```
python3 scripts/filter_building_footprints.py data/Utah.geojson data/building_footprints_eagle_cove.geojson --lat 40.68411 --lon -111.4993 --radius-deg 0.006
```
Verified this radius/center yields 154 candidate footprint polygons, enough to cover the development.

## `geometry.py` changes

Two new functions, additive (existing functions/behavior untouched):

```python
def find_feature_by_property(geojson_path, property_name, value):
    """Return the first feature whose properties[property_name] == value, or None."""
```

```python
def find_nearest_feature_within(parcel_geometry, lat, lon, footprints_geojson_path):
    """Among footprint features intersecting parcel_geometry, return the one whose
    centroid is closest to (lat, lon). Returns None if none intersect."""
```

The batch script uses `find_feature_by_property` for parcel lookup (by `ParcelID`) and `find_nearest_feature_within` for building lookup, falling back to `find_containing_feature`/`find_largest_feature_within` respectively only if the primary lookup finds nothing.

## `report_builder.py` (new module)

Extracted from `app.py`:

- `compute_report(lat, lon, parcel_geometry, building_geometry, image_dir)` — the WUI/fire-station/site-slope/historical-fires/image-rendering block currently inline in `generate_report()` (`app.py:653-774`), parameterized on `image_dir` instead of the hardcoded `GENERATED_DIR`. Reads API keys/URLs from `config` directly via `import config`, same as every other module in this codebase — not dependency-injected, to match existing style. Returns a dict (`parcel_acres`, `building_sqft`, `in_wui_zone`, `fire_station_distance_mi`, `fire_station_name`, `historical_fires` (list, not JSON string), `site_slope_building_deg`, `site_slope_parcel_deg`, `map_image_path`/`elevation_image_path`/`zones_map_image_path`/`streetview_image_path` (all `"images/<filename>"`-relative), `streetview_status`, `notes`). Same fail-soft try/except-per-lookup pattern as today — no behavior change for the existing route, just relocated and parameterized.
- `copy_report_assets(dest_images_dir)` — generalized from `app.py`'s `_copy_report_assets`, copies the shared branding images (`REPORT_ASSET_FILENAMES`) into any target directory instead of only `EXPORT_DIR`.
- Pure template-context builders moved as-is (behavior unchanged, just relocated and un-underscored as the module's public API): `build_header_view`, `build_identification_rows`, `build_assessment_groups`, `build_score_breakdown`, `wui_zone_row`, `fire_station_row`, `wind_exposure_row`, `historical_fire_rows`, `slope_rows`, `total_score`, plus the constants they depend on (`ASSESSMENT_GROUPS`, `ATTRIBUTE_LABELS`, `FIELD_RECOMMENDATIONS`, `SEVERITY_SCALE_FIELDS`, `TEXT_FIELDS`, `SCORE_COMPONENT_FIELDS`, scoring rubrics).
- **New**: the field-mapping constants above are duplicated as a second schema-specific set for `EagleMountainsHA` (see mapping table below) — `EAGLE_COVE_ASSESSMENT_GROUPS`, `EAGLE_COVE_ATTRIBUTE_LABELS`, `EAGLE_COVE_FIELD_RECOMMENDATIONS`, `EAGLE_COVE_SEVERITY_SCALE_FIELDS`, `EAGLE_COVE_BINARY_INVERTED_FIELDS = {"st_roof_intact"}`. `build_assessment_groups`/`build_score_breakdown`/etc. take the group/label/recommendation tables as parameters (defaulting to the existing `Home_Assessments_F1` ones) rather than reading module-level globals directly, so the same functions serve both schemas without duplicating logic — only the data tables differ.
- A new small helper renders the layer-native `recommendations` free-text field (when present and non-null) as an additional "Assessor Notes" block appended after the auto-generated per-item recommendations.

`app.py` changes: `generate_report()`'s body becomes: resolve parcel/building (unchanged), call `report_builder.compute_report(...)`, then `db.save_report(...)` with the returned dict (JSON-encoding `historical_fires` for storage, matching today). `_build_page_context`, `_build_report_view`, and friends import from `report_builder` instead of defining locally.

## Field mapping: `Home_Assessments_F1` → `EagleMountainsHA`

Derived from ArcGIS field aliases and coded-value domains (`ac_slope_score`'s `SlopeScore` domain, `st_*`/`z1_*`/`z2_*`/`z3_*` fields' `YesNo` or `Score123` domains) — not from name similarity.

| Old field | New field | Domain | Notes |
|---|---|---|---|
| `ac_encroach` | `ac_driveway_encroach` | YesNo | same meaning |
| `ac_overhang` | `ac_slope_score` | SlopeScore (0-3, degree bands) | same meaning (assessor's eyeballed slope bucket — separate from the DEM-computed `site_slope_*_deg` values) |
| `ac_address` | `ac_hydrant_far` | YesNo | same meaning |
| `st_gutters` | `st_gutters_debris` | YesNo | same meaning |
| `st_roofgood` | `st_roof_intact` | YesNo | **polarity flipped** — old `1`="bad roof" (risk); new `1`="roof IS intact" (no risk). Risk flagged when `value == 0`. |
| `st_valleys` | `st_roof_valleys_litter` | YesNo | same meaning |
| `st_garagegap` | `st_garage_gaps` | YesNo | same meaning |
| `st_wallstore` | `st_wall_storage` | YesNo | same meaning |
| `st_cushions` | `st_patio_cushions` | YesNo | same meaning |
| `st_leafhome` | `st_leaves_against` | YesNo | same meaning |
| `st_openings` | `st_openings_unsealed` | YesNo | same meaning |
| *(none)* | `st_vents_no_screen` | YesNo | **new check**, new recommendation: "Install 1/8-inch metal mesh screens on all attic, foundation, and eave vents to block ember intrusion." |
| `z1_mulch` | `z1_mulch` | YesNo | unchanged name, unchanged meaning |
| `z1_comb_veg` | `z1_comb_landscape` | Score123 (0-3) | same meaning, renamed |
| `z1_firewood` | `z1_firewood` | **YesNo** | unchanged name; **reclassified binary** (old code treated as 0-3 severity) |
| `z1_meter_comb` | `z1_meter_comb` | YesNo | unchanged |
| `z1_fence_att` | `z1_fence_attached` | YesNo | same meaning |
| `z1_underdeck` | `z1_underdeck_storage` | YesNo | same meaning |
| `z2_denseveg` | `z2_denseveg` | Score123 | unchanged |
| `z2_ladder` | `z2_ladder` | **YesNo** | unchanged name; **reclassified binary** (old code treated as 0-3 severity) |
| `z2_crowns` | `z2_crowns` | Score123 | unchanged |
| `z2_eavesveg` | `z2_eaves_shrubs` | Score123 | same meaning, renamed |
| `z2_firewood` | `z2_firewood` | **YesNo** | unchanged name; **reclassified binary** (old code treated as 0-3 severity) |
| `z2_deadtrees` | `z2_deadtrees` | Score123 | unchanged |
| `z3_contveg` | `z3_contveg` | Score123 | unchanged |
| `z3_deadwoody` | `z3_deadwoody` | Score123 | unchanged |
| `z3_stressed` | `z3_stressed` | Score123 | unchanged |

Aggregate fields (`score_z1`, `score_z2`, `score_z3`, `score_str`, `score_acc`, `score_tot`, `risk_rate`) are unchanged in name and role — they're populated by the assessor's form/service, independent of the item-level mapping above. `Status` and `recommendations` are new fields with no old equivalent (see above).

## `scripts/generate_eagle_cove_reports.py` (new CLI script)

1. Authenticate to `wildwoodrisk` via `arcgis_client.get_access_token(config.WILDWOODRISK_CLIENT_ID, config.WILDWOODRISK_CLIENT_SECRET)`.
2. Fetch all `EagleMountainsHA` records via `arcgis_client.fetch_all_features(token, config.EAGLE_COVE_HA_LAYER_URL, where="1=1")`.
3. For each record (wrapped in its own try/except — one failure logs and continues, never aborts the batch):
   - Read `lat, lon` from the feature geometry, `attrs = feature["attributes"]`, `building_id = attrs["BuildingID"]`.
   - Resolve parcel: `geometry.find_feature_by_property(config.PARCELS_GEOJSON_PATH, "PARCEL_ID", attrs["ParcelID"])`, falling back to `find_containing_feature` if not found.
   - Resolve building: `geometry.find_nearest_feature_within(parcel["geometry"], lat, lon, config.EAGLE_COVE_FOOTPRINTS_GEOJSON_PATH)`, falling back to `find_largest_feature_within` if not found; `None` (with a note) if still nothing.
   - `output_dir = f"export/eagle_cove/{building_id}"`, `image_dir = f"{output_dir}/images"`.
   - `report = report_builder.compute_report(lat, lon, parcel["geometry"], building["geometry"] if building else None, image_dir, config)` (skipped under `--dry-run`, which still resolves parcel/building/field-mapping but writes placeholder/no images).
   - `report_builder.copy_report_assets(image_dir)`.
   - Build header/identification-rows/assessment-groups/score-breakdown/historical-fire-rows using the `EAGLE_COVE_*` mapping tables.
   - Render `templates/index.html` via `from app import app` + `app.test_request_context()` (not just `app.app_context()` — the template calls `get_flashed_messages()` and `url_for(...)` for the Sync/Generate/Export buttons, both of which need an active request context, not just an app context) with `is_export=True`, write to `{output_dir}/index.html`.
4. Print one progress line per property (`[N/55] BuildingID <id> -> export/eagle_cove/<id>/ (ok)` or `(failed: <reason>)`), and a final summary count of succeeded/failed.

Flags: `--only BUILDING_ID` (single property), `--dry-run` (skip paid image API calls, everything else runs — for verifying parcel/building resolution and field mapping against all 55 without cost).

## Testing

- Existing `tests/test_app.py`/`tests/test_geometry.py` coverage must keep passing — patch targets and imports get updated to point at `report_builder` where functions moved, but no behavior changes for the existing single-property flow.
- New `tests/test_geometry.py` cases for `find_feature_by_property` and `find_nearest_feature_within` (found/not-found/multiple-candidates-picks-nearest), same fixture style as neighboring tests.
- New `tests/test_report_builder.py` (or extend `test_app.py`) for the `EAGLE_COVE_*` field mapping — explicit cases for the `st_roof_intact` polarity inversion and the reclassified binary fields, so a future refactor can't silently flip them back.
- New `tests/test_generate_eagle_cove_reports.py` (or similar) for the batch script's orchestration: correct per-`BuildingID` output paths, one simulated per-property failure doesn't stop the others, `--dry-run` skips image API calls. All network/API calls mocked — no test hits the real `wildwoodrisk` API or the paid image APIs.

## Out of scope

- Generalizing the main app's UI to be multi-property (explicitly deferred — parallel workflow was chosen over rework).
- Filtering by `Status` — all 55 are included regardless.
- Actually running the batch against the live 55 records / paid APIs — that's a separate, explicit go-ahead after this code is reviewed and spot-checked with `--only`/`--dry-run`.
- Changes to the existing `Home_Assessments_F1` single-property flow's parcel lookup (point-in-polygon) — it isn't broken for that address, so it isn't touched.
