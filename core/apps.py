"""Core application configuration."""

from __future__ import annotations

from django.apps import AppConfig


class CoreConfig(AppConfig):
    """Django app config for shared mixins, currency, and platform utilities."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "core"
    verbose_name = "Core"

    def ready(self) -> None:
        """Import signal modules when Django starts."""
        import core.signals  # noqa: F401
        from core.audit import register_config_audit
        from core.models import Currency, SiteSettings

        register_config_audit(SiteSettings, label="site_settings")
        register_config_audit(Currency, label="currency")

        from django.db.models.signals import post_migrate

        post_migrate.connect(_seed_roles, sender=self, dispatch_uid="core.seed_roles")


def _seed_roles(sender, **kwargs) -> None:
    """After migrate: make sure marketplace permissions exist, then seed the staff role groups."""
    from django.contrib.auth.management import create_permissions

    from core.roles import ensure_role_groups

    create_permissions(sender, verbosity=0, using=kwargs.get("using", "default"))
    ensure_role_groups()
    ensure_reference_data()


def ensure_reference_data() -> None:
    """
    Idempotent baseline data every install needs (so the schema migration stays a single clean 0001):
    the one UAE currency (AED) and the site-settings row. Never overwrites existing values.
    """
    from decimal import Decimal

    from core.models import Currency, SiteSettings

    aed, _ = Currency.objects.get_or_create(
        code="AED",
        defaults={"symbol": "AED", "exchange_rate_to_base": Decimal("1.00000000"), "is_default": True, "is_active": True},
    )
    site, created = SiteSettings.objects.get_or_create(pk=1)
    if created or site.default_currency_id is None:
        site.default_currency = aed
        site.save(update_fields=["default_currency"])
