---
name: ecommerce-ui
description: Use for any product listing, product detail, cart, checkout, search, or category page work. Governs e-commerce-specific UX priorities on top of general frontend-ui rules.
---

# E-commerce UI Priorities

Optimize in this order: **product discovery → product clarity → trust → conversion → speed →
accessibility.** Not visual novelty for its own sake.

## Product cards must handle, without breaking layout

- Short names and long names (truncate gracefully, don't let long ones break the grid)
- Missing product image (placeholder, never a broken image icon or collapsed layout)
- Different image aspect ratios (crop/contain consistently, never stretch)
- Discounted price alongside original price, clearly distinguished
- Out of stock / low stock states, visually distinct but not alarming
- Ratings/reviews when present, gracefully absent when not (no "0 reviews" clutter)
- Multiple variants (size/color) without needing a separate page

Never use a fixed height that clips content when a title or price is longer than average —
design for the longest realistic case, not the demo data.

## Trust signals

Real trust comes from clarity, not badges: accurate stock status, clear pricing (including
shipping/tax expectations before checkout), clear return policy access, and a checkout that
doesn't hide steps or surprise the user with new costs at the last step.

## Checkout / cart specifically

- Every step shows progress — user always knows where they are and what's left
- Errors are field-specific and appear near the field, not a generic banner
- Price total updates immediately and matches what gets charged — no discrepancy between
  displayed and actual total
- Never require account creation to see the cart or start checkout unless that's a deliberate
  product decision — confirm before assuming it

## Search & filtering

- Filters should update results without a full page reload where the stack supports it
- Empty search/filter results get a real empty state with a suggested next action, not a
  blank page
