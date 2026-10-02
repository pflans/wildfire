# CLAUDE.md

## PR screenshots

Every PR must have screenshots in its description before it is merged or closed. This applies to any change that affects visible output: generated property reports, the summary sheet, maps and images, templates, or the web UI.

- Take screenshots of the affected output after your final changes, e.g. the rendered report page in a headless browser, or a generated report from `export/`. Show the full section that changed, not just a cropped detail.
- For changes to existing output, include before and after screenshots.
- Do not commit screenshots to the feature branch. Upload them to the `pr-screenshots` branch under `pr-<number>/`, using a separate worktree so your working tree is untouched:
  ```bash
  SHOTS=$(mktemp -d)/pr-shots
  git fetch origin pr-screenshots 2>/dev/null
  if git rev-parse --verify -q origin/pr-screenshots >/dev/null; then
    git worktree add --detach "$SHOTS" origin/pr-screenshots
  else
    git worktree add --detach "$SHOTS"
    git -C "$SHOTS" checkout -q --orphan pr-screenshots
    git -C "$SHOTS" rm -rfq .
  fi
  mkdir -p "$SHOTS/pr-<number>" && cp <images> "$SHOTS/pr-<number>/"
  git -C "$SHOTS" add . && git -C "$SHOTS" commit -m "screenshots for PR #<number>"
  git -C "$SHOTS" push origin HEAD:pr-screenshots
  git worktree remove --force "$SHOTS"
  ```
- Embed them in the PR description under a `## Screenshots` heading with `![<caption>](https://github.com/pflans/wildfire/blob/pr-screenshots/pr-<number>/<file>.png?raw=true)`. Update the description with `gh pr edit <number> --body-file <tmpfile>`.
- If you push more changes that affect visible output, replace the screenshots before the PR is merged.
- If the PR has no visible changes, write `No visual changes` under `## Screenshots` instead.

## Issue labels

When working on issue `N`:

- After opening the PR: `gh issue edit N --remove-label agent-in-progress --add-label agent-review`
- If you stop because of open questions, failing tests you can't fix, or a guardrail conflict:
  `gh issue edit N --remove-label agent-in-progress --add-label agent-blocked`
  and comment on the issue explaining why.
