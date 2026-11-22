"""Finance app configuration."""

from __future__ import annotations

from django.apps import AppConfig


class FinanceConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "finance"
    verbose_name = "Finance & commission"

    def ready(self) -> None:
        from core.audit import register_config_audit
        from finance.models import CommissionRule

        register_config_audit(CommissionRule, category="config", label="commission_rule")

        from django.db.models.signals import post_migrate

        post_migrate.connect(_seed_default_rule, sender=self, dispatch_uid="finance.seed_default_rule")


def _seed_default_rule(sender, **kwargs) -> None:
    """Make sure a global commission rule exists (10 % to start; the Super Admin edits it in the dashboard)."""
    from decimal import Decimal

    from finance.models import CommissionRule

    if not CommissionRule.objects.filter(scope="global").exists():
        CommissionRule.objects.create(
            scope="global", commission_type="percent", rate=Decimal("10.0000"), is_active=True,
            notes="Default marketplace commission - edit in Commission rules.",
        )
