---
name: performance
description: Use when asked to optimize, speed up, or audit performance of a page, endpoint, or the platform generally, and when a change is likely to affect render count, bundle size, or query count.
---

# Performance Standard

Measure or identify a concrete bottleneck before optimizing — don't guess-optimize code that
isn't actually slow, it just adds complexity for no benefit.

## Frontend

- Unnecessary re-renders (missing memoization on expensive components, new object/array
  literals passed as props every render, context values that change too often)
- Bundle size — avoid pulling in a large library for something a few lines of code could do
- Images — correctly sized/compressed, using lazy loading below the fold
- API waterfalls — sequential requests that could be parallel, or that could be combined
  server-side into one response
- Unnecessary requests — polling where a websocket/event would do, refetching data that's
  already in state

## Backend

- N+1 queries — the single most common real-world Django perf bug; check every loop that
  touches a related object
- Queries that fetch more than needed — use `.only()`/`.values()` where the full model isn't
  needed
- Missing indexes on frequently filtered/ordered/joined columns
- Expensive serializer methods (`SerializerMethodField` doing a query per row = N+1 in disguise)
- Caching — only where justified by actual repeat load on expensive, rarely-changing data;
  don't cache things that change per-request or per-user without a good reason

## Process

1. Identify the actual bottleneck (slow endpoint, slow render, large bundle) — from evidence
   in the code (loop + query, missing memo) or from what the user reports, not guesswork.
2. Fix that specific thing.
3. Don't refactor unrelated "could be faster" code in the same pass unless asked — scope creep
   turns a perf fix into an unreviewable diff.
