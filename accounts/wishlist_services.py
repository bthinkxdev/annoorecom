"""Wishlist services (including signed share links)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Optional

from django.contrib.auth.models import User
from django.core import signing
from django.db import transaction
from django.http import HttpRequest
from django.utils import timezone

from accounts.models import (
    CustomerProfile,
    Wishlist,
    WishlistItem,
)


WISHLIST_SHARE_SALT = "accounts.wishlist-share"












@transaction.atomic
def get_or_create_wishlist(*, request: HttpRequest) -> Wishlist:
    """Return the persistent wishlist for the current user or guest session."""
    if not request.session.session_key:
        request.session.create()

    if request.user.is_authenticated and hasattr(request.user, "customer_profile"):
        wishlist, _ = Wishlist.objects.get_or_create(
            customer_profile=request.user.customer_profile,
        )
        return wishlist

    return Wishlist.objects.get_or_create(session_key=request.session.session_key)[0]


@transaction.atomic
def add_to_wishlist(*, wishlist: Wishlist, product_id: int) -> WishlistItem:
    """Add a product to a wishlist."""
    item, _ = WishlistItem.objects.get_or_create(wishlist=wishlist, product_id=product_id)
    return item


@transaction.atomic
def remove_from_wishlist(*, wishlist: Wishlist, product_id: int) -> None:
    """Remove a product from a wishlist."""
    WishlistItem.objects.filter(wishlist=wishlist, product_id=product_id).delete()


def generate_wishlist_share_token(*, wishlist: Wishlist) -> str:
    """Create a signed share token for read-only wishlist access."""
    token = signing.dumps({"wishlist_id": wishlist.pk}, salt=WISHLIST_SHARE_SALT)
    wishlist.share_token = token
    wishlist.save(update_fields=["share_token", "updated_at"])
    return token



