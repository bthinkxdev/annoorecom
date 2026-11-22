---
description: Audit a screen/component against the full responsive breakpoint checklist.
---

Run a full responsive audit on: $ARGUMENTS

Walk through 320px, 375px, 390px, 430px, 768px, 1024px, 1280px, 1440px, 1920px and check:
- horizontal scroll / overflow
- text wrapping and clipping
- image aspect ratio
- touch target sizing on mobile widths
- navigation pattern at each width
- sticky element overlap
- table/modal/form behavior at narrow widths

List every issue found, ordered from narrowest breakpoint to widest, then fix them directly
in the code (this command DOES make edits — unlike /ui-audit and /impl-plan). After fixing,
re-check the specific breakpoints you touched.
