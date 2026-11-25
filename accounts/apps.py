"""Accounts application configuration."""

from __future__ import annotations

from django.apps import AppConfig


class AccountsConfig(AppConfig):
    """Django app config for user authentication, profiles, and address book."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "accounts"
    verbose_name = "Accounts"

    def ready(self) -> None:
        # The Django admin has its own password login form: give it the same failed-login lockout.
        from django.contrib import admin

        from accounts.login_guard import guard_admin_login

        if not getattr(admin.site.login, "_login_guarded", False):
            guarded = guard_admin_login(admin.site.login)
            guarded._login_guarded = True
            admin.site.login = guarded
