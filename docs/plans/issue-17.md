# Report editor
status: approved
audit: not required (no change to report generation, rendering, the template, or grounding; the API only describes the existing field validators)
issue: #17 (sub-issues #61 to #64, epic #22)

## Open questions (defaults taken; confirm on the PR)
- **Q1. Overrides in the rendered report.** Earlier plans (#8, #16) say "#17 switches render and export together", but #17 was split into four frontend sub-issues and none of them asks for it. Applying overrides to output changes report generation, needs a per-version snapshot of the overrides (so old versions keep rendering as they were), and needs a grounding audit. **Default:** out of scope here, as a follow-up. The editor says so in plain words: edits are kept on every regeneration, but the preview and export do not show them yet. The "Regenerate" prompt after a save stays (#64), because the follow-up makes it meaningful without UI changes.
- **Q2. PR size.** CLAUDE.md limits PRs to 500 changed lines, and the whole editor is about 1,250. **Default:** four stacked PRs, one per sub-issue (#61 to #64), each based on the one before.
- **Q3. Where validation rules come from.** The API returns each field's `kind` but not its limits (slope 0 to 90, text length, and so on). **Default:** add `min`, `max`, `min_length`, `max_length` to each entry of `fields`, read from the registry's marshmallow validators, so the form validates with the same limits as the server and nothing is duplicated in TypeScript.

## Goal
Replace the `/reports/:id/edit` placeholder with the editor in wireframe `docs/ux/wireframes/03-report-editor.html`: a form generated from the report's `fields`, client validation, save through `PATCH /api/v1/reports/{id}`, cancel, an "Edited" marker with the source value and "Reset to source", a guard against leaving with unsaved changes, and a prompt to regenerate after saving edits that affect the report.

## Out of scope
- Applying overrides to the rendered report and export (Q1).
- "Edited only" filter, the computed Total row, and per-field source descriptions ("From WUI layer"): the wireframe shows them, but the sub-issues do not ask for them and the API has no per-field source text.
- History tab (#19), regenerate dialog with re-sync (#18), permissions (#12).

## Design

### Backend
- `report_fields.constraints(spec)`: `{min, max, min_length, max_length}` from the spec's `Range` and `Length` validators (None when absent).
- `FieldValueSchema` gets those four nullable keys; `_detail` fills them. Regenerate `frontend/openapi.json` and `schema.d.ts`.

### Frontend (`pages/report/editor/`)
- `fields.ts`: grouping (Scores: attribute fields that are not text; Property: version fields; Narrative: text fields), the input string for a value, and `parseField(field, input)` that returns the typed value or an error message (number, whole number, range, length, required for `string`).
- `ReportEditPage.tsx`: loads `getReport`. Drafts are the input strings the user changed. A draft that parses to the current value is not a change. Validation runs on blur and on save. Save sends only changed fields; a 422 maps `details.json.overrides.<field>` to the field. Cancel discards drafts and returns to the detail page. "Save and regenerate" saves, posts `regenerateReport` (`resync: false`), and opens the detail page, which shows the job.
- Edited fields: purple row, "Edited" tag, "Source value ~~x~~ · edited by who on when", and "Reset to source", which saves `null` for that field at once. Unsaved fields show an "Unsaved" tag.
- Unsaved changes: `useBlocker` asks "Discard N unsaved changes?" in a modal; `beforeunload` covers closing the tab.
- After a save that changed a field shown in the report (any origin but `annotation`), a snackbar says "Saved. Regenerate to update the report." with a Regenerate button. Saving only internal notes says "Saved."
- Archived report: the form is read-only and a banner says to restore it first.
- `ReportTabs`: "Preview" and "Edit fields" (with the edit count) on both report pages, as in the wireframes.

## Steps
1. Editor 1/4 (#61): tabs, field grouping, the form with current values — files: frontend/src/pages/report/editor/*, ReportTabs.tsx, routes.tsx, pages.tsx, app.css
2. Editor 2/4 (#62): limits in the API (report_fields.py, api/reports.py, spec and types), validation, save, cancel, server errors.
3. Editor 3/4 (#63): Edited marker and Reset to source.
4. Editor 4/4 (#64): unsaved-changes guard and regenerate prompt.

## Done criteria
- [ ] `GET /api/v1/reports/{id}` gives each field `min`, `max`, `min_length`, `max_length` matching the registry (slope 0 to 90, acres min 0, text max 10000, station name 1 to 200, scores none).
- [ ] The editor shows every field in `fields` with its current value, grouped, with an input that follows `kind`.
- [ ] Invalid input shows a message under the field and blocks Save; a 422 from the server shows on its field.
- [ ] Save sends only changed fields, shows the saved values, and persists them (the API keeps overrides across regeneration, #8). Cancel discards the drafts.
- [ ] Overridden fields show "Edited", the source value, and "Reset to source", which PATCHes `null` and shows the source value again.
- [ ] Navigating away with unsaved changes asks for confirmation; saving a field that affects the report offers Regenerate; saving only notes does not.
- [ ] Python tests, `npm test`, `lint`, `format:check`, `typecheck`, `check:api` pass.

## Risks
- Until the follow-up in Q1 lands, edited values show in the editor and the list but not in the preview or export. The editor and the PR say so.
