# Report management app: design system

Status: draft, waiting for stakeholder review. Issue #13.

This is the design system for the app around the report: navigation, tables, forms, badges, and banners. The report itself keeps its own styles in `templates/index.html` (architecture decision D1). The app borrows the report's colors and fonts, so the tool and the PDF it produces look like one product.

The tokens and components are implemented in [`wireframes/app.css`](wireframes/app.css) and shown in [`wireframes/components.html`](wireframes/components.html). #14 can copy the `:root` tokens into the React app as they are.

## Principles

1. **The report is the hero.** App chrome is quiet (white, grey lines, one accent color), so the preview stands out.
2. **Status is never color alone.** Every badge and risk mark has a text label. Colored dots and bars always have a label or legend beside them.
3. **Show the source.** Wherever a value can be edited, show where it came from and whether it is overridden.
4. **Long work runs in the background.** Never block a page while a job runs. Show progress where the user is, and keep the last good output visible.
5. **Every failure has a next step.** Error messages say what failed, what still works ("v3 is still the current version"), and offer an action (Retry, Fix data).

## Color

| Token | Value | Source | Use |
|---|---|---|---|
| `--brand` | `#c75d20` | report `--rule` (the orange rule) | Primary buttons, active nav and tab underline, top bar rule |
| `--brand-strong` | `#a44a16` | new, darker brand | Hover, links |
| `--brand-tint` | `#fff4e5` | report `.flash` background | Edited fields, selected rows, warning banners |
| `--ink` | `#1a1a1a` | report `--ink` (`#000`), softened for screen | Body text |
| `--ink-soft` | `#4d4d4d` | report `--ink-soft` | Secondary text, labels |
| `--ink-faint` | `#767676` | new | Metadata, placeholders (4.5:1 on white) |
| `--line` | `#d9d9d9` | report `--table-head` | Borders, dividers |
| `--line-strong` | `#a5a5a5` | report `--table-line` | Input and button borders |
| `--canvas` | `#f4f4f2` | new | Page background |
| `--desk` | `#e4e4e4` | report `--desk` | Background behind the report preview, the same as the report's own screen view |
| `--focus` | `#2b6cb0` | report `--focus` | Focus rings, info banners, "generating" |
| `--risk-low` / `--risk-moderate` / `--risk-high` | `#4f8a4f` / `#c99a2e` / `#c0392b` | report `--good` / `--warn` / `--bad` (score dots) | Risk dots, progress bar segments |

Status colors: draft `#767676`, queued `#5a6b8c`, generating `#2b6cb0`, ready `#4f8a4f` (badge text `#3b6b3b`), failed `#c0392b`, archived `#9a9a9a` (badge text `#6b6b6b`), stale `#c99a2e` (badge text `#8a6a1c`, dashed border). Badge text colors are darker than their dots where needed, so all badge text reaches 4.5:1 on white.

Orange is the brand color, not an error color. Errors use `--risk-high` red. Warnings use the orange tint with an orange border.

## Type

The report's fonts are already in the repo (`static/report_assets/montserrat.woff2`, `nunito_sans.woff2`, both OFL).

| Role | Font | Size / weight |
|---|---|---|
| Page title | Montserrat | 28 px / 600 |
| Section title, card title | Montserrat | 18 px / 600 |
| Body | Nunito Sans | 15 px / 400, line height 1.45 |
| Table, form controls, help text | Nunito Sans | 13 px / 400; labels 700 |
| Eyebrow, table headers | Nunito Sans | 12 px / 700, uppercase, 0.05 to 0.08 em letter spacing |

Numbers in tables use `font-variant-numeric: tabular-nums` and are right-aligned. Dates use "Oct 9, 2026 14:02" in the user's local time zone; the API returns UTC.

## Space and layout

- 4 px grid: `--s1` 4, `--s2` 8, `--s3` 12, `--s4` 16, `--s5` 24, `--s6` 32, `--s7` 48.
- Content is at most 1280 px wide with 24 px padding. The report page uses a main column plus a 360 px side panel.
- Corner radius 4 px. Cards have a 1 px `--line` border and no shadow. Shadows are only for things that float: dialogs, toasts, and the report sheet.

## Components

| Component | Notes |
|---|---|
| Top bar | 4 px orange top rule (as in the report), product name, main nav (Reports, Batches), user menu. The active item has a 3 px orange underline. |
| Button | Primary (orange fill), secondary (outline), ghost, danger (outline with red text). Heights 36 px, small 28 px. One primary button per area. A disabled button has a tooltip that says why. |
| Status badge | Pill with a dot and a label, one per report status. "Generating" has a pulsing dot. "Stale" is a dashed amber badge shown next to the status. |
| Risk mark | Colored dot + label (Low, Moderate, High; Medium for component scores, as in the report). |
| Edited mark | Small orange "Edited" or "N edits" tag. In the editor, an edited row also has an orange left bar and a tinted background. |
| Data table | Uppercase 12 px headers, 13 px cells, a row hover color, and selected rows in brand tint. The sorted column has an orange arrow. Text is left-aligned and numbers are right-aligned. |
| Filter chip | Rounded chip. An active filter is orange-tinted and has a remove "×". |
| Bulk bar | Dark bar over the table while rows are selected: count, actions, "Select all N matching". |
| Stat tile | Count with a label. It is also a filter: the active tile has an orange bottom bar. |
| Banner | Info (blue), warning (orange tint), error (red tint). Bold lead sentence, then detail, then actions on the right. |
| Progress bar | Stacked segments: ready (green), generating (blue), failed (red), queued (grey track), with a legend that has counts. |
| Stage steps | Four segments for job stages: done (green), current (blue), to do (grey). |
| Timeline | Vertical line with a dot per event: green generated, red failed, orange edited, grey other. |
| Dialog | 480 px, title as a question, body that states the consequence, buttons right-aligned with the primary last. |
| Toast | Dark, bottom right, for background progress and undo. It does not block the page. |
| Report preview | `--desk` background with the report sheet centered, the same as the report's own screen styles. |

## Accessibility

- Body and badge text has at least 4.5:1 contrast on white. White on `--brand` is 5.6:1.
- Every interactive element has a visible focus ring: `2px solid var(--focus)`, offset 2 px.
- Status, risk, and diff changes always have text, not only color. The diff also uses strike-through for old values.
- Live job status is in an `aria-live="polite"` region. Progress bars have `role="progressbar"` with values.
- All actions work by keyboard. Dialogs trap focus while open and return it to the button that opened them.
