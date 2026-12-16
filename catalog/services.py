"""Write operations and business rules for the catalog app."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Optional, Union

from django.conf import settings
from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from accounts.models import CustomerProfile
from catalog.exceptions import InsufficientStockError
from catalog.models import (
    ModerationStatus,
    Product,
    ProductVariant,
    ReservationStatus,
    Review,
    StockReservation,
)

if TYPE_CHECKING:
    from checkout.models import CheckoutSession
    from orders.models import Order


@transaction.atomic
def adjust_stock(
    *,
    target: Union[Product, ProductVariant],
    delta: int,
    reason: str,
) -> Union[Product, ProductVariant]:
    """
    Atomically adjust stock using select_for_update to prevent race conditions.

    Params:
        target: Product or ProductVariant instance to adjust.
        delta: Positive or negative integer change.
        reason: Audit reason string (logged in Phase 4 inventory module).
    Returns:
        Updated target instance.
    Raises:
        InsufficientStockError: When adjustment would make stock negative.
    """
    if isinstance(target, Product):
        locked = Product.objects.select_for_update().get(pk=target.pk)
        new_quantity = locked.stock_quantity + delta
        if new_quantity < 0:
            raise InsufficientStockError(f"Insufficient stock for product {locked.sku}: {reason}")
        locked.stock_quantity = new_quantity
        locked.save(update_fields=["stock_quantity", "updated_at"])
        return locked

    locked = ProductVariant.objects.select_for_update().get(pk=target.pk)
    new_quantity = locked.stock_quantity + delta
    if new_quantity < 0:
        raise InsufficientStockError(f"Insufficient stock for variant {locked}: {reason}")
    locked.stock_quantity = new_quantity
    locked.save(update_fields=["stock_quantity", "updated_at"])
    return locked


class ReviewNotAllowed(Exception):
    """The customer may not review this product; the message is safe to show to them."""


def has_delivered_purchase(*, product: Product, customer: CustomerProfile) -> bool:
    from orders.models import OrderItem, OrderStatus

    return OrderItem.objects.filter(
        product=product, order__customer_profile=customer, vendor_order__status=OrderStatus.DELIVERED
    ).exists()


@transaction.atomic
def submit_review(
    *,
    product: Product,
    customer: CustomerProfile,
    rating: int,
    title: str,
    body: str,
) -> Review:
    """
    Create a review in PENDING moderation state and notify admins via Celery.

    Server-side rules: the product must be publicly visible, the customer must have a DELIVERED order
    containing it (that is what makes the review a verified purchase), a vendor cannot review its own
    products, and a customer has at most one live review per product.
    """
    from catalog.tasks import notify_review_moderation

    if not Product.objects.publicly_visible().filter(pk=product.pk).exists():
        raise ReviewNotAllowed("This product cannot be reviewed.")
    if product.vendor.user_id == customer.user_id:
        raise ReviewNotAllowed("You cannot review your own products.")
    if not has_delivered_purchase(product=product, customer=customer):
        raise ReviewNotAllowed("You can review a product once your order containing it has been delivered.")
    if Review.objects.filter(product=product, customer=customer).exclude(moderation_status=ModerationStatus.REJECTED).exists():
        raise ReviewNotAllowed("You have already reviewed this product.")

    review = Review.objects.create(
        product=product,
        customer=customer,
        rating=rating,
        title=title,
        body=body,
        is_verified_purchase=True,
        moderation_status=ModerationStatus.PENDING,
    )
    notify_review_moderation.delay(review_id=review.pk)
    return review


@transaction.atomic
def moderate_review(
    *,
    review_id: int,
    decision: str,
    moderator: User,
) -> Review:
    """
    Transition a review's moderation_status to APPROVED or REJECTED.

    Params:
        review_id: Primary key of the review.
        decision: ModerationStatus value (approved or rejected).
        moderator: Admin user performing moderation.
    Returns:
        Updated Review instance.
    """
    if decision not in (ModerationStatus.APPROVED, ModerationStatus.REJECTED):
        raise ValueError(f"Invalid moderation decision: {decision}")

    review = Review.objects.select_for_update().get(pk=review_id)
    review.moderation_status = decision
    review.moderated_by = moderator
    review.save(update_fields=["moderation_status", "moderated_by", "updated_at"])
    
    #dismiss the notification for all admins
    from notifications.models import Notification
    body_text = f'Review "{review.title}" on {review.product.name} awaits approval.'
    Notification.objects.filter(
        title="Review pending moderation", 
        body=body_text,
        is_read=False
    ).update(is_read=True)

    return review


def _active_reservations(*, exclude_session=None):
    qs = StockReservation.objects.filter(
        status=ReservationStatus.RESERVED,
        expires_at__gt=timezone.now(),
    )
    if exclude_session is not None:
        qs = qs.exclude(checkout_session=exclude_session)
    return qs


def get_available_stock(*, target: Union[Product, ProductVariant], exclude_session=None) -> int:
    """
    Physical stock minus active (unexpired) reservations held by *other* sessions.

    Expired reservations are ignored immediately — correctness never depends on the
    periodic expiry task having run.
    """
    if isinstance(target, Product):
        reserved = _active_reservations(exclude_session=exclude_session).filter(
            product=target, variant__isnull=True
        )
    else:
        reserved = _active_reservations(exclude_session=exclude_session).filter(variant=target)
    held = reserved.aggregate(total=Sum("quantity"))["total"] or 0
    return max(0, target.stock_quantity - held)


@dataclass
class ReservationResult:
    ok: bool
    expires_at: Optional[object] = None
    shortages: list = field(default_factory=list)  # [(name, requested, available)]


def _line_key(line):
    return ("v", line.variant_id) if line.variant_id else ("p", line.product_id)


def _lock_targets(lines):
    """Lock the stock rows touched by ``lines`` in a deterministic order (deadlock-safe)."""
    keys = sorted({_line_key(l) for l in lines})
    locked = {}
    for kind, pk in keys:
        model = ProductVariant if kind == "v" else Product
        locked[(kind, pk)] = model.objects.select_for_update().get(pk=pk)
    return locked


def _cap_hold(wanted: dict) -> dict:
    """Limit a hold to ``RESERVATION_MAX_UNITS_PER_LINE`` per product and ``RESERVATION_MAX_UNITS_PER_SESSION`` overall."""
    per_line = int(getattr(settings, "RESERVATION_MAX_UNITS_PER_LINE", 10))
    budget = int(getattr(settings, "RESERVATION_MAX_UNITS_PER_SESSION", 30))
    capped: dict = {}
    for key, qty in wanted.items():
        take = max(0, min(qty, per_line, budget))
        if take:
            capped[key] = take
            budget -= take
    return capped


def _target_label(target) -> str:
    if hasattr(target, "product"):
        return f"{target.product.name} ({target.name})"
    return target.name


@transaction.atomic
def reserve_for_checkout(
    *, session: "CheckoutSession", lines, minutes: Optional[int] = None, until: Optional[datetime] = None
) -> ReservationResult:
    """
    Hold the stock of every cart line for ``minutes`` (site setting, default 15).

    ``until`` is for an online payment in progress: the full quantity is held (no cap)
    until that moment, replacing whatever the session held before.

    ``lines`` is any iterable of objects with ``product_id``, ``variant_id`` and ``quantity``.
    All-or-nothing: if any line cannot be fully reserved nothing is held and the
    shortages are returned. If the session already holds an unexpired reservation
    covering exactly these quantities it is kept — re-opening checkout does not
    extend the timer.
    """
    from core.services import get_site_settings

    lines = list(lines)
    if minutes is None:
        minutes = get_site_settings().reservation_minutes or 15
    now = timezone.now()

    wanted: dict = {}
    for line in lines:
        wanted[_line_key(line)] = wanted.get(_line_key(line), 0) + line.quantity
    #Holds are capped so an anonymous client cannot lock the whole stock: the rest is checked at placement.
    if until is None:
        wanted = _cap_hold(wanted)

    existing = list(
        StockReservation.objects.select_for_update().filter(
            checkout_session=session, status=ReservationStatus.RESERVED, expires_at__gt=now
        )
    )
    held: dict = {}
    for r in existing:
        key = ("v", r.variant_id) if r.variant_id else ("p", r.product_id)
        held[key] = held.get(key, 0) + r.quantity
    if existing and held == wanted and until is None:
        return ReservationResult(ok=True, expires_at=min(r.expires_at for r in existing))

    locked = _lock_targets(lines)
    shortages = []
    for key, qty in wanted.items():
        target = locked[key]
        available = get_available_stock(target=target, exclude_session=session)
        if available < qty:
            shortages.append((_target_label(target), qty, available))
    if shortages:
        return ReservationResult(ok=False, shortages=shortages)

    StockReservation.objects.filter(checkout_session=session, status=ReservationStatus.RESERVED).update(
        status=ReservationStatus.RELEASED, updated_at=now
    )
    expires_at = until or now + timedelta(minutes=minutes)
    seen = set()
    for line in lines:
        key = _line_key(line)
        if key in seen or key not in wanted:
            continue
        seen.add(key)
        StockReservation.objects.create(
            checkout_session=session,
            product_id=line.product_id,
            variant_id=line.variant_id,
            quantity=wanted[key],
            status=ReservationStatus.RESERVED,
            expires_at=expires_at,
        )
    type(session).objects.filter(pk=session.pk).update(reservation_expires_at=expires_at)
    session.reservation_expires_at = expires_at
    return ReservationResult(ok=True, expires_at=expires_at)


@transaction.atomic
def consume_reservations_and_deduct_stock(*, session: "CheckoutSession", order: "Order", lines, reason: str) -> None:
    """
    Final, atomic step of placing an order: verify the hold (or re-acquire it), deduct
    physical stock exactly once, and mark the reservations committed.

    Raises InsufficientStockError when stock cannot cover the order; the caller's
    atomic block then rolls everything back. Stock can never go negative:
    ``adjust_stock`` refuses a negative result under a row lock.
    """
    lines = list(lines)
    locked = _lock_targets(lines)
    now = timezone.now()

    wanted: dict = {}
    for line in lines:
        wanted[_line_key(line)] = wanted.get(_line_key(line), 0) + line.quantity

    for key, qty in wanted.items():
        target = locked[key]
        # other customers' active holds stay available to them; our own hold (if still
        # valid) or free stock must cover this order
        if get_available_stock(target=target, exclude_session=session) < qty:
            raise InsufficientStockError(
                f"'{_target_label(target)}' is no longer available in the requested quantity."
            )
        adjust_stock(target=target, delta=-qty, reason=reason)

    StockReservation.objects.filter(
        checkout_session=session, status=ReservationStatus.RESERVED
    ).update(status=ReservationStatus.COMMITTED, order=order, updated_at=now)


@transaction.atomic
def release_session_reservations(*, session: "CheckoutSession") -> int:
    """Release a session's holds immediately (cart changed, checkout abandoned)."""
    return StockReservation.objects.filter(
        checkout_session=session, status=ReservationStatus.RESERVED
    ).update(status=ReservationStatus.RELEASED, updated_at=timezone.now())


def expire_stock_reservations() -> int:
    """Mark overdue holds EXPIRED. Run every minute by Celery Beat."""
    now = timezone.now()
    return StockReservation.objects.filter(
        status=ReservationStatus.RESERVED, expires_at__lte=now
    ).update(status=ReservationStatus.EXPIRED, updated_at=now)
