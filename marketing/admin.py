"""Django admin registrations for the marketing app."""

from __future__ import annotations

from django.contrib import admin

from marketing.models import NewsletterSubscriber


@admin.register(NewsletterSubscriber)
class NewsletterSubscriberAdmin(admin.ModelAdmin):
    list_display = ("email", "is_active", "unsubscribed_at", "created_at")
    list_filter = ("is_active",)
    search_fields = ("email",)
