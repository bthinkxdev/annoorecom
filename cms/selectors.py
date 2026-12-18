"""Read-only query functions for the cms app; views must not call the ORM directly."""

from __future__ import annotations

from typing import Any

from django.core.cache import cache

HOMEPAGE_SECTIONS_CACHE_KEY = "cms:homepage_sections:active:v2"
HOMEPAGE_SECTIONS_CACHE_TTL = 300


PUBLISHED_POLICIES_CACHE_KEY = "cms:published_policies:v2"
PUBLISHED_PAGES_CACHE_KEY = "cms:published_pages:v2"
SITE_LINKS_TTL = 300


def get_active_homepage_sections() -> list[dict[str, Any]]:
    """
    Return ordered active homepage sections from the Redis-cached snapshot.

    Query guarantee: 0 DB queries on cache hit. On cache miss the Celery task
    `cms.tasks.refresh_homepage_cache` repopulates the snapshot (1 SELECT).

    Cache key: cms:homepage_sections:active:v1
    TTL: 300 seconds (HOMEPAGE_SECTIONS_CACHE_TTL)

    Returns:
        List of section dicts with keys: id, section_type, title, display_order, config.
    """
    cached = cache.get(HOMEPAGE_SECTIONS_CACHE_KEY)
    if cached is not None:
        return cached

    from cms.services import build_homepage_sections_snapshot

    snapshot = build_homepage_sections_snapshot()
    try:
        cache.set(HOMEPAGE_SECTIONS_CACHE_KEY, snapshot, timeout=HOMEPAGE_SECTIONS_CACHE_TTL)
    except Exception:
        pass
    return snapshot


def get_hero_slides() -> list[dict[str, Any]]:
    """
    Return active hero slides (uploaded photos/videos) ordered for display.

    Query guarantee: exactly 1 SELECT on cms_heroslide.

    Returns:
        List of slide dicts with keys: type, src, poster, title.
        Slides without any media file are skipped.
    """
    from cms.models import HeroSlide

    slides: list[dict[str, Any]] = []
    for slide in HeroSlide.objects.filter(is_active=True).order_by("display_order", "id"):
        src = slide.media_src
        if not src:
            continue
        slides.append(
            {
                "type": slide.media_type,
                "src": src,
                "poster": slide.poster_src,
                "title": slide.title,
                "title_ar": slide.title_ar,
            }
        )
    return slides


def get_published_policies() -> list:
    """
    Live policy documents for the sidebar and footer: the standard set first (in its
    defined order), then any extra documents the admin added, alphabetically.

    Query guarantee: 1 SELECT on cms_policydocument on a cache miss, none on a hit (5 minutes;
    cleared whenever a policy is saved or deleted, see cms.signals).
    """
    from django.db.models import Q
    from django.utils import timezone

    cached = cache.get(PUBLISHED_POLICIES_CACHE_KEY)
    if cached is not None:
        return cached

    from cms.default_policies import POLICY_SLUG_ORDER
    from cms.models import PolicyDocument

    docs = PolicyDocument.objects.filter(is_published=True).filter(
        Q(publish_at__isnull=True) | Q(publish_at__lte=timezone.now())
    )
    rank = {slug: i for i, slug in enumerate(POLICY_SLUG_ORDER)}
    result = sorted(docs, key=lambda d: (rank.get(d.slug, len(rank)), d.title.lower()))
    cache.set(PUBLISHED_POLICIES_CACHE_KEY, result, SITE_LINKS_TTL)
    return result


def get_published_pages() -> list:
    """Published CMS pages for the footer links (cached like the policies; cleared on save/delete)."""
    from cms.models import Page

    cached = cache.get(PUBLISHED_PAGES_CACHE_KEY)
    if cached is not None:
        return cached
    result = list(Page.objects.filter(is_published=True))
    cache.set(PUBLISHED_PAGES_CACHE_KEY, result, SITE_LINKS_TTL)
    return result
