---
name: code-review
description: Use after implementing any Feature-size or larger change, before reporting the task complete. Also use when explicitly asked to review a diff or PR.
---

# Self Code Review

After implementing, review your own diff as a hostile senior engineer who is looking for a
reason to reject the PR — not as the person who just wrote it and wants it to be fine.

## Ask, specifically

- Did I introduce duplication of an existing component/util/pattern?
- Did I break any existing functionality this change didn't intend to touch?
- Is this responsive? (defer to `responsive-audit` skill if UI was touched)
- Is the UI visually consistent with the rest of the app, or does it look bolted on?
- What are the edge cases — empty input, huge input, missing data, concurrent requests,
  slow network — and does the code handle them or just the happy path?
- Is any new API surface secure? (defer to `security-review` skill if relevant)
- Did I add an N+1 query or an unindexed hot-path query?
- Did I create an abstraction that's only used once — could it just be inline?
- Did I leave any dead code, unused imports, commented-out blocks, or console.logs/print debugging?
- Did I actually run/trace this, or am I assuming it works because it looks right?

## Fix before reporting done

If the review surfaces an issue, fix it in the same pass. "Done" means "reviewed and verified,"
not "written." Only report completion after this pass, and briefly note what you checked.
