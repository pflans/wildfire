# Report management app: design system

Status: draft for stakeholder review. Issue #13.

The design system covers the app shell: navigation, tables, forms, status, charts, and feedback. It does not cover the report itself. The report keeps its own styling in `templates/index.html` and is shown as-is in an iframe (architecture D1).

The tokens and component styles live in [`wireframes/wireframe.css`](wireframes/wireframe.css). The frontend (#14) ports the CSS custom properties unchanged and builds one component per section there. [`00-design-system.html`](wireframes/00-design-system.html) shows every token and component on one page.

## Direction

The app follows Google Analytics and Material Design. It is a data tool used all day by a small team, so it should look like the tools they already know, not like a marketing site.

What that means in practice:

- White cards on a light grey background, separated by 1 px hairlines. No drop shadows on cards; shadows only on things that float (menus, dialogs, tooltips, snackbars).
- One accent colour, Google blue. Everything else is grey. Colour is spent on status and data, not decoration.
- Roboto everywhere, with regular (400) weight for titles. Hierarchy comes from size and grey level, not from bold or display fonts.
- Status is an icon plus a word in normal text colour. No coloured pills.
- Dashboards lead with scorecards (count tabs that filter), then a chart, then the table, in the same order as an Analytics report.

The app does not copy the report's orange or its fonts. The report is the deliverable and keeps its own brand; the app around it stays neutral so the report stands out in the preview.

## Colour

| Token | Value | Use |
|---|---|---|
| `--primary` | `#1a73e8` | Filled buttons, selected tab underline, selected scorecard, chart series |
| `--primary-text` | `#1967d2` | Links, outlined and text buttons (5.4:1 on white) |
| `--primary-hover` | `#1765cc` | Filled button hover |
| `--primary-tint` | `#e8f0fe` | Selected rows, selected nav item, applied filter chips, selection bar |
| `--ink` | `#202124` | Body text, status text |
| `--ink-soft` | `#5f6368` | Secondary text, table headers, icons |
| `--ink-faint` | `#80868b` | Disabled and placeholder only (3.7:1, not for body text) |
| `--line` / `--line-soft` | `#dadce0` / `#e8eaed` | Card borders / row dividers and chart grid |
| `--surface` / `--surface-alt` | `#ffffff` / `#f8f9fa` | Cards / app background |
| `--hover` | `#f1f3f4` | Row hover, search field, icon-button hover |
| `--ok` | `#1e8e3e` | Ready and succeeded icons |
| `--bad` / `--bad-text` | `#d93025` / `#c5221f` | Failed icons / error text |
| `--warn` / `--warn-text` | `#b06000` / `#925100` | Stale and unsaved icons / warning text on a tint |
| `--override` | `#8430ce` | A field edited by a user. Used for nothing else. |
| `--ok-bg`, `--warn-bg`, `--bad-bg`, `--info-bg` | `#e6f4ea`, `#fef7e0`, `#fce8e6`, `#e8f0fe` | Banner backgrounds only. Never on table rows. |

Every text colour passes WCAG AA (4.5:1) on its background; every status icon passes 3:1 on white.

## Typography

One family: Roboto, with Roboto Mono for IDs. Both are SIL OFL; the frontend bundles them (for example from `@fontsource-variable/roboto`) so no font service is called. The wireframes load copies from `wireframes/fonts/`.

| Role | Size / weight |
|---|---|
| Scorecard number | 28 / 400 |
| Page title | 22 / 400 |
| Card title | 16 / 400 |
| Section title | 16 / 500 |
| Body, buttons, inputs | 14 / 400 (buttons 500) |
| Table cells | 13 / 400 |
| Table headers, hints, sub-lines | 12 (headers 500) |
| IDs (ParcelID, BuildingID, job id) | Roboto Mono 12 |

Numbers in tables use tabular figures and are right-aligned.

## Spacing and shape

- 4 px base: `--s1` 4, `--s2` 8, `--s3` 12, `--s4` 16, `--s5` 24, `--s6` 32, `--s7` 48.
- Radius 8 px for cards and dialogs, 4 px for buttons and inputs. Chips use 8 px.
- Layout: 64 px top bar, 72 px navigation rail, 32 px page padding. Detail pages use a main column and a 320 to 340 px side column.
- Tables: 44 px header rows, 48 px body rows, 24 px left padding to line up with card titles.
- Minimum supported width is 1280 px (desktop office use). Below that, the side column stacks under the main column.

## Components

| Component | Notes |
|---|---|
| **Top bar** | Product mark and name, batch picker (scopes every page, like the Analytics property picker), large grey search field, help, account. |
| **Navigation rail** | Reports, Batches, Jobs. Icon over label; the selected item has a blue pill. Jobs shows a count of active jobs. |
| **Button** | Filled blue (one per view), outlined (grey border, blue text), text (blue text only). Destructive actions are red text buttons and always confirm. Icon buttons are 40 px circles. |
| **Scorecards** | A row of count tabs at the top of a card. Label with a status icon, big number, one-line context. The selected tab has a blue top line and drives the table filter. |
| **Chart** | Single-series columns or bars in `--primary`, 4 px rounded data ends, hairline grid, grey axis text, a hover tooltip, and a table view in the chart's overflow menu. See "Charts" below. |
| **Filter chips** | Applied filters are blue-tint chips with a remove icon. "Add filter" is a dashed chip. |
| **Segmented toggle** | Two or three options in one outlined control (for example "All fields / Edited only"). |
| **Data table** | Sortable headers (arrow on the sorted column), row checkboxes, a blue selection bar that replaces the toolbar when rows are selected, a totals row, row hover, and Analytics-style paging ("Rows per page 50 · 1–50 of 55 ‹ ›"). Failed rows show the error in red under the status. |
| **Status** | Icon plus text in `--ink`; only the icon is coloured. One per report status in `db.STATUSES`, plus Stale. Generating uses a rotating sync icon (static when reduced motion is set). |
| **Risk rating** | The rating word with a four-step meter in one blue hue, so it never reads as a status. |
| **Tag** | Small 20 px label for counts and flags: "2 edits" (purple), "Current" (blue), "Unsaved" (warning), neutral grey. |
| **Banner** | Tinted background, coloured icon, text in ink, text-button actions on the right. Error, warning, info, and a quiet grey variant. |
| **Progress** | 4 px linear bar for one job; 8 px segmented bar for a batch, with a legend. |
| **Field row** | Label, source hint, input. When edited: light purple background, purple left edge, "Edited" tag, struck-through source value, "Reset to source" text button. |
| **Timeline** | Round icon per event type, description, then "when · who". |
| **Comparison table** | Field, old value (grey, struck through), new value, change, reason. |
| **Dialog** | 512 px, 22 px title, text-button Cancel and filled primary action on the right. |
| **Snackbar** | Dark, bottom left, one text-button action. Used for completed background work. |
| **Preview frame** | Grey desk with the report iframe; version picker and "Open in new tab" above it. |

## Charts

- Single series, so no legend box; the chart title says what is plotted.
- Columns and bars are at most 24 px thick, square at the baseline, with 4 px rounded data ends.
- Grid and axes are 1 px `--line-soft` lines and `--ink-soft` 11 px labels.
- Label only the notable value (for example the peak). Everything else is in the tooltip and the table view.
- Text never uses the series colour.
- Status colours are not used for chart series. A segmented progress bar is the one exception, because its segments are statuses; it always has a legend.

## Writing

- Sentence case for everything: "Regenerate batch", not "Regenerate Batch".
- Buttons are verbs: Regenerate, Export, Retry, Reset to source.
- Errors say what happened and what to do next: "Street View: HTTP 429 quota exceeded. Retry later."
- Times are local, "Oct 10, 9:03 AM". Show the full timestamp in a tooltip.
- Use "edit" in the UI for what the API calls an override.

## Accessibility

- Text and controls meet WCAG 2.1 AA contrast.
- Every action works by keyboard. `/` focuses search. The focus ring (2 px blue, 2 px offset) is always visible.
- Status and risk always have a text label; colour is never the only signal.
- Charts have an `aria-label` summary and a table view.
- Live job progress uses an `aria-live="polite"` region, announcing only status changes, not every poll.
- Animations respect `prefers-reduced-motion`.
