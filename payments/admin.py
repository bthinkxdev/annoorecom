"""Django admin registrations for the payments app."""

from __future__ import annotations

from django.contrib import admin

from payments.models import PaymentRefund, PaymentTransaction, WebhookEvent


@admin.register(PaymentTransaction)
class PaymentTransactionAdmin(admin.ModelAdmin):
    list_display = ("pk", "order", "gateway_key", "amount", "status", "created_at")
    list_filter = ("gateway_key", "status")


@admin.register(PaymentRefund)
class PaymentRefundAdmin(admin.ModelAdmin):
    list_display = ("pk", "payment", "amount", "status", "external_id", "created_at")
    list_filter = ("status",)
    raw_id_fields = ("payment", "vendor_order")


@admin.register(WebhookEvent)
class WebhookEventAdmin(admin.ModelAdmin):
    list_display = ("event_id", "gateway_key", "event_type", "created_at")
    list_filter = ("event_type",)
    search_fields = ("event_id",)
