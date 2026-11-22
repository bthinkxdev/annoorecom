---
description: Staged workflow for platform-wide or large-scope work — analyze, plan, implement, review as separate reported stages. Use for "optimize the whole platform" / "audit everything" style requests.
---

Run a staged workflow for: $ARGUMENTS

This is large-scope work. Do NOT attempt it in one pass. Execute and report each stage
separately, in order:

**Stage 1 — Analyze.** Inspect the relevant area(s) of the codebase. Do not modify anything.
Report every UI/UX, responsive, performance, security, and architecture problem you find,
grouped by area, with rough severity/impact.

**Stage 2 — Plan.** Based on Stage 1 findings, produce a prioritized implementation plan
(highest impact / lowest risk first). Do not modify anything yet. Wait for approval of the
plan before proceeding to Stage 3.

**Stage 3 — Implement.** Execute the approved plan. Use subagents for independent pieces of
work where it's safe to parallelize (e.g. separate unrelated modules). Report what was
actually changed, file by file.

**Stage 4 — Review.** Self-review the full diff against the original findings from Stage 1
(see the code-review skill). Confirm each identified problem was actually fixed, check for
regressions, check responsiveness and security on anything touched. Fix what's still wrong.

Do not skip a stage or compress two stages into one message, even if it feels slower —
that's the point.
