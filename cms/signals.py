"""Cross-app signal handlers for the cms app (side effects only)."""

from __future__ import annotations

from django.db.models.signals import m2m_changed, post_delete, post_save
from django.dispatch import receiver

from cms.models import BlogPost, FAQItem, HomepageSection, Page, PolicyDocument
from cms.tasks import refresh_homepage_cache_task


def _refresh_homepage_cache() -> None:
    from django.core.cache import cache

    from cms.selectors import PUBLISHED_PAGES_CACHE_KEY, PUBLISHED_POLICIES_CACHE_KEY
    from cms.services import refresh_homepage_cache

    cache.delete_many([PUBLISHED_POLICIES_CACHE_KEY, PUBLISHED_PAGES_CACHE_KEY])

    refresh_homepage_cache()
    try:
        refresh_homepage_cache_task.delay()
    except Exception:
        pass


@receiver(post_save, sender=HomepageSection)
def homepage_section_saved(sender, instance: HomepageSection, **kwargs) -> None:
    _refresh_homepage_cache()


@receiver(m2m_changed, sender=HomepageSection.categories.through)
@receiver(m2m_changed, sender=HomepageSection.vendors.through)
@receiver(m2m_changed, sender=HomepageSection.products.through)
def homepage_section_links_changed(sender, **kwargs) -> None:
    if kwargs.get("action", "").startswith("post_"):
        _refresh_homepage_cache()


@receiver(post_delete, sender=HomepageSection)
def homepage_section_deleted(sender, instance: HomepageSection, **kwargs) -> None:
    _refresh_homepage_cache()


for _sender in (BlogPost, Page, FAQItem, PolicyDocument):
    post_save.connect(
        lambda sender, instance, **kwargs: _refresh_homepage_cache(),
        sender=_sender,
    )
    post_delete.connect(
        lambda sender, instance, **kwargs: _refresh_homepage_cache(),
        sender=_sender,
    )
