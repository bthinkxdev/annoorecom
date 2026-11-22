"""Vendors app configuration."""

from __future__ import annotations

from django.apps import AppConfig


class VendorsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "vendors"
    verbose_name = "Vendors & storefronts"

    def ready(self) -> None:
        from core.audit import register_config_audit
        from vendors.models import Vendor

        register_config_audit(
            Vendor,
            category="vendor",
            label="vendor",
            exclude=("updated_at", "created_at", "logo", "banner"),
        )
