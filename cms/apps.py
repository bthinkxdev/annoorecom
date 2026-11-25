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


# (type, active on a fresh install). Every section type is created so the admin can switch any on;
# the ones off by default would duplicate another section or need curated content. Sections that
# have nothing to show hide themselves, so a young marketplace still looks complete.
DEFAULT_HOMEPAGE_SECTIONS = (
    ("hero_slider", True),
    ("quick_navigation", True),
    ("benefits", True),
    ("shop_by_category", True),
    ("shop_by_subcategory", False),
    ("deals_featured_row", True),
    ("todays_deals", False),
    ("deals_under_50", False),
    ("deals_under_100", False),
    ("biggest_discounts", False),
    ("best_sellers", True),
    ("new_arrivals", False),
    ("featured_products", False),
    ("top_rated_products", True),
    ("customer_favourites", True),
    ("recently_viewed", True),
    ("discover_tabs", True),
    ("category_products", True),
    ("featured_stores", False),
    ("top_rated_stores", True),
    ("new_stores", True),
    ("local_stores", False),
    ("popular_collections", True),
    ("reviews", True),
    ("marketing_features", False),
    ("why_annoor", True),
    ("become_vendor", False),
    ("app_promo", True),
    ("newsletter", False),
    ("help_support", True),
)


def _seed_homepage(sender, **kwargs) -> None:
    """
    Give a fresh install a complete Homepage Builder layout (one section of every type, in the
    recommended order). An install still on the pre-builder layout (no section of any builder-era
    type) is moved to it once; after that the admin's layout is never touched.
    """
    from cms.homepage_registry import REGISTRY
    from cms.models import HomepageSection

    builder_era = set(REGISTRY) - {"shop_by_category", "new_arrivals", "featured_products", "best_sellers", "category_products", "reviews", "newsletter"}
    existing = set(HomepageSection.objects.values_list("section_type", flat=True))
    if existing and existing & builder_era:
        return
    HomepageSection.objects.all().delete()
    HomepageSection.objects.bulk_create(
        HomepageSection(section_type=kind, title="", display_order=(index + 1) * 10, is_active=active, config={})
        for index, (kind, active) in enumerate(DEFAULT_HOMEPAGE_SECTIONS)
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
