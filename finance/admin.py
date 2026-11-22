"""Django admin for finance (ledger & settlements are append-only: view only)."""

from __future__ import annotations

from django.contrib import admin

from finance.models import CommissionEntry, CommissionRule, LedgerEntry, Settlement


@admin.register(CommissionRule)
class CommissionRuleAdmin(admin.ModelAdmin):
    list_display = ("__str__", "scope", "commission_type", "rate", "is_active")
    list_filter = ("scope", "commission_type", "is_active")


class _ReadOnly(admin.ModelAdmin):
    def has_add_permission(self, request) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        return False


@admin.register(CommissionEntry)
class CommissionEntryAdmin(_ReadOnly):
    list_display = ("vendor_order", "amount", "status", "earned_at")
    list_filter = ("status",)


@admin.register(LedgerEntry)
class LedgerEntryAdmin(_ReadOnly):
    list_display = ("vendor", "entry_type", "amount", "vendor_order", "created_at")
    list_filter = ("entry_type", "vendor")


@admin.register(Settlement)
class SettlementAdmin(_ReadOnly):
    list_display = ("vendor", "amount", "payment_method", "payment_date", "transaction_reference")
