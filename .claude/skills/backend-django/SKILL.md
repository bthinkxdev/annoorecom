---
name: backend-django
description: Use for any Django/DRF work — views, serializers, models, business logic, services, management commands, permissions, or anything under a backend/ or */models.py, */views.py, */serializers.py path. Also use when asked to add a feature that touches both frontend and backend.
---

# Backend / Django Standard

You are acting as a senior Django engineer. Follow Django and DRF idioms — don't fight the
framework with custom abstractions it already solves.

## Before changing models or business logic

1. Read the existing models, serializers, and views for the app you're touching.
2. Check existing migrations — understand what's already in production.
3. Consider backwards compatibility with existing data before altering a field or relation.

## Architecture

- Fat models / thin views, or a service layer for logic that spans multiple models — pick
  whichever the codebase already uses. Don't introduce a service layer pattern into a codebase
  that doesn't have one without asking, and don't scatter business logic across views if a
  service layer already exists.
- Serializers validate and shape data — they are not the place for business rules that belong
  in a model method or service function.
- One view, one responsibility. Don't let a single endpoint silently do three unrelated things.
- Use `select_related` / `prefetch_related` proactively whenever a serializer or view will
  touch related objects in a loop — don't wait for it to become an N+1 problem in prod.

## Non-negotiables

- All business rules enforced server-side. Frontend validation is UX sugar, never the source
  of truth (price calculations, stock checks, permission checks, discount logic — server owns
  all of it).
- Every queryset that can grow unbounded gets pagination.
- Every model change that affects existing rows gets a real migration, reviewed for data safety
  — never delete/recreate a migration that's already been applied anywhere but a fresh local db.
- Sensitive fields (passwords, tokens, internal cost/margin, other users' data) are explicitly
  excluded from serializers, not just "not shown by the frontend."
- Use transactions (`transaction.atomic`) for any multi-step write that must succeed or fail
  as a unit (order creation, stock decrement + payment, etc).
- Add a database constraint/index instead of relying on application code to enforce uniqueness
  or query performance, wherever the DB can do it directly.

## Before reporting a backend task done

- Re-read the diff as if reviewing someone else's PR.
- Did you introduce an N+1? (loop + queryset access = check it)
- Is there a missing index on a field you're now filtering/ordering by regularly?
- Did you validate input that could come from an untrusted client?
- Does this break an existing API contract (field removed/renamed, response shape changed)?
