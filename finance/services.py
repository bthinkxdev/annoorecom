"""Commission, vendor ledger and settlement business rules.

Recognition rules (approved, clarification 12):
  * Commission is created PENDING when the COD order is placed.
  * It becomes EARNED only when the vendor order is marked Delivered — at that
    moment the vendor's ledger is credited with the cash collected and debited with
    the earned commission.
  * Cancelled / undelivered vendor orders never earn commission (entries go VOID).
Every posting is audited and ledger rows are append-only.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Optional

from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone

from core import audit
from core.money import ZERO, percent_of, quantize_aed, to_decimal
from finance.models import (
    CommissionEntry,
    CommissionRule,
    CommissionScope,
    CommissionStatus,
    CommissionType,
    LedgerEntry,
    LedgerEntryType,
    Settlement,
)


class FinanceError(Exception):
    """A finance operation was rejected (invalid amount, nothing outstanding, ...)."""


# --------------------------------------------------------------------------- rules


def resolve_commission_rule(*, vendor, category) -> Optional[CommissionRule]:
    """Most specific active rule: vendor+category → vendor → category (walking up parents) → global."""
    rules = CommissionRule.objects.filter(is_active=True)

    if category is not None:
        hit = rules.filter(scope=CommissionScope.VENDOR_CATEGORY, vendor=vendor, category=category).first()
        if hit:
            return hit
    hit = rules.filter(scope=CommissionScope.VENDOR, vendor=vendor).first()
    if hit:
        return hit
    node, hops = category, 0
    while node is not None and hops < 6:
        hit = rules.filter(scope=CommissionScope.CATEGORY, category=node).first()
        if hit:
            return hit
        node, hops = getattr(node, "parent", None), hops + 1
    return rules.filter(scope=CommissionScope.GLOBAL).first()


def calculate_commission(*, rule: Optional[CommissionRule], net_amount: Decimal, quantity: int) -> Decimal:
    """Commission for one line. No rule → 0. Percent applies to net (VAT-exclusive) sales."""
    if rule is None:
        return ZERO
    if rule.commission_type == CommissionType.PERCENT:
        return percent_of(net_amount, rule.rate)
    return quantize_aed(to_decimal(rule.rate) * int(quantity))


# --------------------------------------------------------------------- order hooks


@transaction.atomic
def create_commission_entries(*, vendor_order) -> list[CommissionEntry]:
    """Snapshot commission on every item of a freshly placed vendor order (status PENDING)."""
    entries = []
    for item in vendor_order.items.select_related("product__category"):
        rule = resolve_commission_rule(vendor=vendor_order.vendor, category=item.product.category)
        amount = calculate_commission(rule=rule, net_amount=item.line_net, quantity=item.quantity)
        entry = CommissionEntry.objects.create(
            order_item=item,
            vendor_order=vendor_order,
            rule=rule,
            commission_type=rule.commission_type if rule else CommissionType.PERCENT,
            rate=rule.rate if rule else ZERO,
            amount=amount,
            status=CommissionStatus.PENDING,
        )
        entries.append(entry)
    total = sum((e.amount for e in entries), ZERO)
    audit.record(
        category="financial",
        action="commission.pending",
        obj=vendor_order,
        changes={"vendor": vendor_order.vendor.store_name, "commission": total, "items": len(entries)},
    )
    return entries


@transaction.atomic
def on_vendor_order_delivered(*, vendor_order, actor=None) -> None:
    """
    Earn the commission and post the vendor's ledger. Idempotent: a second call finds
    nothing pending and the unique ledger constraint blocks any duplicate posting.
    """
    pending = list(
        CommissionEntry.objects.select_for_update().filter(
            vendor_order=vendor_order, status=CommissionStatus.PENDING
        )
    )
    if not pending:
        return
    now = timezone.now()
    commission_total = ZERO
    for entry in pending:
        entry.status = CommissionStatus.EARNED
        entry.earned_at = now
        entry.save(update_fields=["status", "earned_at", "updated_at"])
        commission_total += entry.amount

    try:
        with transaction.atomic():
            LedgerEntry.objects.create(
                vendor=vendor_order.vendor,
                entry_type=LedgerEntryType.SALE,
                amount=vendor_order.total,
                vendor_order=vendor_order,
                note=f"Cash collected on delivery for {vendor_order.reference}",
                created_by=actor,
            )
            LedgerEntry.objects.create(
                vendor=vendor_order.vendor,
                entry_type=LedgerEntryType.COMMISSION,
                amount=-commission_total,
                vendor_order=vendor_order,
                note=f"Marketplace commission for {vendor_order.reference}",
                created_by=actor,
            )
    except IntegrityError:  # already posted
        return

    audit.record(
        category="financial",
        action="commission.earned",
        obj=vendor_order,
        actor=actor,
        changes={
            "vendor": vendor_order.vendor.store_name,
            "sale_credit": vendor_order.total,
            "commission_debit": commission_total,
        },
    )


@transaction.atomic
def on_vendor_order_cancelled(*, vendor_order, actor=None) -> None:
    """Void pending commission for a cancelled vendor order (nothing was earned or posted)."""
    now = timezone.now()
    voided = CommissionEntry.objects.filter(
        vendor_order=vendor_order, status=CommissionStatus.PENDING
    ).update(status=CommissionStatus.VOID, voided_at=now, updated_at=now)
    if voided:
        audit.record(
            category="financial",
            action="commission.voided",
            obj=vendor_order,
            actor=actor,
            changes={"entries": voided},
        )


# ------------------------------------------------------------------------ balances


def get_outstanding_balance(*, vendor) -> Decimal:
    return LedgerEntry.objects.filter(vendor=vendor).aggregate(t=Sum("amount"))["t"] or ZERO


def get_vendor_earnings(*, vendor) -> dict:
    """Numbers for the vendor earnings dashboard (PRD §11.1)."""
    from orders.models import OrderItem, OrderStatus, VendorOrder

    delivered_orders = VendorOrder.objects.filter(vendor=vendor, status=OrderStatus.DELIVERED)
    sales = delivered_orders.aggregate(t=Sum("total"))["t"] or ZERO
    units = (
        OrderItem.objects.filter(vendor_order__vendor=vendor, vendor_order__status=OrderStatus.DELIVERED)
        .aggregate(t=Sum("quantity"))["t"]
        or 0
    )
    earned = (
        CommissionEntry.objects.filter(vendor_order__vendor=vendor, status=CommissionStatus.EARNED).aggregate(t=Sum("amount"))["t"]
        or ZERO
    )
    pending_commission = (
        CommissionEntry.objects.filter(vendor_order__vendor=vendor, status=CommissionStatus.PENDING).aggregate(t=Sum("amount"))["t"]
        or ZERO
    )
    in_progress = (
        VendorOrder.objects.filter(vendor=vendor)
        .exclude(status__in=[OrderStatus.DELIVERED, OrderStatus.CANCELLED])
        .aggregate(t=Sum("total"))["t"]
        or ZERO
    )
    adjustments = (
        LedgerEntry.objects.filter(vendor=vendor, entry_type=LedgerEntryType.ADJUSTMENT).aggregate(t=Sum("amount"))["t"]
        or ZERO
    )
    settled = (
        Settlement.objects.filter(vendor=vendor).aggregate(t=Sum("amount"))["t"] or ZERO
    )
    outstanding = get_outstanding_balance(vendor=vendor)
    return {
        "total_sales": sales,
        "units_sold": units,
        "commission_earned": earned,
        "commission_pending": pending_commission,
        "adjustments": adjustments,
        "net_earnings": sales - earned + adjustments,
        "settled": settled,
        "outstanding": outstanding,
        "orders_in_progress_value": in_progress,
    }


# --------------------------------------------------------------------- settlements


@transaction.atomic
def record_settlement(
    *,
    vendor,
    amount,
    payment_method: str,
    payment_date,
    transaction_reference: str = "",
    notes: str = "",
    actor=None,
) -> Settlement:
    """Record a manual payment to a vendor and reduce its outstanding balance."""
    from vendors.models import Vendor

    amount = quantize_aed(amount)
    if amount <= 0:
        raise FinanceError("Settlement amount must be greater than zero.")
    Vendor.objects.select_for_update().get(pk=vendor.pk)  # serialise settlements per vendor
    outstanding = get_outstanding_balance(vendor=vendor)
    if amount > outstanding:
        raise FinanceError(
            f"Settlement of AED {amount} exceeds the outstanding balance of AED {outstanding}."
        )
    settlement = Settlement.objects.create(
        vendor=vendor,
        amount=amount,
        payment_method=payment_method,
        payment_date=payment_date,
        transaction_reference=transaction_reference,
        notes=notes,
        recorded_by=actor,
    )
    LedgerEntry.objects.create(
        vendor=vendor,
        entry_type=LedgerEntryType.SETTLEMENT,
        amount=-amount,
        settlement=settlement,
        note=f"Settlement {transaction_reference}".strip(),
        created_by=actor,
    )
    audit.record(
        category="financial",
        action="settlement.recorded",
        obj=settlement,
        actor=actor,
        changes={
            "vendor": vendor.store_name,
            "amount": amount,
            "method": payment_method,
            "reference": transaction_reference,
            "outstanding_after": outstanding - amount,
        },
    )
    transaction.on_commit(lambda: _notify_settlement(settlement.pk))
    return settlement


def _notify_settlement(settlement_id: int) -> None:
    from notifications.tasks import dispatch_vendor_settlement_notification

    dispatch_vendor_settlement_notification.delay(settlement_id=settlement_id)


@transaction.atomic
def post_adjustment(*, vendor, amount, note: str, actor=None) -> LedgerEntry:
    """Approved correction to a vendor balance (positive credits the vendor, negative debits)."""
    amount = quantize_aed(amount)
    if amount == 0:
        raise FinanceError("Adjustment amount cannot be zero.")
    if not note.strip():
        raise FinanceError("An adjustment needs a reason.")
    entry = LedgerEntry.objects.create(
        vendor=vendor,
        entry_type=LedgerEntryType.ADJUSTMENT,
        amount=amount,
        note=note.strip()[:255],
        created_by=actor,
    )
    audit.record(
        category="financial",
        action="ledger.adjustment",
        obj=entry,
        actor=actor,
        changes={"vendor": vendor.store_name, "amount": amount, "note": note},
    )
    return entry
