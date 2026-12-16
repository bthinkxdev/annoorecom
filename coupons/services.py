"""Coupon validation, discount calculation and redemption.

Everything money-related is server-side: the cart summary and ``checkout.services.place_order``
both call :func:`evaluate_coupon`, so the discount a customer sees is the discount stored on the
order. At placement the coupon row is locked and re-evaluated inside the order transaction, which
is what makes usage limits safe under concurrent checkouts.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Optional

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from core import audit
from core.money import ZERO, percent_of, quantize_aed
from coupons.models import Coupon, CouponRedemption, DiscountType


class CouponError(Exception):
    """A coupon cannot be used; the message is safe to show to the customer."""


@dataclass
class CouponApplication:
    coupon: Coupon
    vendor_quote: Any      # checkout.pricing.VendorQuote (None for marketplace coupons)
    discount: Decimal      # VAT-inclusive AED taken off


def normalize_code(raw: str) -> str:
    return re.sub(r"\s+", "", raw or "").upper()[:32]


def normalize_email_identity(email: str) -> str:
    """Collapse the aliases of one mailbox (``+tag``, gmail dots, googlemail.com) so limits cannot be dodged."""
    email = (email or "").strip().lower()
    local, _at, domain = email.rpartition("@")
    if not _at:
        return email
    local = local.split("+", 1)[0]
    if domain in ("gmail.com", "googlemail.com"):
        domain = "gmail.com"
        local = local.replace(".", "")
    return f"{local}@{domain}"


def customer_key(*, profile_id: Optional[int] = None, email: str = "") -> str:
    """Stable identity for per-customer limits: the account, or the (alias-normalised) email for guests."""
    if profile_id:
        return f"u:{profile_id}"
    return f"e:{normalize_email_identity(email)}" if email else ""


def evaluate_coupon(*, code: str, quote: Any, key: str = "", lock: bool = False) -> CouponApplication:
    """
    Validate ``code`` against an UNDISCOUNTED ``CartQuote`` and compute the discount.

    ``lock=True`` row-locks the coupon (use inside the order transaction).
    """
    code = normalize_code(code)
    if not code:
        raise CouponError("Enter a coupon code.")
    queryset = Coupon.objects.select_related("vendor")
    if lock:
        queryset = queryset.select_for_update(of=("self",))
    coupon = queryset.filter(code=code).first()
    if coupon is None or not coupon.is_active or (coupon.vendor_id and not coupon.vendor.is_selling):
        raise CouponError("This coupon code is not valid.")

    now = timezone.now()
    if coupon.starts_at and now < coupon.starts_at:
        raise CouponError("This coupon is not active yet.")
    if coupon.ends_at and now > coupon.ends_at:
        raise CouponError("This coupon has expired.")

    if coupon.vendor_id:
        vendor_quote = next((v for v in quote.vendors if v.vendor.pk == coupon.vendor_id), None)
        if vendor_quote is None:
            raise CouponError(f"This coupon is only valid for items from {coupon.vendor.store_name}.")
        items_gross = vendor_quote.items_gross
        if items_gross < coupon.min_order_amount:
            raise CouponError(
                f"Spend at least AED {quantize_aed(coupon.min_order_amount)} on {coupon.vendor.store_name} items to use this coupon."
            )
    else:
        vendor_quote = None
        items_gross = sum((v.items_gross for v in quote.vendors), ZERO)
        if items_gross < coupon.min_order_amount:
            raise CouponError(f"Spend at least AED {quantize_aed(coupon.min_order_amount)} to use this coupon.")
    if coupon.usage_limit is not None and coupon.times_used >= coupon.usage_limit:
        raise CouponError("This coupon has been fully redeemed.")
    if key and coupon.per_customer_limit is not None:
        used = CouponRedemption.objects.filter(coupon=coupon, customer_key=key).count()
        if used >= coupon.per_customer_limit:
            raise CouponError("You have already used this coupon.")

    if coupon.discount_type == DiscountType.PERCENT:
        amount = percent_of(items_gross, coupon.value)
        if coupon.max_discount_amount is not None:
            amount = min(amount, quantize_aed(coupon.max_discount_amount))
    else:
        amount = quantize_aed(coupon.value)
    amount = min(amount, items_gross)
    if amount <= ZERO:
        raise CouponError("This coupon does not reduce your order.")
    return CouponApplication(coupon=coupon, vendor_quote=vendor_quote, discount=amount)


def apply_coupon_to_cart(*, cart: Any, code: str) -> CouponApplication:
    """Attach ``code`` to the cart if it is valid for the cart as it stands right now."""
    from cart.selectors import get_cart_summary

    previous = cart.coupon_code
    cart.coupon_code = normalize_code(code)
    summary = get_cart_summary(cart=cart)
    if summary.coupon_error or summary.coupon is None:
        cart.coupon_code = previous
        raise CouponError(summary.coupon_error or "This coupon code is not valid.")
    cart.save(update_fields=["coupon_code", "updated_at"])
    return summary.coupon


def remove_coupon_from_cart(*, cart: Any) -> None:
    if cart.coupon_code:
        cart.coupon_code = ""
        cart.save(update_fields=["coupon_code", "updated_at"])


@transaction.atomic
def release_redemptions(*, order: Any) -> None:
    """Give back the coupon use of an order that was never paid for."""
    redemption = CouponRedemption.objects.filter(order=order).first()
    if redemption is None:
        return
    redemption.delete()
    Coupon.objects.filter(pk=redemption.coupon_id, times_used__gt=0).update(times_used=F("times_used") - 1)


def redeem_coupon(*, application: CouponApplication, order: Any, vendor_order: Any, key: str) -> None:
    """Record the redemption and count it. Call inside the order transaction, after ``evaluate_coupon(lock=True)``."""
    with transaction.atomic():
        CouponRedemption.objects.create(
            coupon=application.coupon,
            order=order,
            vendor_order=vendor_order,
            customer_key=key or "unknown",
            amount=application.discount,
        )
        Coupon.objects.filter(pk=application.coupon.pk).update(times_used=F("times_used") + 1)
    audit.record(
        category="financial",
        action="coupon.redeemed",
        obj=application.coupon,
        changes={"order": order.order_number, "vendor": application.coupon.vendor.store_name if application.coupon.vendor else "Marketplace", "amount": application.discount},
    )
