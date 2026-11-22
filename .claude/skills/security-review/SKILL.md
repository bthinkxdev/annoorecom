---
name: security-review
description: Use before finishing any task involving auth, payments, user input, file uploads, permissions, admin functionality, or third-party integrations. Also use when explicitly asked for a security review or audit.
---

# Security Standard

Treat security as mandatory, not a nice-to-have pass at the end. Check relevant items for the
task at hand — not every item applies to every change.

## Checklist

- **AuthN/AuthZ** — is every endpoint/view protected appropriately? Object-level checks, not
  just "logged in"? Can a regular user reach an admin-only action by guessing a URL/ID?
- **CSRF** — enabled and correct for any state-changing request from a browser session.
- **CORS** — restricted to actual known origins, not `*` in anything touching production.
- **SQL injection** — raw queries (if any) are parameterized, never string-formatted with
  user input. Prefer the ORM.
- **XSS** — user-generated content is escaped/sanitized before rendering, especially anything
  using `dangerouslySetInnerHTML` or equivalent.
- **SSRF** — any server-side fetch of a user-supplied URL is validated/restricted.
- **File uploads** — type and size validated server-side, stored outside any executable path,
  filenames sanitized, not trusted for content-type.
- **Secrets** — no API keys, tokens, or credentials in code, commits, or client-side bundles.
  Config comes from environment variables.
- **DEBUG/production settings** — DEBUG is off, `ALLOWED_HOSTS` is set, secret key isn't a
  default/example value, in any production-facing config.
- **Brute force / OTP / login abuse** — rate limiting or lockout on auth-adjacent endpoints.
- **Privilege escalation** — can a user modify a field (role, is_staff, price, discount) they
  shouldn't be able to, by sending an unexpected field in a request body?

## Rule

Security is enforced server-side. A frontend restriction (hidden button, disabled field) is UX,
never a security control — verify the backend independently enforces the same rule.

## When you find something

Flag it clearly, explain the actual risk in one sentence, and fix it as part of the task unless
it's out of scope — in which case say so explicitly rather than silently leaving it.
