"""Template helpers for the admin dashboard."""

from __future__ import annotations

from django import template
from django.urls import reverse

register = template.Library()


@register.simple_tag
def cell_value(obj, column):
    """Resolve a column's value from an object, supporting dotted paths + callables."""
    name = column.get("name")
    if not name:
        return ""
    value = obj
    for part in name.split("."):
        if value is None:
            return ""
        value = getattr(value, part, None)
        if callable(value):
            value = value()
    return value


@register.simple_tag
def row_action_url(basename, action, pk):
    """Build a dashboard CRUD url like dashboard:product-update for a given pk."""
    return reverse(f"dashboard:{basename}-{action}", args=[pk])


@register.filter
def get_item(dictionary, key):
    """Look up a dict value by variable key inside templates."""
    if hasattr(dictionary, "get"):
        return dictionary.get(key)
    return None


_STATUS_PILL = {
    "checkout_pending": "pill-amber",
    "placed_cod": "pill-amber",
    "confirmed": "pill-blue",
    "ready_to_ship": "pill-blue",
    "picked_up": "pill-blue",
    "in_transit": "pill-blue",
    "out_for_delivery": "pill-blue",
    "delivered": "pill-green",
    "cancelled": "pill-red",
    "refunded": "pill-red",
    "paid_unfulfilled": "pill-red",
    "success": "pill-green",
    "pending": "pill-amber",
    "failed": "pill-red",
    "approved": "pill-green",
    "rejected": "pill-red",
}


@register.filter
def status_pill(value):
    """Return the soft-pill CSS class for an order/payment/approval status code."""
    return _STATUS_PILL.get(str(value).lower(), "pill-gray")


_ORDER_STATUS_BADGE = {
    "pending": "bg-warning-subtle text-warning",
    "confirmed": "bg-primary-subtle text-primary",
    "processing": "bg-primary-subtle text-primary",
    "ready_for_dispatch": "bg-info-subtle text-info",
    "dispatched": "bg-info-subtle text-info",
    "delivered": "bg-success-subtle text-success",
    "partially_delivered": "bg-success-subtle text-success",
    "partially_cancelled": "bg-warning-subtle text-warning",
    "cancelled": "bg-danger-subtle text-danger",
    # vendors / products / commission
    "active": "bg-success-subtle text-success",
    "approved": "bg-success-subtle text-success",
    "earned": "bg-success-subtle text-success",
    "suspended": "bg-danger-subtle text-danger",
    "rejected": "bg-danger-subtle text-danger",
    "void": "bg-secondary-subtle text-secondary",
}


@register.filter
def order_status_badge(value):
    """Return the Bootstrap 'bg-X-subtle text-X' class pair for an order status code."""
    return _ORDER_STATUS_BADGE.get(str(value).lower(), "bg-secondary-subtle text-secondary")


@register.filter
def primary_image(product):
    """Return the URL of a product's primary (or first) image, else empty string."""
    try:
        images = list(product.images.all())
    except (AttributeError, ValueError):
        return ""
    if not images:
        return ""
    chosen = next((im for im in images if im.is_primary), images[0])
    try:
        return chosen.image.url if chosen.image else ""
    except ValueError:
        return ""
