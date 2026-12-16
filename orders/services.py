"""Write operations and business rules for the orders app.

A parent ``Order`` is split into per-vendor ``VendorOrder`` rows. Vendors (and staff)
move vendor orders through the lifecycle; the parent status is *derived* from them.
Every transition is written to ``OrderStatusHistory`` and to the audit log.
"""

from __future__ import annotations

import logging
import secrets
import string
from typing import Iterable, Optional

from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import IntegerField, Max
from django.db.models.functions import Cast, Substr
from django.utils import timezone

from core import audit
from core.models import DELIVERY_CONTACT_COLUMNS
from orders.exceptions import InvalidOrderStatusTransitionError, OrderNotEditableError
from orders.models import Order, OrderStatus, OrderStatusHistory, VendorOrder
from orders.signals import order_status_changed, vendor_order_status_changed

logger = logging.getLogger(__name__)

# ------------------------------------------------------------------ status rules

#Vendor-order lifecycle. Cancelling is allowed up to (not including) Dispatched.
ALLOWED_STATUS_TRANSITIONS: dict[str, set[str]] = {
    OrderStatus.PENDING: {OrderStatus.CONFIRMED, OrderStatus.CANCELLED},
    OrderStatus.CONFIRMED: {OrderStatus.PROCESSING, OrderStatus.CANCELLED},
    OrderStatus.PROCESSING: {OrderStatus.READY_FOR_DISPATCH, OrderStatus.CANCELLED},
    OrderStatus.READY_FOR_DISPATCH: {OrderStatus.DISPATCHED, OrderStatus.CANCELLED},
    OrderStatus.DISPATCHED: {OrderStatus.DELIVERED},
    OrderStatus.DELIVERED: set(),
    OrderStatus.CANCELLED: set(),
}

ORDER_STATUS_RANK: dict[str, int] = {
    OrderStatus.PENDING: 0,
    OrderStatus.CONFIRMED: 1,
    OrderStatus.PROCESSING: 2,
    OrderStatus.READY_FOR_DISPATCH: 3,
    OrderStatus.DISPATCHED: 4,
    OrderStatus.DELIVERED: 5,
}

#A cancelled vendor order can no longer change its address; neither can anything
#that has physically left the vendor.
ADDRESS_EDITABLE_STATUSES: frozenset[str] = frozenset(
    {OrderStatus.PENDING, OrderStatus.CONFIRMED, OrderStatus.PROCESSING, OrderStatus.READY_FOR_DISPATCH}
)

#Statuses that represent a real, uncancelled sale for revenue reporting (include-list on
#purpose, so a future status does not silently count as revenue). A COD order that is still
#Pending has not been accepted yet.
REVENUE_ORDER_STATUSES: frozenset[str] = frozenset(
    {
        OrderStatus.CONFIRMED,
        OrderStatus.PROCESSING,
        OrderStatus.READY_FOR_DISPATCH,
        OrderStatus.DISPATCHED,
        OrderStatus.DELIVERED,
        OrderStatus.PARTIALLY_DELIVERED,
        OrderStatus.PARTIALLY_CANCELLED,
    }
)


def next_statuses(status: str) -> list[str]:
    """Statuses a vendor order may move to from ``status`` (in lifecycle order)."""
    return [s for s in ORDER_STATUS_RANK if s in ALLOWED_STATUS_TRANSITIONS.get(status, set())] + (
        [OrderStatus.CANCELLED] if OrderStatus.CANCELLED in ALLOWED_STATUS_TRANSITIONS.get(status, set()) else []
    )


def derive_parent_status(statuses: Iterable[str]) -> str:
    """
    Customer-facing parent status from its vendor-order statuses.

    * all cancelled → Cancelled
    * everything still active is delivered → Delivered (or Partially Cancelled when some
      vendor orders were cancelled)
    * some delivered, some still open → Partially Delivered
    * otherwise the least-advanced active status (the order is only as far along as its
      slowest vendor)
    """
    statuses = list(statuses)
    if not statuses:
        return OrderStatus.PENDING
    cancelled = [s for s in statuses if s == OrderStatus.CANCELLED]
    active = [s for s in statuses if s != OrderStatus.CANCELLED]
    if not active:
        return OrderStatus.CANCELLED
    if all(s == OrderStatus.DELIVERED for s in active):
        return OrderStatus.PARTIALLY_CANCELLED if cancelled else OrderStatus.DELIVERED
    if any(s == OrderStatus.DELIVERED for s in active):
        return OrderStatus.PARTIALLY_DELIVERED
    return min(active, key=lambda s: ORDER_STATUS_RANK[s])


# --------------------------------------------------------------- reference numbers

_REF_ALPHABET = "".join(c for c in string.ascii_uppercase + string.digits if c not in "IO01")


def generate_order_number() -> str:
    """Return a unique sequential order number starting from #3000."""
    max_num = (
        Order.objects.filter(order_number__startswith="#")
        .annotate(num_val=Cast(Substr("order_number", 2), output_field=IntegerField()))
        .aggregate(Max("num_val"))["num_val__max"]
    )
    next_num = max_num + 1 if max_num and max_num >= 3000 else 3000
    while Order.objects.filter(order_number=f"#{next_num}").exists():
        next_num += 1
    return f"#{next_num}"


def generate_public_reference() -> str:
    """
    Unguessable tracking reference, e.g. ``YG-7K2M9QXD4T`` (10 chars from a 32-symbol
    alphabet ≈ 50 bits). Guests track by this alone, so it must not be enumerable.
    """
    while True:
        ref = "YG-" + "".join(secrets.choice(_REF_ALPHABET) for _ in range(10))
        if not Order.objects.filter(public_reference=ref).exists():
            return ref


def vendor_order_reference(order_number: str, index: int) -> str:
    """``#3001-A``, ``#3001-B`` ..."""
    return f"{order_number}-{string.ascii_uppercase[index % 26]}"


# ---------------------------------------------------------------- status changes


def _recompute_parent(order: Order, *, actor: Optional[User], note: str = "") -> str:
    """Re-derive and persist the parent order status; emit the signal when it changes."""
    statuses = list(order.vendor_orders.values_list("status", flat=True))
    new_status = derive_parent_status(statuses)
    old_status = order.order_status
    if new_status == old_status:
        return new_status
    order.order_status = new_status
    order.save(update_fields=["order_status", "updated_at"])
    OrderStatusHistory.objects.create(
        order=order, from_status=old_status, to_status=new_status, changed_by=actor, note=note
    )
    audit.record(
        category="order",
        action="order.status_changed",
        obj=order,
        actor=actor,
        changes={"from": old_status, "to": new_status, "derived": True},
    )
    order_status_changed.send(
        sender=Order, order=order, old_status=old_status, new_status=new_status, send_notifications=True
    )
    return new_status


def _digits_tail(phone: str) -> str:
    digits = "".join(ch for ch in (phone or "") if ch.isdigit())
    return digits[-9:] if len(digits) >= 7 else ""


def self_dealing_reasons(vendor_order: VendorOrder) -> list[str]:
    """
    Why this vendor order looks like the vendor buying from itself (empty list when it does not).

    Compared: the buyer's account, email (alias-normalised) and phone against the vendor's own account,
    contact emails and phone numbers. A flagged order cannot be marked DELIVERED by the vendor: staff must
    confirm it, because a delivery confirmation credits the vendor's ledger.
    """
    from coupons.services import normalize_email_identity

    vendor = vendor_order.vendor
    order = vendor_order.order
    profile = order.customer_profile
    reasons: list[str] = []

    if profile is not None and profile.user_id == vendor.user_id:
        reasons.append("The buyer account is the vendor's own account.")

    vendor_emails = {normalize_email_identity(e) for e in (vendor.user.email, vendor.store_email) if e}
    buyer_emails = {normalize_email_identity(e) for e in (order.contact_email, profile.user.email if profile else "") if e}
    if vendor_emails & buyer_emails:
        reasons.append("The buyer email matches the vendor's contact email.")

    vendor_phones = {t for t in (_digits_tail(p) for p in (vendor.phone, vendor.store_phone, vendor.whatsapp_number)) if t}
    buyer_phones = {t for t in (_digits_tail(p) for p in (order.contact_phone, profile.phone if profile else "")) if t}
    if vendor_phones & buyer_phones:
        reasons.append("The buyer phone number matches the vendor's phone number.")
    return reasons


@transaction.atomic
def transition_vendor_order(
    *,
    vendor_order: VendorOrder,
    new_status: str,
    actor: Optional[User] = None,
    note: str = "",
    tracking_reference: Optional[str] = None,
    courier_name: Optional[str] = None,
    force: bool = False,
) -> VendorOrder:
    """
    Move a vendor order to ``new_status``.

    ``force`` (Super Admin only, checked by the caller) allows any forward jump but never
    reopens a Delivered / Cancelled order. Side effects, all in one transaction:
      * Dispatched / Delivered / Cancelled timestamps
      * Cancelled → stock goes back, pending commission is voided and a card payment is refunded
      * Delivered → commission is earned and the vendor ledger is credited; when the whole
        parent order is delivered the COD cash is marked collected
    """
    from finance import services as finance_services

    vendor_order = VendorOrder.objects.select_for_update().select_related("order", "vendor").get(pk=vendor_order.pk)
    old_status = vendor_order.status
    if new_status == old_status:
        return vendor_order

    allowed = ALLOWED_STATUS_TRANSITIONS.get(old_status, set())
    if new_status not in allowed:
        forward = (
            force
            and old_status not in (OrderStatus.DELIVERED, OrderStatus.CANCELLED)
            and (
                new_status == OrderStatus.CANCELLED
                or ORDER_STATUS_RANK.get(new_status, -1) > ORDER_STATUS_RANK.get(old_status, 99)
            )
        )
        if not forward:
            raise InvalidOrderStatusTransitionError(
                f"Cannot move {vendor_order.reference} from {old_status} to {new_status}."
            )

    if (
        new_status == OrderStatus.DELIVERED
        and actor is not None
        and actor.pk == vendor_order.vendor.user_id
        and (reasons := self_dealing_reasons(vendor_order))
    ):
        audit.record(
            category="order", action="vendor_order.self_dealing_blocked", obj=vendor_order, actor=actor,
            changes={"reasons": reasons, "order": vendor_order.order.order_number},
        )
        raise InvalidOrderStatusTransitionError(
            f"{vendor_order.reference} is flagged for staff review ({' '.join(reasons)}) "
            "and can only be marked delivered by marketplace staff."
        )

    now = timezone.now()
    vendor_order.status = new_status
    fields = ["status", "updated_at"]
    if tracking_reference is not None:
        vendor_order.tracking_reference = tracking_reference[:120]
        fields.append("tracking_reference")
    if courier_name is not None:
        vendor_order.courier_name = courier_name[:80]
        fields.append("courier_name")
    if new_status == OrderStatus.DISPATCHED:
        vendor_order.dispatched_at = now
        fields.append("dispatched_at")
    elif new_status == OrderStatus.DELIVERED:
        vendor_order.delivered_at = now
        if vendor_order.dispatched_at is None:
            vendor_order.dispatched_at = now
            fields.append("dispatched_at")
        fields.append("delivered_at")
    elif new_status == OrderStatus.CANCELLED:
        vendor_order.cancelled_at = now
        vendor_order.cancel_reason = note[:255]
        fields += ["cancelled_at", "cancel_reason"]
    vendor_order.save(update_fields=fields)

    OrderStatusHistory.objects.create(
        order=vendor_order.order,
        vendor_order=vendor_order,
        from_status=old_status,
        to_status=new_status,
        changed_by=actor,
        note=note,
    )
    audit.record(
        category="order",
        action="vendor_order.status_changed",
        obj=vendor_order,
        actor=actor,
        changes={"from": old_status, "to": new_status, "order": vendor_order.order.order_number, "note": note},
    )

    if new_status == OrderStatus.CANCELLED:
        _restock_vendor_order(vendor_order, reason=f"vendor_order_cancelled:{vendor_order.reference}")
        finance_services.on_vendor_order_cancelled(vendor_order=vendor_order, actor=actor)
        from payments.stripe_services import schedule_vendor_order_refund

        schedule_vendor_order_refund(vendor_order=vendor_order)
    elif new_status == OrderStatus.DELIVERED:
        finance_services.on_vendor_order_delivered(vendor_order=vendor_order, actor=actor)

    order = vendor_order.order
    parent_status = _recompute_parent(order, actor=actor, note=note)

    if new_status == OrderStatus.CANCELLED and parent_status != OrderStatus.CANCELLED:
        from payments.services import sync_pending_payment_amount

        sync_pending_payment_amount(order=order)

    if parent_status == OrderStatus.CANCELLED:
        from payments.services import cancel_pending_payment

        cancel_pending_payment(order=order)
    elif parent_status in (OrderStatus.DELIVERED, OrderStatus.PARTIALLY_CANCELLED):
        from payments.services import mark_cod_collected

        mark_cod_collected(order=order, actor=actor)

    transaction.on_commit(
        lambda: vendor_order_status_changed.send(
            sender=VendorOrder, vendor_order=vendor_order, old_status=old_status, new_status=new_status
        )
    )
    return vendor_order


@transaction.atomic
def transition_order_status(
    *,
    order: Order,
    new_status: str,
    actor: Optional[User] = None,
    note: str = "",
    force: bool = False,
) -> Order:
    """
    Staff convenience: move every open vendor order of ``order`` to ``new_status``.

    Vendor orders for which the move is not valid are skipped, so "Confirm order" confirms
    whatever is still pending. Raises when nothing could be moved.
    """
    moved = 0
    for vendor_order in order.vendor_orders.all():
        if vendor_order.status == new_status:
            continue
        try:
            transition_vendor_order(vendor_order=vendor_order, new_status=new_status, actor=actor, note=note, force=force)
            moved += 1
        except InvalidOrderStatusTransitionError:
            continue
    if not moved:
        raise InvalidOrderStatusTransitionError(f"No vendor order of {order.order_number} can move to {new_status}.")
    order.refresh_from_db()
    return order


def _restock_vendor_order(vendor_order: VendorOrder, *, reason: str) -> None:
    """Give back the stock of every line of a cancelled vendor order (exactly once, status-guarded)."""
    from catalog.services import adjust_stock

    for item in vendor_order.items.select_related("product", "variant"):
        target = item.variant if item.variant_id else item.product
        adjust_stock(target=target, delta=item.quantity, reason=reason)


@transaction.atomic
def update_order_delivery_address(*, order: Order, data: dict[str, str], actor: Optional[User] = None) -> Order:
    """Update the frozen delivery address snapshot while the order has not been dispatched."""
    open_statuses = set(order.vendor_orders.values_list("status", flat=True))
    if not open_statuses or not open_statuses <= (ADDRESS_EDITABLE_STATUSES | {OrderStatus.CANCELLED}):
        raise OrderNotEditableError(
            f"Delivery address can no longer be edited — order is {order.get_order_status_display()}."
        )
    before = dict(order.delivery_address_snapshot)
    order.delivery_address_snapshot = data
    order.save(update_fields=[*DELIVERY_CONTACT_COLUMNS, "updated_at"])
    audit.record(
        category="order",
        action="order.address_updated",
        obj=order,
        actor=actor,
        changes={k: {"from": before.get(k), "to": v} for k, v in data.items() if before.get(k) != v},
    )
    return order
