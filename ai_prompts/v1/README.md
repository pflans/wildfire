# Deer Crest AI prompts

Two functions, each a system prompt plus a JSON contract.

| Function | Prompt | Input schema | Output schema |
|---|---|---|---|
| 1. Edit findings and notes | `edit-findings.prompt.md` | `schemas/edit-findings.input.schema.json` | `schemas/edit-findings.output.schema.json` |
| 2. Generate summary | `summary.prompt.md` | `schemas/summary.input.schema.json` | `schemas/summary.output.schema.json` |

## Assembling a call
1. Take the text between the `---` lines in the prompt file as the system prompt.
2. Replace `{{style_guide}}` with the contents of `style-guide.md`.
3. Replace `{{examples}}` with the example files for that function (`examples/edit-*.json` or `examples/summary-*.json`), each rendered as `Input:` and `Output:` JSON. The `_source` field is documentation and can be dropped.
4. Send the report data (matching the input schema) as the user message.
5. Constrain the response with the output schema (structured outputs, or a forced tool call whose input schema is the output schema) and validate it with the same schema before saving. When passing a schema inline (for example `claude -p --json-schema`), remove the top-level `$schema` and `$id` keys; the CLI rejected the draft-2020-12 URI. Some structured-output backends ignore keywords such as `minLength` and `minimum`, so keep validating the response locally with the full schema.

## Rules the app must keep
- Scores, severities, and Y/N values are not in the edit output by design. The app keeps its own copy and never takes them from the AI.
- Match edited items back to records by `id`. Reject the response if the `id`, `type`, `number` set differs from what was sent.
- Show `flags` to the assessor before accepting edits. They signal possible text/score mismatches.
- Run the summary on the **polished** items from function 1, after the assessor has accepted them.
- The summary output deliberately excludes the template sentence ("The home appears to be at ... rating of N"), the standard "Wildfire risk cannot be fully eliminated..." paragraph, and the disclaimer. The report template supplies those.

## Corpus facts the prompts are built on
113 final reports (Phases 1-3), 398 polygon and marker rows, scores 3-29 (27 Low, 82 Moderate, 4 not rated). No High-rated homes exist in the examples, so High-band tone is untested.

## Example provenance
Outputs are the published wording from real reports. Edit-function inputs are constructed rougher drafts of the same content, because the PDFs contain only the final text. Each example file's `_source` field says what is real and what is constructed.

## Verification done (2026-10-19)
- All 8 example files validate against their schemas, and edit examples round-trip `id`/`type`/`number`.
- Held out 10 reports (not used as examples; 3 Low, 7 Moderate, all three phases, one by the second assessor) and ran both prompts via `claude -p` with the output schema enforced. All 20 responses validated; edit outputs kept every number and fact and changed wording lightly; summaries opened with the exact conclusion sentence, never stated the score, and (after tightening the length guidance) matched the published length range.
- A deliberately messy input (casual tone, "~8ft", an empty recommendation, a note, a text/checklist mismatch) was polished correctly, left the empty field empty, and raised flags.
- Not tested: High-rated homes (none in the corpus) and notes in a shape other than the schema's `notes` fields.
