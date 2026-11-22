---
description: Run a focused security review on a piece of functionality (auth, payments, uploads, admin, etc).
---

Run a security review on: $ARGUMENTS

Do not fix issues silently in this pass — first report every finding with:
- the specific risk (one sentence, concrete — not "this could be a vulnerability")
- the file/line or endpoint affected
- severity (critical / high / medium / low)

Cover, where relevant: authN/authZ (including object-level checks), CSRF, CORS, injection
(SQL/XSS/SSRF), file upload validation, secrets in code, DEBUG/production config, rate
limiting on abusable endpoints, and privilege escalation via unexpected request fields.

After the report, ask whether to fix all findings, or only critical/high ones, before making
any changes — unless explicitly told upfront to fix everything found.
