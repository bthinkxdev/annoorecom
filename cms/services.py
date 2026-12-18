"""Write operations and business rules for the cms app."""

from __future__ import annotations

from typing import Any

from django.core.cache import cache

from cms.models import HomepageSection
from cms.selectors import HOMEPAGE_SECTIONS_CACHE_KEY, HOMEPAGE_SECTIONS_CACHE_TTL


def build_homepage_sections_snapshot(*, include_inactive: bool = False) -> list[dict[str, Any]]:
    """
    Serializable snapshot of the homepage sections, in display order.

    Active sections only (what visitors see) unless ``include_inactive`` (the builder's preview).
    Query guarantee: 1 SELECT on cms_homepagesection + 3 prefetches (categories, vendors, products).
    Everything in a dict is JSON-safe so the snapshot can live in Redis.
    """
    queryset = HomepageSection.objects.prefetch_related("categories", "vendors", "products").order_by("display_order", "id")
    if not include_inactive:
        queryset = queryset.filter(is_active=True)
    return [
        {
            "id": section.pk,
            "section_type": section.section_type,
            "title": section.title,
            "title_ar": section.title_ar,
            "subtitle": section.subtitle,
            "subtitle_ar": section.subtitle_ar,
            "display_order": section.display_order,
            "is_active": section.is_active,
            "layout": section.layout,
            "item_limit": section.item_limit,
            "view_all_url": section.view_all_url,
            "rule": section.rule,
            "dedupe": section.dedupe,
            "starts_at": section.starts_at.isoformat() if section.starts_at else None,
            "ends_at": section.ends_at.isoformat() if section.ends_at else None,
            "desktop_banner": section.desktop_banner.url if section.desktop_banner else "",
            "mobile_banner": section.mobile_banner.url if section.mobile_banner else "",
            "category_ids": [c.pk for c in section.categories.all()],
            "vendor_ids": [v.pk for v in section.vendors.all()],
            "product_ids": sorted(p.pk for p in section.products.all()),
            "config": section.config or {},
        }
        for section in queryset
    ]


def refresh_homepage_cache() -> int:
    """
    Rebuild and store the homepage sections Redis snapshot.

    Returns:
        Number of sections written to cache.
    """
    snapshot = build_homepage_sections_snapshot()
    try:
        cache.set(HOMEPAGE_SECTIONS_CACHE_KEY, snapshot, timeout=HOMEPAGE_SECTIONS_CACHE_TTL)
    except Exception:
        pass
    return len(snapshot)
