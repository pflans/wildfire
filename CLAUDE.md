# CLAUDE.md

## PR size

Keep every PR at or under 500 changed lines (additions + deletions, from `git diff --shortstat origin/main...HEAD`).

- Break issues down so each piece fits in one PR. If an issue needs more than 500 lines, split it into sub-issues or a sequence of PRs, each reviewable and mergeable on its own.
- Go over 500 lines only for a great reason: logs or fixtures, extensive tests, bulk string or copy changes, generated files, or a mechanical rename. Production logic changes always count toward the limit.
- If a PR is over 500 lines, add a `## Size` section to the PR description with the line count and a breakdown of what makes up the bulk (e.g. "280 lines logic, 900 lines test fixtures").
- If a change grows past 500 lines mid-implementation without a great reason, stop and split it instead of opening one big PR.

## Issue size

- When creating or triaging an issue, estimate its size. If it will likely take more than one PR of 500 lines or fewer, say so on the issue and break it into sub-issues (`gh issue create --parent <n>`) before work starts.
- Aim for sub-issues that each deliver one usable, testable piece (an endpoint with its checks, a UI panel wired to its API). Roughly one task list item per sub-issue is a good default.
- Don't split too fine. Avoid sub-issues that only add a type, a stub, or a single field and can't be reviewed or tested on their own. Merge pieces that would each be under ~100 lines and always change together.
- Note the order and dependencies between sub-issues in each sub-issue body.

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
