---
name: database
description: Use for any change to models, migrations, schema, indexes, or query design, and for any task involving performance of a specific query or table. Also use before any destructive-sounding database operation.
---

# Database Standard

## Before changing schema

1. Inspect existing models and their relationships — don't assume, read the actual code.
2. Inspect existing migrations for the app — know what's already applied.
3. Consider existing production data: will this migration fail or silently corrupt data on
   rows that already exist? (e.g. adding a non-nullable field with no default)
4. Consider backwards compatibility if the API/frontend isn't being deployed atomically with
   this change.

## Rules

- Never delete or recreate an already-applied migration. If a migration needs fixing, write a
  new one.
- Never make a destructive change (drop column/table, irreversible data transform) without
  explicitly stating the risk and getting confirmation first — even if asked to "just do it,"
  restate what will be lost in one line before proceeding.
- Add indexes for any field used in a common `filter()`, `order_by()`, or join — but don't
  index everything speculatively; tie it to an actual query pattern in the code.
- Prefer a database constraint (unique, check, foreign key) over application-only enforcement
  when the DB can express it — it's cheaper to trust than to re-verify in every code path.
- For any query inside a loop over a queryset, that's a red flag — resolve with
  `select_related`/`prefetch_related`/bulk operations, not "it's probably fine."

## Query performance checklist

- Does this query fetch more columns/rows than it needs?
- Would `.only()` / `.values()` meaningfully reduce the payload for this use case?
- Is pagination applied to anything that returns a list from user-facing input?
- For aggregate/report-style queries, is it done in the DB (`annotate`, `aggregate`) instead
  of in Python after fetching everything?
