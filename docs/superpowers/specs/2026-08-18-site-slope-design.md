# Site Slope (Real DEM-Derived Degrees)

## Context

`todo.txt` has carried "Add real slope data for the site (degrees, via elevation/DEM API)" since an early planning session. The Findings and Scores rubric for "Site and Access" already has a slope-degree band baked in (`_SLOPE_BAND_RUBRIC` in `app.py`: <10°=0, 10-20°=1, 20-30°=2, >30°=3), but the field it scores (`ac_overhang`, labeled "Slope") is populated by the assessor's manual 0-3 entry in the synced ArcGIS attributes, not a real measurement. This spec adds an actual computed slope value, without touching that manual scoring field.

## Decisions (from brainstorming)

- **Additive, not a replacement.** `ac_overhang` and its scoring stay exactly as-is. The computed slope is new, separate, informational data.
- **Two numbers:** slope averaged across the building footprint, and slope averaged across the whole parcel.
- **Independent DEM fetch.** A dedicated small raster request (reusing the same GPXZ API and config resolution/pad already used for the hillshade image), not a byproduct of the big 1-mile terrain image.
- **Display:** two new rows in Property Info, alongside Wind Exposure / Fire Station Distance / Historical Fire Activity.

## `elevation.py` changes

New function:

```python
def compute_site_slope_degrees(parcel_geometry, building_geometry, api_key, resolution_m=1, pad_m=15):
    """Fetch a small DEM raster around the parcel and return average ground slope
    (degrees from horizontal) at the building footprint and across the whole
    parcel: (building_slope_deg, parcel_slope_deg). Either is None if there's no
    building geometry, or no DEM cells fall inside that shape."""
```

- Fetches via the existing `fetch_elevation_raster(bbox, resolution_m, api_key)` with `bbox = _bbox_with_padding(parcel_geometry, pad_m)` — the same helper `render_elevation_image` uses for its default (non-matched-scale) framing.
- Computes a per-pixel slope-in-degrees grid: `degrees(arctan(sqrt(dx² + dy²)))` where `dy, dx = np.gradient(elevation_m, resolution_m, resolution_m)`. This is a **new, separate** calculation from `hillshade()`'s internal `slope` variable — that one is `pi/2 - arctan(...)`, the complementary angle used for Lambertian shading, not slope-from-horizontal. Reusing it directly would silently produce the wrong (90°-off) number.
- Builds a lon/lat coordinate grid matching the raster's `(rows, cols)` shape and the same `origin="upper"` convention used elsewhere in this file (row 0 = top = max latitude).
- Masks the slope grid to each polygon via `matplotlib.path.Path(ring).contains_points(points)` (matplotlib is already a dependency here; no new one needed) and averages the masked cells with `np.nanmean`.
- Building mask uses `building_geometry["coordinates"][0]`; parcel mask uses `parcel_geometry["coordinates"][0]` — same ring-access pattern as the rest of this file.
- Returns `(None, parcel_slope)` if `building_geometry` is `None`; returns `None` for either value if its mask matches zero cells (shouldn't normally happen at 1m resolution for a real parcel/building, but guards against a degenerate tiny shape or an edge-of-raster clip).

## `app.py` changes

- In `generate_report()`, a new try/except block (same shape as the WUI/fire-station/historical-fire lookups already there) calls `elevation.compute_site_slope_degrees(parcel["geometry"], building["geometry"] if building else None, config.GPXZ_API_KEY, resolution_m=config.GPXZ_RESOLUTION_M, pad_m=config.GPXZ_PAD_M)`, catching failures into `notes` without blocking the rest of report generation.
- `db.save_report(...)` gets two new optional args: `site_slope_building_deg`, `site_slope_parcel_deg`.
- `_build_report_view` surfaces `report_row["site_slope_building_deg"]` / `report_row["site_slope_parcel_deg"]` into the report dict.
- New `_slope_rows(report)` (parallel to `_wind_exposure_row`/`_fire_station_row`), returning 0-2 rows:
  - `{"field": "Slope at Structure", "value": "24°", "is_text": True}` (omitted if `site_slope_building_deg` is `None`)
  - `{"field": "Slope Across Parcel", "value": "18° avg", "is_text": True}` (omitted if `site_slope_parcel_deg` is `None`)
  - Values rounded to the nearest whole degree.
- Wired into `_build_page_context` the same way the other Property Info additions are: append to `identification_rows` if present.

## `db.py` changes

- Two new nullable `REAL` columns on `property_reports`: `site_slope_building_deg`, `site_slope_parcel_deg`.
- Migration guard in `init_db` (same `ALTER TABLE ... ADD COLUMN` pattern as every other additive column in this table).
- `save_report(...)` gains the two new optional kwargs, threaded into the `INSERT ... ON CONFLICT DO UPDATE`.

## Testing

- `elevation.py`: unit tests for `compute_site_slope_degrees` using a synthetic tilted-plane DEM (elevation increasing linearly in one direction, giving a predictable, hand-computable slope in degrees) mocked via `fetch_elevation_raster`. Cases: building + parcel both present; no building geometry (`building_slope_deg is None`); flat DEM (slope ≈ 0° everywhere).
- `db.py`: store/retrieve, defaults-to-`None`-when-omitted, legacy-table-migration — same three-test shape as every other additive column here.
- `app.py`: unit tests for `_slope_rows` (both present, one missing, neither present); a `generate_report` integration test asserting the DB columns get populated and the lookup is called with the right args; a live-route test asserting both rows render in Property Info.

## Out of scope

- Slope *aspect* (downhill direction) — not requested, not added.
- Any change to `ac_overhang` or the existing Site and Access scoring/rubric.
