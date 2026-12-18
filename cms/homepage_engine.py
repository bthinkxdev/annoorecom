"""Resolves the Homepage Builder's sections into render-ready blocks.

``build_page`` walks the admin's ordered sections, skips anything scheduled out, hides sections that
have nothing to show, keeps the same product from repeating in several sections, and renders only the
first few sections inline; the rest become lightweight placeholders that load as the visitor scrolls
(``cms:homepage-section``), which keeps the phone's first paint fast.
"""

from __future__ import annotations

from typing import Any

from django.http import HttpRequest
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from catalog.home_selectors import get_products_by_rule
from catalog.selectors import get_category_tree
from cms.homepage_registry import REGISTRY, SectionSpec, spec_for
from cms.selectors import get_hero_slides
from core.i18n import localized
from vendors.selectors import get_popular_collections, get_stores_by_rule

EAGER_SECTIONS = 30         # sections rendered in the first response
SEEN_MAX = 120      #product ids carried in the lazy-section URL (stateless: browsing creates no session row)
AUTO_CATEGORY_BLOCKS = 6    # when a category-shopping section has no chosen categories


def _viewer_key(request: HttpRequest) -> str:
    if request.user.is_authenticated:
        return f"user-{request.user.pk}"
    return f"session-{request.session.session_key}" if request.session.session_key else ""


def is_scheduled_in(section: dict[str, Any], now=None) -> bool:
    now = now or timezone.now()
    start, end = section.get("starts_at"), section.get("ends_at")
    if start and parse_datetime(start) > now:
        return False
    if end and parse_datetime(end) < now:
        return False
    return True


def _limit(section: dict[str, Any], spec: SectionSpec) -> int:
    return section.get("item_limit") or spec.default_limit or 10


def _rule(section: dict[str, Any], spec: SectionSpec) -> str:
    chosen = section.get("rule")
    return chosen if chosen and (not spec.rules or chosen in spec.rules) else spec.default_rule


def _categories(section: dict[str, Any], limit: int) -> list:
    """The admin's chosen categories (in the tree's order), else the first root categories."""
    tree = get_category_tree()
    ids = section.get("category_ids") or []
    if ids:
        chosen = [c for c in tree if c.pk in ids]
        # subcategories chosen directly are not in the root tree: look them up
        missing = [i for i in ids if i not in {c.pk for c in chosen}]
        if missing:
            from catalog.models import Category

            chosen += list(Category.objects.filter(pk__in=missing, is_active=True))
        return chosen[:limit]
    return tree[:limit]


def resolve_section(section: dict[str, Any], request: HttpRequest, seen: set[int], *, preview: bool = False) -> dict[str, Any] | None:
    """Context for one section's template, or ``None`` when it has nothing to show (it is then not rendered)."""
    spec = spec_for(section["section_type"])
    if spec is None:
        return None
    limit = _limit(section, spec)
    ctx: dict[str, Any] = {
        "section": section,
        "spec": spec,
        "title": localized(section, "title") or spec.default_title,
        "subtitle": localized(section, "subtitle"),
        "view_all_url": section.get("view_all_url") or spec.default_view_all,
        "layout": section.get("layout") or "grid",
        "desktop_banner": section.get("desktop_banner") or "",
        "mobile_banner": section.get("mobile_banner") or "",
        "inactive_preview": preview and not section.get("is_active", True),
    }
    exclude = seen if section.get("dedupe", True) else set()
    kind = spec.kind

    if kind == "products":
        products = get_products_by_rule(
            rule=_rule(section, spec), limit=limit, category_ids=section.get("category_ids") or (),
            vendor_ids=section.get("vendor_ids") or (), product_ids=section.get("product_ids") or (),
            exclude_ids=exclude, viewer_key=_viewer_key(request),
        )
        if not products:
            return None
        seen.update(p.pk for p in products)
        ctx["products"] = products
    elif kind == "stores":
        stores = get_stores_by_rule(
            rule=spec.default_rule, limit=limit, vendor_ids=section.get("vendor_ids") or (),
            emirate=request.session.get("delivery_emirate", ""),
        )
        if not stores:
            return None
        ctx["stores"] = stores
    elif kind == "categories":
        categories = _categories(section, limit)
        if not categories:
            return None
        ctx["categories"] = categories
    elif kind == "subcategories":
        from catalog.models import Category

        selected = section.get("category_ids") or []
        qs = Category.objects.filter(is_active=True, parent__is_active=True).select_related("parent").order_by("parent__display_order", "display_order", "name")
        if selected:
            qs = qs.filter(pk__in=selected)
        subs = list(qs[:limit])
        if not subs:
            return None
        ctx["subcategories"] = subs
    elif kind == "collections":
        collections = get_popular_collections(limit=limit, vendor_ids=section.get("vendor_ids") or ())
        if not collections:
            return None
        ctx["collections"] = collections
    elif kind == "reviews":
        from catalog.selectors import get_recent_approved_reviews

        reviews = get_recent_approved_reviews(limit=limit)
        if not reviews:
            return None
        ctx["reviews"] = reviews
    elif kind == "hero":
        ctx["hero_slides"] = get_hero_slides()
        ctx["promo_categories"] = _categories(section, 3)
    elif kind == "tabs":
        tabs = _categories(section, 6)
        products = get_products_by_rule(rule="new_arrivals", limit=limit, exclude_ids=exclude)
        if not products:
            return None
        seen.update(p.pk for p in products)
        ctx.update(tabs=tabs, products=products, tab_limit=limit)
    elif kind == "category_blocks":
        chosen = _categories(section, 12) if section.get("category_ids") else get_category_tree()
        rule = _rule(section, spec)
        blocks = []
        for category in chosen:
            products = get_products_by_rule(rule=rule, limit=limit, category_ids=[category.pk], exclude_ids=exclude)
            if products:
                seen.update(p.pk for p in products)
                exclude = exclude | {p.pk for p in products} if section.get("dedupe", True) else exclude
                blocks.append({"category": category, "products": products})
            if not section.get("category_ids") and len(blocks) >= AUTO_CATEGORY_BLOCKS:
                break
        if not blocks:
            return None
        ctx["blocks"] = blocks
    elif kind == "composite":      # deals banner + featured stores
        deals = get_products_by_rule(rule="deals", limit=12)
        stores = get_stores_by_rule(rule="featured", limit=limit, vendor_ids=section.get("vendor_ids") or ())
        if not deals and not stores:
            return None
        ctx.update(deals_max_discount=max((p.discount_percent for p in deals), default=0), stores=stores)
    elif spec.type == "marketing_features":
        cards = [c for c in (section.get("config") or {}).get("cards", []) if isinstance(c, dict) and c.get("title")]
        if not cards:
            return None
        ctx["cards"] = cards
    elif spec.type == "help_support":
        from cms.models import FAQItem

        faqs = [f for f in FAQItem.objects.all()[: limit * 2] if f.is_live][:limit]
        ctx["faqs"] = faqs
    return ctx


def build_page(request: HttpRequest, sections: list[dict[str, Any]], *, preview: bool = False) -> list[dict[str, Any]]:
    """
    Blocks for the homepage in the admin's order.

    A block is either a resolved context (render ``block.spec.template``) or ``{"lazy": True, ...}``,
    a placeholder that loads itself on scroll. Sections that resolve to nothing are dropped.
    """
    now = timezone.now()
    seen: set[int] = set()
    blocks: list[dict[str, Any]] = []
    eager = 0
    for section in sections:
        spec = spec_for(section["section_type"])
        if spec is None or (not preview and not is_scheduled_in(section, now)):
            continue
        if spec.lazy_ok and eager >= EAGER_SECTIONS and not preview:
            blocks.append({"lazy": True, "section": section, "spec": spec})
            continue
        ctx = resolve_section(section, request, seen, preview=preview)
        if ctx is None:
            continue
        eager += 1
        blocks.append(ctx)
    seen_param = ",".join(str(pk) for pk in sorted(seen)[:SEEN_MAX])
    for block in blocks:
        if block.get("lazy"):
            block["seen_param"] = seen_param
    return blocks


def resolve_lazy(request: HttpRequest, section: dict[str, Any]) -> dict[str, Any] | None:
    """One deferred section, excluding the products the inline sections already showed."""
    seen = {int(part) for part in request.GET.get("seen", "").split(",")[:SEEN_MAX] if part.isdigit()}
    return resolve_section(section, request, seen)
