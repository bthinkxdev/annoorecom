"""Write operations and business rules for the checkout app (multi-vendor).

Flow:
  1. ``create_checkout_session`` — one DRAFT session per cart.
  2. ``start_checkout_reservation`` — opening checkout holds stock for N minutes
     (site setting, default 15) and returns the expiry for the on-page countdown.
  3. ``place_order`` — one atomic transaction that creates the parent order, splits it into
     one vendor order per vendor (own delivery charge + VAT treatment) and creates the
     payment record. Idempotent: a double-submit returns the same order.

     * Cash on Delivery: the order is a sale at once (stock deducted, cart emptied,
       everyone notified).
     * Online payment: the order is created AWAITING_PAYMENT with its stock held. It ends in
       exactly one of ``finalize_paid_order`` (payment confirmed) or ``release_unpaid_order``.
"""

from __future__ import annotations

import secrets
from datetime import date, timedelta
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
from orders.models import UNPLACED_STATUSES, Order, OrderItem, OrderSource, OrderStatus, OrderStatusHistory, VendorOrder
from orders.services import (
    generate_order_number,
    generate_public_reference,
    vendor_order_reference,
)

#How long an online payment page stays open (Stripe's minimum is 30 minutes) and how long the stock stays held
#for it: longer than the page, so a payment made in its last second still finds its stock.
PAYMENT_PAGE_LIFETIME = timedelta(minutes=31)
PAYMENT_HOLD = PAYMENT_PAGE_LIFETIME + timedelta(minutes=15)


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
    from payments.registry import get_enabled_gateways, get_payment_adapter
    from payments.services import process_payment

    # select_for_update without joins on nullable FKs (PostgreSQL rejects FOR UPDATE on outer joins)
    session = CheckoutSession.objects.select_for_update().filter(pk=checkout_session_id).first()
    if session is None:
        raise CheckoutSessionError("Checkout session not found.")

    if session.order_id:
        if session.order.order_status in UNPLACED_STATUSES:
            raise CheckoutSessionError("A payment for this cart is still open. Please refresh the page and try again.")
        return session.order
    if session.status != CheckoutSessionStatus.DRAFT:
        raise CheckoutSessionError("Checkout session is not in draft status.")

    if gateway_key not in get_enabled_gateways():
        raise CheckoutSessionError("The selected payment method is not available.")
    if not terms_accepted:
        raise CheckoutSessionError("You must accept the terms and conditions to place an order.")
    pay_online = get_payment_adapter(gateway_key=gateway_key).is_async
    initial_status = OrderStatus.AWAITING_PAYMENT if pay_online else OrderStatus.PENDING

    cart = Cart.objects.select_related("currency").get(pk=session.cart_id)
    summary = get_cart_summary(cart=cart)
    if not summary.lines:
        raise CheckoutSessionError("Cart is empty.")
    quote = summary.quote
    if pay_online:
        from payments.stripe_services import MINIMUM_AMOUNT

        if quote.total < MINIMUM_AMOUNT:
            raise CheckoutSessionError(f"Card payments need a total of at least AED {MINIMUM_AMOUNT}. Please choose another payment method.")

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
                order_status=initial_status,
                success_at=None if pay_online else now,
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
            status=initial_status,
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
                product_name_ar=line.product.name_ar,
                variant_name=variant_name,
                variant_name_ar=line.variant.name_ar if line.variant else "",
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
        if not pay_online:
            create_commission_entries(vendor_order=vorder)
        if coupon_application and vq.coupon is not None:
            from coupons.services import redeem_coupon

            redeem_coupon(application=coupon_application, order=order, vendor_order=vorder, key=coupon_key)
        OrderStatusHistory.objects.create(
            order=order, vendor_order=vorder, from_status="", to_status=initial_status,
            note="Waiting for online payment" if pay_online else "Order placed",
        )
        vendor_orders.append(vorder)

    if coupon_application and coupon_application.coupon.vendor_id is None:
        from coupons.services import redeem_coupon

        redeem_coupon(application=coupon_application, order=order, vendor_order=None, key=coupon_key)

    OrderStatusHistory.objects.create(
        order=order, from_status="", to_status=initial_status,
        note="Waiting for online payment" if pay_online else "Order placed (Cash on Delivery)",
    )

    lines = [_LineRef(l) for l in summary.lines]
    if pay_online:
        hold = reserve_for_checkout(session=session, lines=lines, until=now + PAYMENT_HOLD)
        if not hold.ok:
            name, _wanted, available = hold.shortages[0]
            raise InsufficientStockError(f"'{name}' is no longer available in the requested quantity (available: {available}).")
    else:
        # stock: verify the hold, deduct exactly once, commit reservations — or roll the whole order back
        consume_reservations_and_deduct_stock(
            session=session, order=order, lines=lines, reason=f"order:{order.order_number}"
        )

    session.order = order
    session.idempotency_key = idempotency_key
    session.customer_profile = customer_profile
    if not pay_online:
        session.status = CheckoutSessionStatus.COMPLETED
    session.save(update_fields=["order", "idempotency_key", "customer_profile", "status", "updated_at"])

    process_payment(order=order, gateway_key=gateway_key)

    if not pay_online:
        CartItem.objects.filter(cart=cart).delete()
        if cart.coupon_code:
            Cart.objects.filter(pk=cart.pk).update(coupon_code="")

    audit.record(
        category="order",
        action="order.payment_started" if pay_online else "order.placed",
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

    if not pay_online:
        _announce_sale(order)
    return order


def _announce_sale(order: Order) -> None:
    order_pk = order.pk
    transaction.on_commit(lambda: _after_order_placed(order_pk))
    meta_pixel.dispatch_purchase_event(order)


@transaction.atomic
def finalize_paid_order(*, order_id: int) -> Order:
    """
    Turn an AWAITING_PAYMENT order into a real one, once its payment is confirmed: deduct the held
    stock, snapshot commission, hand it to the vendors and empty what was bought from the cart.

    The caller guarantees it runs once (it claims the payment record first).
    Raises InsufficientStockError when the hold was lost and the stock has since been sold.
    """
    from finance.services import create_commission_entries

    order = Order.objects.select_for_update().get(pk=order_id, order_status=OrderStatus.AWAITING_PAYMENT)
    session = CheckoutSession.objects.filter(order_id=order.pk).first()
    items = list(order.items.all())
    consume_reservations_and_deduct_stock(
        session=session, order=order, lines=items, reason=f"order:{order.order_number}"
    )

    order.order_status = OrderStatus.PENDING
    order.success_at = timezone.now()
    order.save(update_fields=["order_status", "success_at", "updated_at"])
    OrderStatusHistory.objects.create(
        order=order, from_status=OrderStatus.AWAITING_PAYMENT, to_status=OrderStatus.PENDING, note="Order placed (paid online)"
    )
    for vorder in order.vendor_orders.select_related("vendor"):
        vorder.status = OrderStatus.PENDING
        vorder.save(update_fields=["status", "updated_at"])
        OrderStatusHistory.objects.create(
            order=order, vendor_order=vorder, from_status=OrderStatus.AWAITING_PAYMENT,
            to_status=OrderStatus.PENDING, note="Order placed",
        )
        create_commission_entries(vendor_order=vorder)

    if session is not None:
        session.status = CheckoutSessionStatus.COMPLETED
        session.save(update_fields=["status", "updated_at"])

    # only what was paid for leaves the cart: the customer may have added more in another tab
    if order.cart_id:
        for item in items:
            line = CartItem.objects.filter(cart_id=order.cart_id, product_id=item.product_id, variant_id=item.variant_id).first()
            if line is None:
                continue
            if line.quantity > item.quantity:
                line.quantity -= item.quantity
                line.save(update_fields=["quantity", "updated_at"])
            else:
                line.delete()
        if order.coupon_code:
            Cart.objects.filter(pk=order.cart_id, coupon_code=order.coupon_code).update(coupon_code="")

    audit.record(category="order", action="order.placed", obj=order, changes={"total": order.total_amount, "paid_online": True})
    _announce_sale(order)
    return order


@transaction.atomic
def release_unpaid_order(*, order_id: int, note: str) -> bool:
    """
    Close an AWAITING_PAYMENT order that will not be paid: release its stock hold and coupon use and free
    the checkout session for another attempt. Returns False if the order was not waiting for payment.
    """
    from coupons.services import release_redemptions

    closed = Order.objects.filter(pk=order_id, order_status=OrderStatus.AWAITING_PAYMENT).update(
        order_status=OrderStatus.PAYMENT_FAILED, idempotency_key=None, updated_at=timezone.now()
    )
    if not closed:
        return False
    order = Order.objects.get(pk=order_id)
    order.vendor_orders.update(status=OrderStatus.PAYMENT_FAILED, updated_at=timezone.now())
    OrderStatusHistory.objects.create(
        order=order, from_status=OrderStatus.AWAITING_PAYMENT, to_status=OrderStatus.PAYMENT_FAILED, note=note[:255]
    )
    release_redemptions(order=order)
    for session in CheckoutSession.objects.filter(order_id=order_id):
        release_session_reservations(session=session)
        session.order = None
        session.reservation_expires_at = None
        session.save(update_fields=["order", "reservation_expires_at", "updated_at"])
    audit.record(category="order", action="order.payment_not_completed", obj=order, changes={"reason": note})
    return True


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
