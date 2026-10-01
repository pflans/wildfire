---
name: Agent task
about: A task for the agent workflow to plan, implement, and open a PR for
title: ""
labels: agent-ready
assignees: ""
---

## Workflow for GitHub issues
When asked to work on issue #N:
1. Read it with `gh issue view N`.
2. Use the planner agent → plan in docs/plans/issue-N.md.
3. Use the implementer and test-writer agents on branch feat/issue-N.
4. Open a PR that says "Closes #N".
5. Use the reviewer agent on the PR; use grounding-auditor if flagged.
6. Address blocking review comments once, then stop and leave it for human review.
