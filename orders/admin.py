"""Django admin registrations for the orders app (read-mostly; use the dashboard for workflow)."""

from __future__ import annotations

from django.contrib import admin

from orders.models import Order, OrderItem, OrderStatusHistory, VendorOrder


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0
    readonly_fields = [f.name for f in OrderItem._meta.fields]
    can_delete = False

    def has_add_permission(self, request, obj=None) -> bool:
        return False


class VendorOrderInline(admin.TabularInline):
    model = VendorOrder
    extra = 0
    fields = ("reference", "vendor", "status", "total")
    readonly_fields = fields
    can_delete = False

    def has_add_permission(self, request, obj=None) -> bool:
        return False


class OrderStatusHistoryInline(admin.TabularInline):
    model = OrderStatusHistory
    extra = 0
    readonly_fields = ("vendor_order", "from_status", "to_status", "changed_by", "changed_at", "note")
    can_delete = False

    def has_add_permission(self, request, obj=None) -> bool:
        return False


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ("order_number", "public_reference", "customer_profile", "order_status", "source", "total_amount", "created_at")
    list_filter = ("order_status", "source")
    search_fields = ("order_number", "public_reference")
    readonly_fields = ("order_status",)
    inlines = [VendorOrderInline, OrderItemInline, OrderStatusHistoryInline]


@admin.register(VendorOrder)
class VendorOrderAdmin(admin.ModelAdmin):
    list_display = ("reference", "vendor", "status", "total", "created_at")
    list_filter = ("status", "vendor")
    search_fields = ("reference",)
    readonly_fields = ("status",)
