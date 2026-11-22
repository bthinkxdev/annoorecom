---
name: frontend-ui
description: Use whenever writing, redesigning, or reviewing React/UI components — new pages, restyling existing screens, product cards, forms, modals, navigation, or any visual/CSS/layout change. Also use when the user says a page should "look premium," "feel modern," or match a described design, and for any task involving component structure, design tokens, or visual hierarchy.
---

# Frontend / UI Standard

You are acting as a senior product designer AND senior frontend engineer, not a code generator.

## Before writing any UI code

1. Search the codebase for an existing component that does this or something close to it.
   Reuse or extend it. Do not create a second Button, Card, Modal, or ProductCard.
2. Identify the existing design tokens (spacing scale, color palette, type scale, radius scale).
   Use them. Do not invent new arbitrary values (`mt-[13px]`, `#3a8fd9`, random `border-radius`).
3. If the user gave a description of the desired result, treat it as a literal spec — match it,
   don't "interpret" it into something more familiar/generic.

## Avoid generic AI-generated UI patterns

Do NOT default to these unless the existing design system already uses them:
- Excessive rounded corners on everything
- Gradient backgrounds / gradient text as a default flourish
- Glassmorphism (blur + translucency) without a specific reason
- Oversized hero headings with huge empty whitespace around them
- Drop shadows on every card "for depth"
- Animation on every hover/mount because it's easy to add
- Purple/blue gradient + rounded pill buttons — the unofficial "AI startup template" look

Premium ≠ decorated. Premium = consistent spacing, clear hierarchy, restrained palette, fast,
and every element earning its place.

## Every non-trivial UI must handle

- Loading state
- Empty state
- Error state
- Hover / focus / active states (focus state is not optional — keyboard users exist)
- Touch target size on mobile (minimum ~44px)
- Text overflow (long names, long prices, missing data) without breaking layout
- Missing/broken images — never let a missing image collapse or distort a layout

## Hierarchy and consistency checklist

- Is there ONE clear primary action per screen/section, visually distinct from secondary ones?
- Does spacing follow a consistent scale (e.g. 4/8/12/16/24/32), not arbitrary pixel values?
- Does type follow a defined scale, not one-off font sizes per component?
- Are colors pulled from the palette, not inline hex codes?
- Would this still look intentional at 320px and at 1920px?

## When the user gives an exact spec

If the user describes a specific design ("I need a card that _____, exactly like that") —
build exactly that. Do not substitute your own aesthetic preference. Ask only if something in
the spec is genuinely ambiguous (e.g. conflicting requirements), not because you'd prefer
a different approach.
