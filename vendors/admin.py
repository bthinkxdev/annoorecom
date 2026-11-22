"""Django admin for vendors (day-to-day management is in the dashboard)."""

from __future__ import annotations

from django.contrib import admin

from vendors.models import Vendor


@admin.register(Vendor)
class VendorAdmin(admin.ModelAdmin):
    list_display = ("store_name", "business_name", "status", "approval_mode", "store_visible", "created_at")
    list_filter = ("status", "approval_mode", "store_visible")
    search_fields = ("store_name", "business_name", "user__email", "phone")
    prepopulated_fields = {"slug": ("store_name",)}
