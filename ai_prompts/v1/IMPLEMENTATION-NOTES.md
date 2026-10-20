# Implementation notes: AI edit and summary features

Design decisions for building the two AI functions in the production app (a separate Flask app with its own database and ArcGIS client). Nothing here is implemented. The prompts, style guide, schemas and examples in this directory are the v1 content; this document says how to wire them in.

Files referenced: `edit-findings.prompt.md`, `summary.prompt.md`, `style-guide.md`, `schemas/*.schema.json`, `examples/*.json`, `README.md` (all in this directory).

## 1. Which choices from the generic pipeline spec carry over

| Generic spec choice | Decision for this app |
|---|---|
| Frozen, versioned prompts (`prompt_vN`, never overwritten, loaded by name, default latest) | **Keep.** One versioned prompt set per function. The files in this directory are v1. A prompt version is the combination of the prompt file, `style-guide.md` and the example files, so store them together under each version. Never edit a released version in place. |
| One-time "generate prompt from sample documents" command | **Keep as optional tooling.** The v1 style guide and prompts were drafted from 113 final Deer Crest reports. Re-run a generation step only if the house style changes, and save the result as a new version for hand review before use. |
| One API call per document, no shared history, system prompt = frozen version, user message = the document only | **Keep**, with one change: the user message is the structured report JSON that matches `schemas/*.input.schema.json`, not extracted text. |
| Deterministic text extraction with `<page>` tags; findings cite page numbers | **Drop.** The input is structured assessor data, not PDFs. The PDFs were only the style corpus. The equivalent of a citation is the stable `id`, `type`, `number` on each polygon and marker, which must come back unchanged. |
| Forced tool use with an `input_schema` | **Keep.** Tool `input_schema` = the output schema for that function, with `tool_choice` forcing the tool. Strip the top-level `$schema` and `$id` keys before sending, and validate every response locally against the full schema. |
| `cache_control: {"type": "ephemeral"}` on the system prompt | **Keep.** The system prompt (rules, style guide, examples) is identical for every report, so it is cached across reports. |
| Token counting, then map-reduce for long documents | **Drop the fallback.** Reports are small (about 3.5 polygons and markers on average, 8 at most), so every report fits in one call. Keep token counting only for the batch-cost estimate (section 4). |
| Sync mode with concurrency and exponential backoff on 429/5xx/overloaded | **Keep.** Use it for the single-report button. |
| Message Batches API mode | **Keep.** Use it for batch regeneration (cheaper; poll until done). |
| Idempotency keyed on `(doc_id, prompt_version, model)`, `doc_id` from content hash, write each result as it completes | **Keep and extend** with an input hash (section 3). |
| Per-result metadata: prompt version, model, input/output tokens, cache read/write tokens, timestamp, fallback flag | **Keep**, minus the fallback flag. Add the exact input snapshot and the `flags` list. |
| Config file with CLI overrides, default model `claude-sonnet-5-5`, key from `ANTHROPIC_API_KEY` | **Keep**, using whatever config mechanism the app already has. |
| Type hints, official `anthropic` SDK, mocked-client unit tests, run summary, short README | **Keep** (section 6). |
| Look at the existing repo and match its conventions first | **Keep as an instruction to the implementer.** Read the app's packaging, config, logging and test conventions before writing anything, and raise any conflict with these notes. |

## 2. The two functions and their contracts

These are already specified and tested. Do not redesign them.

**Function 1: edit findings and notes** (`edit-findings.prompt.md`)
- Polishes the assessor's wording for clarity, tone and language only. It preserves every fact (species, counts, distances, locations, structure parts).
- Output has `items` (each with `id`, `type`, `number`, `finding`, `recommendation`, optional `notes`), `notes`, and `flags`.
- **Scores, severities and Y/N values are not in the output at all.** The app keeps its own copy, so the AI cannot change them. The input carries them only as read-only context.
- Empty text stays empty. If a finding or recommendation is blank, the AI returns it blank and adds a flag.
- `flags` are advisory messages for the assessor, such as text that describes a hazard the checklist does not mark as present.

**Function 2: summary** (`summary.prompt.md`)
- Output has `rating_band` (echo of the input), `overall_risk.strengths`, `overall_risk.improvements` and `conclusion`.
- It does **not** write the template's opening sentence ("The home appears to be at … rating of N"), the standard "Wildfire risk cannot be fully eliminated…" paragraph, or the disclaimer. The report template supplies those.
- It never states the numeric score.
- Strengths such as siding, a ski run or a maintained greenbelt appear only in assessor notes. The app must pass the assessor notes in, or the summary has nothing to base strengths on.

**Run order:** edit first, the assessor reviews and accepts, then the summary runs on the accepted polished items.

**Checks the app must apply to every response** (reject the response if any fail):
1. It validates against the output schema.
2. For the edit function, the set of `(id, type, number)` equals what was sent, in the same order.
3. For the summary, `rating_band` equals the input band.

## 3. Provenance, idempotency and staleness

- **Result key:** `(report_id, function, prompt_version, model)`.
- **Input hash:** also store a hash of the canonical input JSON (scores, slope, checklist, items, notes, rating). A summary is **stale** when the current input hash differs from the hash it was generated from. Staleness is displayed and never triggers an API call.
- **Stored per result:** output JSON, prompt version, model, the exact user message that was sent, input and output tokens, cache read and write tokens, timestamp, and `flags`. Write each result as soon as it completes.
- **Original text is kept.** Store the assessor's original text next to the AI-edited text so the edit can be compared and reverted. The AI never overwrites the original.
- **Hash the content, not the identifier.** The report's identity for caching purposes is its content hash; the report id is for lookup.

## 4. Product behaviour

These come from the requirements for the app.

**Visual indication that a field is AI-generated**
- Mark every AI-produced field: edited findings and recommendations, edited notes, the summary paragraphs, and the conclusion.
- Provenance states for each field: `ai` (AI-generated, unchanged), `ai-edited-by-human` (AI text a person then changed), `stale` (inputs changed since the AI text was generated), and `human` (no AI involvement).
- A human edit changes the state. The indicator stays until a person replaces the text.

**Show the input prompt for generated summaries**
- A read-only view for any generated summary showing: the prompt version, the system prompt text, and the exact user payload that was sent.
- Build it from the stored snapshot, not from the current report data, so what the assessor sees is what produced the text.

**Summary generation cost rules**
- Generate a summary automatically only on the **first** generation for a report.
- After that, regenerate **only when the user clicks** the button.
- Editing findings never auto-regenerates the summary. It only marks the summary stale.

**Batch regeneration with a token warning**
- The user selects reports, or chooses "all stale".
- Before submitting, show an estimate: number of reports, estimated input tokens (from the token-counting endpoint), a rough cost range, and a note that the system prompt is cached.
- Require explicit confirmation of the warning.
- Submit through the Message Batches API, show progress, then store results.
- By default skip reports whose result is already current for the key. Offer a "force" option to include them.

**Flags**
- Show the edit function's `flags` to the assessor before the edits are accepted. Flags never block acceptance.

**Assumption to confirm with the product owner:** the edit function runs when an assessor submits findings, and re-runs after that only on an explicit button click (the same cost rule as the summary).

## 5. Findings from testing

- `claude -p --json-schema` rejected the `$schema` draft-2020-12 URI, so strip `$schema` and `$id` when passing schemas inline. Some structured-output backends ignore `minLength` and `minimum`, so always re-validate locally with the full schema.
- Slope is its own `slope` field in the input. It is a terrain bucket such as `10-20°`, not a Y/N checklist item.
- Three Deer Crest reports use "Overall Hazard Rating: Not Determinable" (for example, a home under remodel). The summary input needs `rating.band = "Not Determinable"` plus `limitation` and `observed_vegetation_site_access_band`.
- A report with no polygons or markers is valid. `items` is an empty array, and the notes still get polished.
- The edit function does **not** flag a checklist condition just because no polygon or marker mentions it. That rule fired on 4 of 10 held-out reports and was noise, because zone and structural conditions have their own recommendations.
- Summaries first came out about twice the published length because they listed every finding. The prompt now asks for three to five priorities; keep that instruction.
- The corpus (113 reports, scores 3-29) has no High-rated homes, so High-band wording is untested.
- The PDFs are polished output, so there are no real assessor drafts. Edit-example inputs were written to look like rough drafts. Collect real raw drafts from the app and re-check the edit function against them before relying on it.

## 6. Tests and reporting to build

**Unit tests (mock the API client)**
- Tool-output parsing and schema validation.
- Rejection when `(id, type, number)` differs from what was sent.
- Idempotency: skip when a result exists for the key; run again with force.
- Stale detection from the input hash.
- Rating-band echo check.
- The "first generation only" rule for summaries.

**End-of-run report** (for batch runs): reports processed, skipped, failed, total tokens, and cache hit rate.

**Regression check** (the method used to test v1, worth repeating whenever the prompt version changes)
- Hold out about 10 reports across phases and rating bands that are not in the examples.
- Run both functions with the output schema enforced.
- Automated checks: schema validity, `id` round-trip, numbers preserved, banned phrases (for example "Wild fire", "non-combustible", "you", "must"), score not stated, conclusion opener correct, length within the corpus range.
- Then read the output against the published text for tone.

## 7. Open items for the implementing team

1. **Data source:** whether assessor data comes from the ArcGIS feature layer (through the app's client), the app database, or exported JSON, and how those fields map to the input schemas.
2. **Storage:** where results and provenance live. The app database is the likely home; the key and the fields in section 3 define the table.
3. **Edit trigger:** automatic on submit, or only on click (see the assumption in section 4).
4. **Conventions:** the app's configuration, logging, packaging and test patterns, which should be read before building.
5. **Notes field:** confirm how assessor notes are captured in the app and map them to the schemas' `notes` fields.
