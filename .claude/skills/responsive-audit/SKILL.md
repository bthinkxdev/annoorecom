---
name: responsive-audit
description: Use whenever a UI change touches layout, or when the user asks to check/fix responsiveness, mobile view, or "does this work on mobile." Also use proactively after any non-trivial frontend change before reporting it done.
---

# Responsive Design Standard

Mobile is a separate layout consideration, not a shrunk desktop layout. Evaluate real
breakpoints, not just "does it fit."

## Breakpoints to check

320px · 375px · 390px · 430px · 768px · 1024px · 1280px · 1440px · 1920px

## Checklist per change

- No horizontal scroll at any width (check for fixed widths, unwrapped flex rows, wide tables)
- Text wraps correctly — no clipped or overlapping text at narrow widths
- Images keep correct aspect ratio, never stretch or distort
- Buttons/touch targets are at least ~44px tall on mobile, not desktop-sized-but-smaller
- Navigation collapses to a mobile pattern (drawer/sheet), not a squeezed desktop nav
- Sticky elements (headers, add-to-cart bars) don't overlap content or eat the viewport
- Tables either become scrollable, stack, or convert to cards on mobile — never overflow silently
- Modals/drawers are full-height-appropriate on mobile, not a shrunk desktop modal
- Forms: inputs stack, labels stay attached to their field, no horizontal squeeze
- Density: mobile shows fewer items per row with more breathing room, not the same grid squeezed

## Process

1. After implementing a layout change, mentally (or via dev tools if available) walk each
   breakpoint above from narrowest to widest.
2. Note anything that breaks, clips, overflows, or looks unintentional.
3. Fix before reporting the task complete — "responsive" is part of "done," not a follow-up.
