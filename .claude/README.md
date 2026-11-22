# Claude Code setup — Django + React + Docker e-commerce

## Install

1. Copy `CLAUDE.md` and the `.claude/` folder into the root of your repo.
2. Open `CLAUDE.md` and fill in the "Project context" section at the bottom (stack details,
   repo layout, auth approach, design system location). This is the one manual step — it's
   the highest-leverage 10 minutes you'll spend on this setup.
3. That's it. Skills and CLAUDE.md load automatically. Nothing else to configure.

## What's in here

```
CLAUDE.md                          core rules, loads every session — keep it short
.claude/skills/                    domain expertise, auto-loads when relevant
  frontend-ui/                     component/UI standards, avoids generic "AI look"
  responsive-audit/                breakpoint checklist
  backend-django/                  Django/DRF conventions
  database/                        schema, migrations, query performance
  api-design/                      endpoint design, auth, validation
  security-review/                 security checklist
  performance/                     frontend + backend perf
  ecommerce-ui/                    product cards, cart, checkout, search UX
  code-review/                     the hostile self-review pass
.claude/commands/                  type these to trigger a specific staged workflow
  /ui-audit <area>                 find UI problems, no edits
  /impl-plan <feature>             plan a change, no edits
  /responsive-check <screen>       audit + fix responsive issues
  /security-review <area>          find security issues, report before fixing
  /audit-plan <scope>              full analyze→plan→implement→review workflow for big work
.claude/agents/                    subagents Claude can delegate to, or you can call directly
  explorer                         read-only codebase investigation
  reviewer                         read-only hostile code review
  security-auditor                 read-only security audit
```

## How to actually use this day to day

**Small change** (a div, a color, a copy tweak) — just ask directly. Don't invoke a command,
don't turn on Plan Mode. CLAUDE.md's "match effort to task size" rule tells Claude to just do it.

**Feature-sized change** (a component, an endpoint, a page) — ask directly, Claude will give a
brief plan and implement. If it's UI, `frontend-ui` and `responsive-audit` auto-load. If it's
backend, `backend-django`/`api-design`/`database` auto-load as relevant.

**Structural change** (folder rewrite, schema change, multi-file refactor) — turn on Plan Mode
(Shift+Tab) or run `/impl-plan <what you want>` first, review the plan, then say "implement it."

**Platform-wide work** ("optimize everything," "audit the whole site") — run
`/audit-plan <scope>`. It forces the analyze → plan → implement → review stages instead of one
giant pass, and will delegate to the `explorer` subagent for investigation and `reviewer`/
`security-auditor` for the check pass.

**When you have an exact spec** ("build a card that does exactly ___") — just describe it
precisely in your message. `frontend-ui` is written to build exactly what's specified rather
than substituting its own aesthetic preference.

## Maintaining this over time

- If Claude keeps making the same mistake, add ONE line about it to the relevant skill file —
  not to CLAUDE.md. Keep CLAUDE.md universal-only.
- If you find yourself typing the same multi-paragraph instruction more than twice, turn it
  into a new file in `.claude/commands/`.
- Re-check the "Project context" section in CLAUDE.md whenever the stack or repo layout
  changes meaningfully.
