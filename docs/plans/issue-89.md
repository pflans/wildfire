# Apply saved report edits to the report output
status: approved
audit: required (changes the values on the rendered report, export, and summary sheet)
issue: #89 (epic #22)

## Decision
Overrides apply at generation: each new version snapshots the report's saved overrides in `report_versions.overrides_json`, and the render path and summary sheet apply that snapshot. Recorded as D7 in `docs/architecture/report-management-app.md`. Rejected: applying the current overrides at render time, because it changes old, immutable versions on every edit.

## Steps
1. Migration 3 adds `report_versions.overrides_json`. `db._insert_version` fills it from `report_overrides` in the same transaction.
2. `report_fields.apply(overrides, attrs, report)` returns copies with "attributes" fields in attrs and "version" fields in the report view; annotation and unknown fields are skipped.
3. `report_render.version_bundle` applies the version's snapshot before `build_context`, so the preview, HTML and PDF export, and batch zip all show it. The total score, breakdown and recommendations are recomputed from the result.
4. `db.list_batch_summary_rows` returns the latest version's snapshot; `summary_sheet.batch_summary` applies it.
5. Update the README, API descriptions (and generated OpenAPI types), the editor banner, and the docstrings that say overrides are not applied.

## Done criteria
- After an edit and a regeneration, the preview, PDF, HTML export, and summary sheet show the edited values, and the total score follows an edited score (tests in `test_export_api.py`, `test_summary_sheet.py`, `test_report_render.py`).
- Older versions render as before (tests).
- Full test suite passes.
