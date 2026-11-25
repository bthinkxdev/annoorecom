"""Read-only vendor queries for the storefront (homepage sections, directories)."""

from __future__ import annotations

from typing import Iterable, Sequence

from django.db.models import Count, Q

from catalog.models import Collection, Product
from vendors.models import Vendor, VendorStatus


def listed_vendors():
    """Vendors whose storefront is live and that may appear on the marketplace."""
    return Vendor.objects.filter(
        status=VendorStatus.ACTIVE, store_visible=True, allow_marketplace_listing=True, marketplace_enabled=True
    )


def get_stores_by_rule(
    *, rule: str, limit: int, vendor_ids: Sequence[int] = (), emirate: str = "", exclude_ids: Iterable[int] = ()
) -> list[Vendor]:
    """
    Stores for a homepage section. ``vendor_ids`` (hand-picked) win over the rule and keep their order.

    Rules: ``featured`` (admin-featured first, then newest), ``top_rated`` (highest store rating),
    ``newest`` (most recently approved), ``local`` (the visitor's emirate, else all UAE stores).
    """
    qs = listed_vendors().exclude(pk__in=list(exclude_ids))
    if vendor_ids:
        by_id = {v.pk: v for v in qs.filter(pk__in=vendor_ids)}
        return [by_id[i] for i in vendor_ids if i in by_id][:limit]
    if rule == "top_rated":
        qs = qs.filter(rating__isnull=False).order_by("-rating", "-rating_count", "-created_at")
    elif rule == "newest":
        qs = qs.order_by("-approved_at", "-created_at")
    elif rule == "local":
        if emirate:
            qs = qs.filter(emirate=emirate)
        qs = qs.order_by("-is_featured", "-rating", "-created_at")
    else:
        qs = qs.order_by("-is_featured", "-created_at")
    return list(qs[:limit])


def get_popular_collections(*, limit: int, vendor_ids: Sequence[int] = ()) -> list[Collection]:
    """Active vendor collections that currently hold at least one marketplace-visible product, biggest first."""
    visible = Q(products__in=Product.objects.marketplace())
    qs = (
        Collection.objects.filter(is_active=True, vendor__in=listed_vendors())
        .annotate(product_count=Count("products", filter=visible, distinct=True))
        .filter(product_count__gt=0)
        .select_related("vendor")
        .order_by("-product_count", "display_order", "name")
    )
    if vendor_ids:
        qs = qs.filter(vendor_id__in=vendor_ids)
    return list(qs[:limit])
