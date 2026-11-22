"""Cms application configuration."""

from __future__ import annotations

from django.apps import AppConfig


class CmsConfig(AppConfig):
    """Django app config for CMS pages, banners, and editorial content."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "cms"
    verbose_name = "CMS"

    def ready(self) -> None:
        """Import signal modules when Django starts."""
        import cms.signals  # noqa: F401

        from django.db.models.signals import post_migrate

        post_migrate.connect(_seed_homepage, sender=self, dispatch_uid="cms.seed_homepage")
        post_migrate.connect(_seed_policies, sender=self, dispatch_uid="cms.seed_policies")


DEFAULT_HOMEPAGE_SECTIONS = (
    ("shop_by_category", "Shop by category", 10),
    ("new_arrivals", "Latest from our stores", 20),
    ("featured_products", "Featured products", 30),
    ("best_sellers", "Best sellers", 40),
    ("category_products", "Browse every category", 50),
    ("reviews", "What customers say", 60),
    ("newsletter", "Stay in the loop", 70),
)


def _seed_homepage(sender, **kwargs) -> None:
    """Give a fresh install a working homepage layout. Does nothing once any section exists."""
    from cms.models import HomepageSection

    if HomepageSection.objects.exists():
        return
    HomepageSection.objects.bulk_create(
        HomepageSection(section_type=kind, title=title, display_order=order, is_active=True, config={})
        for kind, title, order in DEFAULT_HOMEPAGE_SECTIONS
    )


def _seed_policies(sender, **kwargs) -> None:
    """Create any default policy document that is missing (by slug); never touches existing ones."""
    from cms.default_policies import DEFAULT_POLICIES
    from cms.models import PolicyDocument

    existing = set(PolicyDocument.objects.values_list("slug", flat=True))
    PolicyDocument.objects.bulk_create(
        PolicyDocument(
            slug=slug,
            title=title,
            policy_type=policy_type,
            meta_description=description,
            body=body.strip(),
            is_published=True,
        )
        for slug, title, policy_type, description, body in DEFAULT_POLICIES
        if slug not in existing
    )
