# Deer Crest AI prompts, v2

v2 changes only function 1 (edit findings and notes). Function 2 (summary) has no files here, so it keeps running v1 (`ai_prompts.latest_version("summary")`). Assembly rules, app rules and corpus facts are as in `../v1/README.md`.

## Changes from v1
- Input and output gain `sections`: the Recommendations box of each assessment section (`site_access`, `structural`, `zone_1`, `zone_2`, `zone_3`), one string per bullet (#213). The app sends only sections with at least one recommendation.
- The output must return the same section ids in the same order, each with the same number of recommendations. The app rejects the response otherwise, and checks each bullet for added text and changed numbers like the item texts.
- Prompt: rule 9 on editing section bullets; flags may name a section id.
- Examples: the three v1 edit examples, each with sections added. The standard bullets are the app's `FIELD_RECOMMENDATIONS` text, returned unchanged; the rough bullets are constructed assessor edits.

## Verification
Not yet run against held-out reports. Run `scripts/ai_regression.py --version v2` before relying on it.
