"""Write operations and business rules for the checkout app (COD, multi-vendor).

Flow:
  1. ``create_checkout_session`` — one DRAFT session per cart.
  2. ``start_checkout_reservation`` — opening checkout holds stock for N minutes
     (site setting, default 15) and returns the expiry for the on-page countdown.
  3. ``place_order`` — one atomic transaction that re-validates the hold, deducts stock
     exactly once, creates the parent order, splits it into one vendor order per vendor
     (own delivery charge + VAT treatment), snapshots commission, and creates the COD
     payment record. Idempotent: a double-submit returns the same order.
"""

from __future__ import annotations

import secrets
from datetime import date
from typing import Any, Optional

from django.db import IntegrityError, transaction
from django.utils import timezone

from accounts.models import Address, CustomerProfile
from cart.models import Cart, CartItem
from cart.selectors import get_cart_summary
from catalog.exceptions import InsufficientStockError
from catalog.services import (
    consume_reservations_and_deduct_stock,
    release_session_reservations,
    reserve_for_checkout,
)
from checkout.exceptions import CheckoutSessionError
from checkout.models import CheckoutSession, CheckoutSessionStatus
from core import audit, meta_pixel
from core.models import DELIVERY_CONTACT_COLUMNS
from orders.models import Order, OrderItem, OrderSource, OrderStatus, OrderStatusHistory, VendorOrder
from orders.services import (
    generate_order_number,
    generate_public_reference,
    vendor_order_reference,
)


@transaction.atomic
def create_checkout_session(
    *,
    cart: Cart,
    customer_profile: Optional[CustomerProfile] = None,
    session_key: str = "",
    source: str = OrderSource.MARKETPLACE,
    source_vendor=None,
) -> CheckoutSession:
    """Start or return the draft checkout session for a cart (it carries a server-generated, unguessable placement key)."""
    existing = CheckoutSession.objects.filter(cart=cart, status=CheckoutSessionStatus.DRAFT).first()
    if existing:
        changed = []
        if not existing.idempotency_key:
            existing.idempotency_key = secrets.token_urlsafe(24)
            changed.append("idempotency_key")
        if existing.source != source:
            existing.source = source
            changed.append("source")
        if (existing.source_vendor_id or None) != (source_vendor.pk if source_vendor else None):
            existing.source_vendor = source_vendor
            changed.append("source_vendor")
        if changed:
            existing.save(update_fields=changed + ["updated_at"])
        return existing
    return CheckoutSession.objects.create(
        cart=cart,
        customer_profile=customer_profile,
        session_key=session_key,
        source=source,
        source_vendor=source_vendor,
        idempotency_key=secrets.token_urlsafe(24),
    )


@transaction.atomic
def update_checkout_session(
    *,
    checkout_session: CheckoutSession,
    address: Optional[Address] = None,
    delivery_date: Optional[date] = None,
    contact: Optional[dict[str, Any]] = None,
) -> CheckoutSession:
    """Persist checkout step data on the session."""
    if address is not None:
        checkout_session.address = address
    if delivery_date is not None:
        checkout_session.delivery_date = delivery_date
    if contact is not None:
        checkout_session.delivery_address_snapshot = contact
    checkout_session.save()
    return checkout_session


def start_checkout_reservation(*, session: CheckoutSession, summary=None):
    """
    Hold stock for the cart in this session. Returns the ``ReservationResult``;
    ``result.expires_at`` drives the checkout countdown timer.
    """
    summary = summary or get_cart_summary(cart=session.cart)
    return reserve_for_checkout(session=session, lines=[_LineRef(l) for l in summary.lines])


class _LineRef:
    """Adapter exposing the few attributes the stock service needs."""

    def __init__(self, line):
        self.product_id = line.product.pk
        self.variant_id = line.variant.pk if line.variant else None
        self.quantity = line.quantity


def reservation_is_active(*, session: CheckoutSession) -> bool:
    exp = session.reservation_expires_at
    return bool(exp and exp > timezone.now())


def _variant_snapshot(*, product, variant) -> tuple[str, str]:
    if variant is None:
        return "", ""
    sku = f"{product.sku}-{variant.sku_suffix}" if variant.sku_suffix else product.sku
    return variant.name, sku


def _delivery_columns(session: CheckoutSession) -> dict[str, Any]:
    """Delivery contact columns for the new order: what was typed at checkout wins over the saved address."""
    columns = {c: getattr(session, c) for c in DELIVERY_CONTACT_COLUMNS}
    if not columns["address_line1"] and session.address_id:
        addr = session.address
        profile = addr.customer_profile
        user = profile.user if profile else None
        columns.update(
            contact_name=(user.get_full_name() if user else "") or (user.username if user else ""),
            contact_email=user.email if user else "",
            contact_phone=profile.phone if profile else "",
            address_label=addr.label,
            address_line1=addr.line1,
            address_line2=addr.line2,
            address_city=addr.city,
            address_emirate=getattr(addr, "state", "") or "",
            address_postal_code=getattr(addr, "pincode", "") or "",
        )
    return columns


@transaction.atomic
def place_order(
    *,
    checkout_session_id: int,
    idempotency_key: str,
    gateway_key: str,
    customer_profile: Optional[CustomerProfile] = None,
    is_guest_checkout: bool = False,
    terms_accepted: bool = False,
) -> Order:
    """
    Atomically place a multi-vendor order from a checkout session.

    Idempotent per checkout session: placing the same session twice returns ITS order — never a duplicate,
    never a second stock deduction. ``idempotency_key`` must be server-generated (``CheckoutSession.idempotency_key``);
    it is never used to look up an order that does not belong to this session.

    Raises:
        CheckoutSessionError: session missing / not draft / empty cart.
        InsufficientStockError: stock can no longer cover the order (nothing is changed).
    """
    from core.services import get_site_settings
    from payments.registry import get_enabled_gateways
    from payments.services import process_payment

    # select_for_update without joins on nullable FKs (PostgreSQL rejects FOR UPDATE on outer joins)
    session = CheckoutSession.objects.select_for_update().filter(pk=checkout_session_id).first()
    if session is None:
        raise CheckoutSessionError("Checkout session not found.")

    if session.order_id:
        return session.order
    if session.status != CheckoutSessionStatus.DRAFT:
        raise CheckoutSessionError("Checkout session is not in draft status.")

    if gateway_key not in get_enabled_gateways():
        raise CheckoutSessionError("The selected payment method is not available.")
    if not terms_accepted:
        raise CheckoutSessionError("You must accept the terms and conditions to place an order.")

    cart = Cart.objects.select_related("currency").get(pk=session.cart_id)
    summary = get_cart_summary(cart=cart)
    if not summary.lines:
        raise CheckoutSessionError("Cart is empty.")
    quote = summary.quote

    # every vendor in the order must still be selling
    for vq in quote.vendors:
        if not vq.vendor.is_selling:
            raise CheckoutSessionError(f"{vq.vendor.store_name} is not accepting orders right now.")
    if summary.has_stock_issues:
        raise InsufficientStockError("Some items are out of stock. Please review your cart.")

    # a coupon is re-validated under a row lock, so usage limits hold when checkouts race
    coupon_application = None
    coupon_key = ""
    if summary.coupon_error:
        raise CheckoutSessionError(f"{summary.coupon_error} Remove the coupon from your cart to continue.")
    if summary.coupon:
        from coupons.services import CouponError, customer_key, evaluate_coupon

        coupon_key = customer_key(
            profile_id=customer_profile.pk if customer_profile else None, email=session.contact_email
        )
        try:
            coupon_application = evaluate_coupon(
                code=cart.coupon_code, quote=summary.quote_before_coupon, key=coupon_key, lock=True
            )
        except CouponError as exc:
            raise CheckoutSessionError(f"{exc} Remove the coupon from your cart to continue.") from exc
        if coupon_application.discount != summary.coupon.discount:
            raise CheckoutSessionError("The coupon discount changed. Please review your order and try again.")

    now = timezone.now()

    try:
        with transaction.atomic():
            order = Order.objects.create(
                customer_profile=customer_profile,
                cart=cart,
                order_number=generate_order_number(),
                public_reference=generate_public_reference(),
                idempotency_key=idempotency_key,
                source=session.source,
                source_vendor=session.source_vendor,
                order_status=OrderStatus.PENDING,
                success_at=now,
                delivery_date=session.delivery_date,
                subtotal=quote.items_net,
                delivery_charge=quote.delivery_net,
                vat_total=quote.vat_total,
                discount_total=quote.discount_total,
                coupon_code=coupon_application.coupon.code if coupon_application else "",
                total_amount=quote.total,
                currency=cart.currency,
                is_guest_checkout=is_guest_checkout,
                terms_accepted_at=now,
                **_delivery_columns(session),
            )
    except IntegrityError as exc:
        raise CheckoutSessionError("This order could not be placed. Please refresh the page and try again.") from exc

    from finance.services import create_commission_entries

    vendor_orders = []
    for index, vq in enumerate(quote.vendors):
        vorder = VendorOrder.objects.create(
            order=order,
            vendor=vq.vendor,
            reference=vendor_order_reference(order.order_number, index),
            status=OrderStatus.PENDING,
            items_net=vq.items_net,
            items_vat=vq.items_vat,
            delivery_net=vq.delivery_net,
            delivery_vat=vq.delivery_vat,
            discount_total=vq.discount,
            coupon_code=vq.coupon.code if vq.coupon else "",
            platform_discount=vq.platform_discount,
            total=vq.total,
        )
        for line in vq.lines:
            variant_name, variant_sku = _variant_snapshot(product=line.product, variant=line.variant)
            OrderItem.objects.create(
                order=order,
                vendor_order=vorder,
                product=line.product,
                variant=line.variant,
                product_name=line.product.name,
                variant_name=variant_name,
                variant_sku=variant_sku,
                quantity=line.quantity,
                unit_price=line.unit_price,
                discount_amount=line.discount,
                prices_include_vat=line.prices_include_vat,
                vat_rate=line.vat_rate,
                line_net=line.net,
                vat_amount=line.vat,
                line_total=line.gross,
            )
        create_commission_entries(vendor_order=vorder)
        if coupon_application and vq.coupon is not None:
            from coupons.services import redeem_coupon

            redeem_coupon(application=coupon_application, order=order, vendor_order=vorder, key=coupon_key)
        OrderStatusHistory.objects.create(
            order=order, vendor_order=vorder, from_status="", to_status=OrderStatus.PENDING, note="Order placed"
        )
        vendor_orders.append(vorder)

    if coupon_application and coupon_application.coupon.vendor_id is None:
        from coupons.services import redeem_coupon

        redeem_coupon(application=coupon_application, order=order, vendor_order=None, key=coupon_key)

    OrderStatusHistory.objects.create(
        order=order, from_status="", to_status=OrderStatus.PENDING, note="Order placed (Cash on Delivery)"
    )

    # stock: verify the hold, deduct exactly once, commit reservations — or roll the whole order back
    consume_reservations_and_deduct_stock(
        session=session,
        order=order,
        lines=[_LineRef(l) for l in summary.lines],
        reason=f"order:{order.order_number}",
    )

    session.order = order
    session.idempotency_key = idempotency_key
    session.customer_profile = customer_profile
    session.status = CheckoutSessionStatus.COMPLETED
    session.save(update_fields=["order", "idempotency_key", "customer_profile", "status", "updated_at"])

    process_payment(order=order, gateway_key=gateway_key)

    CartItem.objects.filter(cart=cart).delete()
    if cart.coupon_code:
        Cart.objects.filter(pk=cart.pk).update(coupon_code="")

    audit.record(
        category="order",
        action="order.placed",
        obj=order,
        changes={
            "total": order.total_amount,
            "vat": order.vat_total,
            "discount": order.discount_total,
            "coupon": order.coupon_code,
            "vendors": [vo.vendor.store_name for vo in vendor_orders],
            "source": order.source,
            "gateway": gateway_key,
        },
    )

    order_pk = order.pk
    transaction.on_commit(lambda: _after_order_placed(order_pk))
    meta_pixel.dispatch_purchase_event(order)
    return order


def _after_order_placed(order_id: int) -> None:
    """Notifications are best-effort and happen only after the order transaction commits."""
    import logging

    try:
        from notifications.tasks import (
            dispatch_new_order_admin_notification,
            dispatch_order_confirmation_notification,
            dispatch_vendor_new_order_notification,
        )

        dispatch_order_confirmation_notification.delay(order_id=order_id)
        dispatch_new_order_admin_notification.delay(order_id=order_id)
        dispatch_vendor_new_order_notification.delay(order_id=order_id)
    except Exception:  # pragma: no cover
        logging.getLogger(__name__).exception("Order notifications failed for order %s", order_id)


@transaction.atomic
def abandon_checkout(*, session: CheckoutSession) -> None:
    """Release the stock hold (cart edited or checkout left)."""
    release_session_reservations(session=session)
    CheckoutSession.objects.filter(pk=session.pk).update(reservation_expires_at=None)
