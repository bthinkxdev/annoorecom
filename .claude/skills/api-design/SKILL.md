---
name: api-design
description: Use whenever creating or modifying a REST API endpoint, serializer response shape, or anything under */api/, */views.py, */urls.py. Also use when the frontend needs a new piece of data from the backend.
---

# API Standard

Every endpoint you add or change, consider explicitly:

- **Auth** — does this require authentication? Is that enforced at the view/permission level,
  not just assumed?
- **Authorization** — can a user access/modify only what they're allowed to? Check object-level
  permissions, not just "is logged in" (e.g. can user A cancel user B's order via this endpoint?)
- **Validation** — is every input validated server-side, with sane error messages, before it
  touches the database or business logic?
- **Pagination** — does this return a list that could grow unbounded? Paginate it.
- **Filtering/ordering** — if the frontend needs to filter or sort, is it done via query params
  handled server-side, not fetch-everything-then-filter-in-JS?
- **Error responses** — consistent shape, correct status codes (400 vs 401 vs 403 vs 404 vs 409
  vs 422 vs 500 — don't collapse everything to 400 or 500).
- **Idempotency** — for anything that creates a side effect (order, payment, email), consider
  what happens on a duplicate/retried request.
- **Rate limiting** — for anything abusable (login, OTP, password reset, search), is there a
  throttle?

## Never

- Expose sensitive fields (internal cost, other users' PII, tokens) because "the frontend just
  won't display it" — the API response itself is the boundary.
- Assume the frontend is the only client or that it validates correctly — someone can always
  call the endpoint directly.
- Change an existing response shape (rename/remove a field) without checking what currently
  consumes it.

## Response shape

Match the existing project convention (check a few existing serializers before adding a new
endpoint). Don't introduce a second response format/error shape into a codebase that already
has one, even if you'd personally prefer it.
