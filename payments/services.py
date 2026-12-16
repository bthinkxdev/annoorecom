"""Write operations and business rules for the payments app.

COD is the only enabled method today. The functions here are gateway-agnostic so
that an online gateway (ACE Bank, cards, wallets) can plug in through the adapter
registry: its webhook / callback converges on ``confirm_payment_success``.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Optional

from django.db import transaction

from core import audit
from payments.models import PaymentStatus, PaymentTransaction
from payments.registry import get_payment_adapter

if TYPE_CHECKING:
    from orders.models import Order

logger = logging.getLogger(__name__)


@transaction.atomic
def process_payment(
    *,
    order: Order,
    gateway_key: str,
    payment_data: Optional[dict[str, Any]] = None,
) -> PaymentTransaction:
    """
    Create the payment record for an order through the registry-selected adapter.

    COD stays PENDING until the cash is collected on delivery. An async (online)
    gateway gets only the PENDING record here: its payment page is created after this
    transaction commits, so no network call is made while the order rows are locked.
    """
    adapter = get_payment_adapter(gateway_key=gateway_key)
    metadata = {"order_id": order.pk, "order_number": order.order_number, **(payment_data or {})}

    PaymentTransaction.objects.filter(order=order, status=PaymentStatus.PENDING).update(
        status=PaymentStatus.FAILED
    )

    payment_tx = PaymentTransaction.objects.create(
        order=order,
        gateway_key=gateway_key,
        amount=order.total_amount,
        currency=order.currency,
        status=PaymentStatus.PENDING,
        metadata=metadata,
    )
    if not adapter.is_async:
        intent = adapter.create_payment_intent(
            amount=order.total_amount,
            currency=order.currency.code,
            metadata=metadata,
        )
        payment_tx.external_intent_id = intent.intent_id
        payment_tx.save(update_fields=["external_intent_id", "updated_at"])

    audit.record(
        category="financial",
        action="payment.created",
        obj=payment_tx,
        changes={"order": order.order_number, "gateway": gateway_key, "amount": order.total_amount},
    )
    return payment_tx


@transaction.atomic
def confirm_payment_success(
    *,
    payment_transaction: PaymentTransaction,
    external_transaction_id: str = "",
    actor=None,
) -> PaymentTransaction:
    """
    Single convergence point for a successful payment (COD collection, or a future
    online gateway callback). Idempotent: concurrent callers serialize on the row
    lock and only the first one changes anything.
    """
    payment_transaction = PaymentTransaction.objects.select_for_update().get(pk=payment_transaction.pk)
    if payment_transaction.status == PaymentStatus.SUCCESS:
        return payment_transaction

    payment_transaction.status = PaymentStatus.SUCCESS
    fields = ["status", "updated_at"]
    if external_transaction_id:
        payment_transaction.external_transaction_id = external_transaction_id
        fields.append("external_transaction_id")
    payment_transaction.save(update_fields=fields)

    audit.record(
        category="financial",
        action="payment.succeeded",
        obj=payment_transaction,
        actor=actor,
        changes={"order": payment_transaction.order.order_number, "amount": payment_transaction.amount},
    )
    return payment_transaction


@transaction.atomic
def confirm_payment_failed(*, payment_transaction: PaymentTransaction) -> PaymentTransaction:
    """Mark a payment failed. Never downgrades an already successful payment."""
    payment_transaction = PaymentTransaction.objects.select_for_update().get(pk=payment_transaction.pk)
    if payment_transaction.status in (PaymentStatus.SUCCESS, PaymentStatus.FAILED):
        return payment_transaction
    payment_transaction.status = PaymentStatus.FAILED
    payment_transaction.save(update_fields=["status", "updated_at"])
    audit.record(category="financial", action="payment.failed", obj=payment_transaction)
    return payment_transaction


def mark_cod_collected(*, order: Order, actor=None) -> Optional[PaymentTransaction]:
    """Record that the cash for a COD order has been collected and handed to the marketplace."""
    tx = order.payment_transactions.filter(gateway_key="cod").order_by("-pk").first()
    if tx is None:
        return None
    return confirm_payment_success(payment_transaction=tx, actor=actor)


@transaction.atomic
def sync_pending_payment_amount(*, order: Order) -> None:
    """After a vendor order is cancelled, the cash still due is only the non-cancelled vendor orders' total."""
    from decimal import Decimal

    from orders.models import OrderStatus

    due = sum(
        (vo.amount_due for vo in order.vendor_orders.exclude(status=OrderStatus.CANCELLED)),
        Decimal("0.00"),
    )
    for tx in order.payment_transactions.select_for_update().filter(status=PaymentStatus.PENDING):
        if tx.amount != due:
            old = tx.amount
            tx.amount = due
            tx.save(update_fields=["amount", "updated_at"])
            audit.record(category="financial", action="payment.amount_adjusted", obj=tx, changes={"from": old, "to": due})


@transaction.atomic
def cancel_pending_payment(*, order: Order) -> None:
    """Cancel the open payment of a cancelled order."""
    for tx in order.payment_transactions.select_for_update().filter(status=PaymentStatus.PENDING):
        tx.status = PaymentStatus.CANCELLED
        tx.save(update_fields=["status", "updated_at"])
        audit.record(category="financial", action="payment.cancelled", obj=tx)


@transaction.atomic
def handle_payment_webhook(
    *,
    gateway_key: str,
    payload: bytes,
    signature: str,
) -> PaymentTransaction | None:
    """Verify a webhook via the adapter and converge on confirm_payment_success / failed."""
    adapter = get_payment_adapter(gateway_key=gateway_key)
    event = adapter.verify_webhook(payload=payload, signature=signature)

    payment_tx = PaymentTransaction.objects.filter(
        external_intent_id=event.get("intent_id", ""),
        gateway_key=gateway_key,
    ).first()
    if payment_tx is None:
        return None
    if event.get("status") == "success":
        return confirm_payment_success(
            payment_transaction=payment_tx,
            external_transaction_id=event.get("transaction_id", ""),
        )
    return confirm_payment_failed(payment_transaction=payment_tx)
