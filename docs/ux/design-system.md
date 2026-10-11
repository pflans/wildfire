# Report management app: design system

Status: draft for stakeholder review. Issue #13.

The design system covers the app shell: navigation, tables, forms, badges, and feedback. It does not cover the report itself. The report keeps its own styling in `templates/index.html` and is shown as-is in an iframe (architecture D1).

The tokens and component styles live in [`wireframes/wireframe.css`](wireframes/wireframe.css). The frontend (#14) ports the CSS custom properties unchanged and builds one component per section there. [`00-design-system.html`](wireframes/00-design-system.html) shows every token and component on one page.

## Principles

1. **The report is the product.** The app frames the report; it does not compete with it. Neutral surfaces, one accent colour, no decoration.
2. **Show what needs action.** Failed and stale reports, errors, and unsaved edits are visible without a click. Everything else is quiet.
3. **Status is always a word.** Colour supports a label but never replaces it, for accessibility and for printing.
4. **One primary action per view.** It uses the brand colour. Everything else is a secondary (outlined) button.
5. **Same words as the API.** Status names, field labels, and error messages come from the API, so the UI, the logs, and support talk about the same things.

## Matching the report

Where it makes sense, the app borrows from the report PDF so the two feel like one product:

| From the report | Used in the app as |
|---|---|
| Orange rule `#c75d20` | `--brand`: active nav, tab underline, section rules; `--brand-fill` (a shade darker) for primary buttons |
| Montserrat (display) | Page, section, and card titles |
| Nunito Sans (body) | All other text |
| Grey desk `#e4e4e4` behind the page | `--desk`: background behind the report preview |
| Good / warn / bad colours | Status colours, darkened so text passes WCAG AA on its tint |

Both fonts are already bundled in `static/report_assets/` (SIL OFL), so the app needs no web-font service.

## Colour

| Token | Value | Use |
|---|---|---|
| `--brand` | `#c75d20` | Active navigation, tab underline, section rules, selected outlines |
| `--brand-fill` | `#bb561d` | Primary button fill. A shade darker than `--brand` so white button text passes 4.5:1 (`#c75d20` gives 4.2:1) |
| `--brand-strong` | `#9e4615` | Hover, links, brand-coloured text on white |
| `--brand-tint` | `#fbeee6` | Selected rows, active nav item, active filter chip |
| `--ink` / `--ink-soft` / `--ink-muted` | `#1a1a1a` / `#4d4d4d` / `#6b6b6b` | Text, secondary text, hints |
| `--line` / `--line-strong` | `#d9d9d9` / `#a5a5a5` | Borders and table rules |
| `--surface` / `--surface-alt` | `#ffffff` / `#f6f5f3` | Cards / page background |
| `--ok`, `--ok-bg` | `#2f6b2f`, `#e5f0e5` | Ready, succeeded, low risk |
| `--warn`, `--warn-bg` | `#7a5a0c`, `#fbf1d6` | Stale, unsaved changes, moderate risk |
| `--bad`, `--bad-bg` | `#a1271b`, `#f9e3e0` | Failed, validation errors, high risk |
| `--info`, `--info-bg` | `#1f5592`, `#e3edf8` | Queued, generating, information |
| `--override`, `--override-bg` | `#6a3fa0`, `#f0e9f8` | A field edited by a user. Used for nothing else. |
| `--focus` | `#2b6cb0` | Keyboard focus ring (2 px, offset 2 px) |

Each text colour passes 4.5:1 on its background tint and on white.

## Typography

| Role | Font | Size / weight |
|---|---|---|
| Page title | Montserrat | 22 / 600 |
| Section title | Montserrat | 18 / 600 |
| Card title | Montserrat | 15 / 600 |
| Body | Nunito Sans | 15 / 400 |
| Tables, forms, buttons | Nunito Sans | 13 (labels 700) |
| Hints, badges | Nunito Sans | 12 |
| IDs (ParcelID, BuildingID, job id) | System monospace | 13 |
| Stat numbers | Montserrat | 28 / 600 |

Numbers in tables use tabular figures and are right-aligned.

## Spacing and shape

- 4 px base: `--s1` 4, `--s2` 8, `--s3` 12, `--s4` 16, `--s5` 24, `--s6` 32, `--s7` 48.
- Radius 6 px for cards, inputs, and buttons. Badges are pills; risk tags have square corners so they do not read as a status.
- Layout: 220 px sidebar, 56 px top bar, 24 px page padding. Detail pages use a main column and a 320 px side panel.
- Minimum supported width is 1280 px (desktop office use). Below that, the side panel stacks under the main column.

## Components

| Component | Notes |
|---|---|
| **App shell** | Sidebar (Reports, Batches, Jobs with an active-job count, batch shortcuts), top bar (search, last sync time, user menu). |
| **Button** | Primary (brand fill), secondary (outline), danger (red outline, always confirms), ghost (icon or overflow menu), small (in table rows). |
| **Status badge** | One per report status in `db.STATUSES`: Draft, Queued, Generating (pulsing dot), Ready, Failed, Archived (dashed). Extra flags beside it: Stale, "N edits". |
| **Risk tag** | Low, Moderate, High, Extreme. |
| **Stat card** | Count and label with a coloured top border. Clickable: it applies that filter. |
| **Filter chip** | Off (outline) or on (brand tint, with ✕ to clear). |
| **Data table** | Sortable headers (▾ on the sorted column), row checkboxes, a bulk-action bar that replaces the header when rows are selected, failed rows marked with a red left edge and the error inline, server-side pagination. |
| **Alert / banner** | Error, warning, info. Icon, bold first sentence, optional action button on the right. |
| **Progress bar** | Single (one job) or segmented by status (batch: succeeded, failed, running, queued). |
| **Field row** | Label, source hint, input. When edited: purple left edge, "Edited" badge, struck-through source value, "Reset to source". |
| **Timeline** | Coloured dot per event type, text, then "when · who". |
| **Diff table** | Field, old value (red, struck through), new value (green), reason. |
| **Modal** | Confirmations and the Regenerate dialog. Primary action on the right, labelled with the verb and count ("Regenerate 2 reports"). |
| **Toast** | Bottom right, for completed background work, with one action link. |
| **Preview frame** | Grey desk with the report iframe; toolbar for the version picker, open in new tab, and fit width. |

## Writing

- Sentence case for everything: "Regenerate batch", not "Regenerate Batch".
- Buttons are verbs: Regenerate, Export, Retry, Reset to source.
- Errors say what happened and what to do next: "Street View: HTTP 429 quota exceeded. Retry later."
- Times are local, "Oct 10, 9:03 AM". Show the full timestamp in a tooltip.
- Use "edit" in the UI for what the API calls an override.

## Accessibility

- Text and controls meet WCAG 2.1 AA contrast.
- Every action works by keyboard. `/` focuses search. The focus ring is always visible.
- Status and risk always have a text label.
- Live job progress uses an `aria-live="polite"` region, announcing only status changes, not every poll.
- The pulsing "generating" dot respects `prefers-reduced-motion`.
