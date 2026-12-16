"""Card payment flow on top of Stripe's hosted Checkout.

One order waiting for a card payment has one PENDING ``PaymentTransaction`` and ends one of three ways:

* paid      -> ``confirm_session`` claims the payment and finalises the order;
* not paid  -> ``settle`` / a webhook releases it, only after Stripe says the payment page is closed;
* paid, but the order cannot be honoured (stock gone, or already released) -> automatic full refund.

The webhook and the customer's return page race each other by design. Both go through
``confirm_session``, whose first write is a conditional UPDATE, so exactly one of them acts.
Stripe is always re-asked for the current state of an object; event payloads are only used
for their ids, which makes late and out-of-order deliveries harmless.
"""

from __future__ import annotations

import enum
import logging
from datetime import timedelta
from decimal import Decimal
from typing import Any, Optional

from django.conf import settings
from django.db import transaction
from django.db.models import F, Sum
from django.utils import timezone

from catalog.exceptions import InsufficientStockError
from checkout.services import PAYMENT_PAGE_LIFETIME, finalize_paid_order, release_unpaid_order
from core import audit
from orders.models import Order, OrderStatus, VendorOrder
from payments.adapters.base import PaymentGatewayError
from payments.adapters.stripe import from_minor, to_minor
from payments.models import PaymentRefund, PaymentStatus, PaymentTransaction, RefundStatus, WebhookEvent
from payments.registry import get_payment_adapter

logger = logging.getLogger(__name__)

GATEWAY_KEY = "stripe"
# Stripe's minimum charge in AED
MINIMUM_AMOUNT = Decimal("2.00")


class PaymentUnavailable(Exception):
    """The payment page could not be opened; the message is safe to show to the customer."""


class Outcome(enum.Enum):
    PAID = "paid"            # the order is placed
    REFUNDED = "refunded"    # money was taken but the order could not be placed; it is being returned
    RELEASED = "released"    # no money was taken and none can be taken on this attempt
    OPEN = "open"            # not decided yet


def _adapter():
    return get_payment_adapter(gateway_key=GATEWAY_KEY)


def _alert_staff(title: str, body: str) -> None:
    """Tell order staff about something that needs a human. Best effort: a mail or broker problem must not undo a payment."""

    def send() -> None:
        try:
            from notifications.tasks import dispatch_staff_alert

            dispatch_staff_alert.delay(permission="manage_orders", title=title, body=body)
        except Exception:
            logger.exception("Staff alert failed: %s", title)

    logger.warning("%s | %s", title, body)
    transaction.on_commit(send)


# ------------------------------------------------------------------ starting a payment


def start_payment(*, order: Order, success_url: str, cancel_url: str) -> str:
    """Open the Stripe payment page for an AWAITING_PAYMENT order and return its URL."""
    payment = order.payment_transactions.get(gateway_key=GATEWAY_KEY, status=PaymentStatus.PENDING)
    line_items = [
        (f"{vo.vendor.store_name} ({vo.reference})", vo.amount_due)
        for vo in order.vendor_orders.select_related("vendor").order_by("pk")
    ]
    metadata = {"payment_id": str(payment.pk), "order_id": str(order.pk), "order_number": order.order_number}
    adapter = _adapter()
    try:
        intent = adapter.create_payment_intent(
            amount=payment.amount,
            currency=order.currency.code,
            metadata=metadata,
            line_items=line_items,
            success_url=success_url,
            cancel_url=cancel_url,
            customer_email=order.contact_email,
            expires_at=timezone.now() + PAYMENT_PAGE_LIFETIME,
            # the reference is random, so a restored database can never replay another order's key
            idempotency_key=f"annoor-checkout-{payment.pk}-{order.public_reference}",
        )
    except PaymentGatewayError as exc:
        logger.error("Could not create a Stripe Checkout Session for %s: %s", order.order_number, exc)
        _release(payment.pk, note="The payment page could not be opened")
        raise PaymentUnavailable(
            "We could not connect to the payment service. You have not been charged. Please try again or choose another payment method."
        ) from exc

    attached = PaymentTransaction.objects.filter(
        pk=payment.pk, status=PaymentStatus.PENDING, external_intent_id=""
    ).update(external_intent_id=intent.intent_id, updated_at=timezone.now())
    if not attached:
        # a second submit closed this attempt while we were waiting for Stripe: its page must not stay payable
        try:
            adapter.expire_session(intent.intent_id)
        except PaymentGatewayError:
            logger.exception("Could not expire orphaned Checkout Session %s", intent.intent_id)
        raise PaymentUnavailable("This payment attempt was replaced by a newer one. Please try again.")
    return intent.metadata["url"]


# ------------------------------------------------------------- deciding how it ended


def _release(payment_id: int, *, note: str) -> bool:
    """Close a PENDING payment and its order. False when someone else already decided it."""
    with transaction.atomic():
        claimed = PaymentTransaction.objects.filter(pk=payment_id, status=PaymentStatus.PENDING).update(
            status=PaymentStatus.FAILED, updated_at=timezone.now()
        )
        if not claimed:
            return False
        payment = PaymentTransaction.objects.get(pk=payment_id)
        release_unpaid_order(order_id=payment.order_id, note=note)
        audit.record(category="financial", action="payment.failed", obj=payment, changes={"reason": note})
    return True


def _decided_outcome(payment: PaymentTransaction) -> Outcome:
    order_status = Order.objects.values_list("order_status", flat=True).get(pk=payment.order_id)
    if payment.status in (PaymentStatus.SUCCESS, PaymentStatus.REFUNDED):
        return Outcome.REFUNDED if order_status == OrderStatus.PAYMENT_FAILED else Outcome.PAID
    return Outcome.RELEASED


def _find_payment(session: dict[str, Any]) -> Optional[PaymentTransaction]:
    payments = PaymentTransaction.objects.filter(gateway_key=GATEWAY_KEY)
    payment = payments.filter(external_intent_id=session["id"]).first()
    reference = session.get("client_reference_id") or ""
    if payment is None and reference.isdigit():
        # paid before we managed to store the session id
        payment = payments.filter(pk=int(reference), external_intent_id="").first()
    return payment


def _payment_for_intent(intent_id: str) -> Optional[PaymentTransaction]:
    """
    The payment a refund or dispute belongs to, or None if it is not one of ours. Stripe can deliver those
    events before ``checkout.session.completed``, when we do not know the intent id yet, so an unknown
    intent is traced back to its Checkout Session and that payment is confirmed first.
    """
    if not intent_id:
        return None
    payment = PaymentTransaction.objects.filter(gateway_key=GATEWAY_KEY, external_transaction_id=intent_id).first()
    if payment is not None:
        return payment
    session = _adapter().find_session(intent_id)
    payment = _find_payment(session) if session else None
    if payment is None:
        return None
    confirm_session(session)
    payment.refresh_from_db()
    return payment


def _mismatches(payment: PaymentTransaction, session: dict[str, Any]) -> list[str]:
    problems = []
    if session.get("amount_total") != to_minor(payment.amount):
        problems.append(f"amount {session.get('amount_total')} != {to_minor(payment.amount)}")
    if (session.get("currency") or "").lower() != payment.currency.code.lower():
        problems.append(f"currency {session.get('currency')} != {payment.currency.code}")
    if (session.get("metadata") or {}).get("order_id") != str(payment.order_id):
        problems.append(f"order id {(session.get('metadata') or {}).get('order_id')} != {payment.order_id}")
    if bool(session.get("livemode")) != settings.STRIPE_SECRET_KEY.startswith(("sk_live_", "rk_live_")):
        problems.append(f"livemode {session.get('livemode')} does not match the configured key")
    return problems


def confirm_session(session: dict[str, Any]) -> Outcome:
    """Act on a Checkout Session freshly read from Stripe. Idempotent, safe to call from several places at once."""
    payment = _find_payment(session)
    if payment is None or session.get("payment_status") != "paid":
        return Outcome.OPEN

    problems = _mismatches(payment, session)
    if problems:
        _alert_staff(
            f"Card payment needs review: {payment.order.order_number}",
            f"Stripe reports {session['id']} as paid but it does not match the order, so the order was not placed: {'; '.join(problems)}",
        )
        return Outcome.OPEN

    with transaction.atomic():
        now = timezone.now()
        claimed = PaymentTransaction.objects.filter(
            pk=payment.pk, status__in=[PaymentStatus.PENDING, PaymentStatus.FAILED, PaymentStatus.CANCELLED]
        ).update(
            status=PaymentStatus.SUCCESS,
            external_intent_id=session["id"],
            external_transaction_id=session.get("payment_intent") or "",
            updated_at=now,
        )
        payment.refresh_from_db()
        if not claimed:
            return _decided_outcome(payment)

        audit.record(
            category="financial",
            action="payment.succeeded",
            obj=payment,
            changes={"order": payment.order.order_number, "amount": payment.amount},
        )
        order_status = Order.objects.values_list("order_status", flat=True).get(pk=payment.order_id)
        if order_status == OrderStatus.AWAITING_PAYMENT:
            try:
                with transaction.atomic():
                    finalize_paid_order(order_id=payment.order_id)
                return Outcome.PAID
            except InsufficientStockError:
                release_unpaid_order(order_id=payment.order_id, note="Paid, but the items had sold out. Refunded in full.")
                reason = "The items sold out before the payment completed"
        else:
            reason = "Payment arrived after the checkout had been closed"

        refund = PaymentRefund.objects.create(payment=payment, amount=payment.amount, reason=reason)
        transaction.on_commit(lambda: send_refund(refund.pk), robust=True)
        _alert_staff(
            f"Card payment refunded automatically: {payment.order.order_number}",
            f"AED {payment.amount} was paid but the order was not placed. {reason}. A full refund is being sent.",
        )
    return Outcome.REFUNDED


def settle(*, payment_id: int, cancel: bool = False) -> Outcome:
    """
    Find out how a payment attempt ended and apply it.

    With ``cancel`` (the customer came back without paying, or is starting over) a payment page
    that is still open is closed first, so it cannot be paid after we release the order.
    """
    payment = PaymentTransaction.objects.get(pk=payment_id, gateway_key=GATEWAY_KEY)
    if payment.status != PaymentStatus.PENDING:
        return _decided_outcome(payment)
    if not payment.external_intent_id:
        if not cancel:
            return Outcome.OPEN
        _release(payment.pk, note="Payment not started")
        payment.refresh_from_db()
        return _decided_outcome(payment)

    adapter = _adapter()
    try:
        session = adapter.retrieve_session(payment.external_intent_id)
        if session["status"] == "open" and cancel:
            try:
                session = adapter.expire_session(payment.external_intent_id)
            except PaymentGatewayError:
                # it may have been paid or expired between the two calls
                session = adapter.retrieve_session(payment.external_intent_id)
    except PaymentGatewayError as exc:
        logger.warning("Could not settle Stripe payment %s: %s", payment.pk, exc)
        return Outcome.OPEN

    if session.get("payment_status") == "paid":
        return confirm_session(session)
    if session["status"] == "expired":
        _release(payment.pk, note="Payment was not completed")
        payment.refresh_from_db()
        return _decided_outcome(payment)
    return Outcome.OPEN


# ------------------------------------------------------------------------- refunds


def _committed_refunds(payment: PaymentTransaction) -> Decimal:
    total = payment.refunds.exclude(status=RefundStatus.FAILED).aggregate(t=Sum("amount"))["t"]
    return total or Decimal("0.00")


def schedule_vendor_order_refund(*, vendor_order: VendorOrder) -> Optional[PaymentRefund]:
    """
    Record the refund owed for a cancelled vendor order of a card-paid order, and send it once the
    cancellation has committed. Does nothing for COD. Call inside the cancellation transaction.
    """
    payment = PaymentTransaction.objects.filter(
        order_id=vendor_order.order_id, gateway_key=GATEWAY_KEY, status__in=[PaymentStatus.SUCCESS, PaymentStatus.REFUNDED]
    ).first()
    if payment is None:
        return None
    amount = min(vendor_order.amount_due, payment.amount - _committed_refunds(payment))
    if amount <= 0:
        return None
    refund, created = PaymentRefund.objects.get_or_create(
        vendor_order=vendor_order,
        defaults={"payment": payment, "amount": amount, "reason": f"{vendor_order.reference} was cancelled"},
    )
    if created:
        audit.record(category="financial", action="refund.scheduled", obj=refund, changes={"amount": amount, "vendor_order": vendor_order.reference})
        transaction.on_commit(lambda: send_refund(refund.pk), robust=True)
    return refund


def send_refund(refund_id: int) -> None:
    """Ask Stripe to make a recorded refund. Safe to repeat: it first looks for the refund it may already have made."""
    refund = PaymentRefund.objects.select_related("payment__order").get(pk=refund_id)
    if refund.status != RefundStatus.PENDING or refund.external_id:
        return
    adapter = _adapter()
    intent_id = refund.payment.external_transaction_id
    try:
        data = None
        if refund.failure_message:
            # a previous try ended without a clear answer, and idempotency keys only last 24 hours
            data = next(
                (r for r in adapter.list_refunds(intent_id)
                 if (r.get("metadata") or {}).get("refund_id") == str(refund.pk) and r["status"] not in ("failed", "canceled")),
                None,
            )
        if data is None:
            data = adapter.refund(
                transaction_id=intent_id,
                amount=refund.amount,
                idempotency_key=f"annoor-refund-{refund.pk}-{intent_id}-{refund.attempt}",
                metadata={"refund_id": str(refund.pk), "order_number": refund.payment.order.order_number},
            ).metadata
    except PaymentGatewayError as exc:
        refund.failure_message = str(exc)[:255]
        if exc.definitive:
            refund.status = RefundStatus.FAILED
        refund.save(update_fields=["status", "failure_message", "updated_at"])
        _alert_staff(
            f"Refund not sent: {refund.payment.order.order_number}",
            f"AED {refund.amount} could not be refunded to the customer's card: {exc}. Open the order in the dashboard to retry.",
        )
        return

    PaymentRefund.objects.filter(pk=refund.pk, external_id="").update(external_id=data["id"], failure_message="")
    _apply_refund_state(refund.pk, data)


def retry_refund(refund_id: int) -> PaymentRefund:
    """Staff action: try again to send a refund that failed or got no answer."""
    PaymentRefund.objects.filter(pk=refund_id, status=RefundStatus.FAILED).update(
        status=RefundStatus.PENDING, external_id="", failure_message="", attempt=F("attempt") + 1, updated_at=timezone.now()
    )
    send_refund(refund_id)
    return PaymentRefund.objects.get(pk=refund_id)


def _apply_refund_state(refund_id: int, data: dict[str, Any]) -> None:
    status = {"succeeded": RefundStatus.SUCCEEDED, "failed": RefundStatus.FAILED, "canceled": RefundStatus.FAILED}.get(
        data["status"], RefundStatus.PENDING
    )
    with transaction.atomic():
        changed = PaymentRefund.objects.filter(pk=refund_id).exclude(status=status).update(
            status=status, failure_message=(data.get("failure_reason") or "")[:255], updated_at=timezone.now()
        )
        refund = PaymentRefund.objects.select_related("payment__order").get(pk=refund_id)
        payment = refund.payment
        returned = payment.refunds.filter(status=RefundStatus.SUCCEEDED).aggregate(t=Sum("amount"))["t"] or Decimal("0.00")
        fully = returned >= payment.amount
        PaymentTransaction.objects.filter(
            pk=payment.pk, status=PaymentStatus.SUCCESS if fully else PaymentStatus.REFUNDED
        ).update(status=PaymentStatus.REFUNDED if fully else PaymentStatus.SUCCESS, updated_at=timezone.now())
        if changed:
            audit.record(category="financial", action=f"refund.{status}", obj=refund, changes={"amount": refund.amount})
            if status == RefundStatus.FAILED:
                _alert_staff(
                    f"Refund failed: {payment.order.order_number}",
                    f"Stripe could not return AED {refund.amount} to the customer's card ({data.get('failure_reason') or 'no reason given'}).",
                )


def sync_refund(data: dict[str, Any]) -> None:
    """Mirror a refund read from Stripe, including ones staff made in the Stripe Dashboard."""
    payment = _payment_for_intent(data.get("payment_intent") or "")
    if payment is None:
        return
    refund = payment.refunds.filter(external_id=data["id"]).first()
    if refund is None:
        ours = (data.get("metadata") or {}).get("refund_id") or ""
        if ours.isdigit():
            refund = payment.refunds.filter(pk=int(ours)).first()
            if refund is not None and refund.external_id:
                return  # an earlier attempt of a refund we have since retried
            if refund is not None:
                PaymentRefund.objects.filter(pk=refund.pk, external_id="").update(external_id=data["id"])
    if refund is None:
        refund, _created = PaymentRefund.objects.get_or_create(
            external_id=data["id"],
            defaults={"payment": payment, "amount": from_minor(data["amount"]), "reason": "Refunded in the Stripe Dashboard"},
        )
    _apply_refund_state(refund.pk, data)


# ------------------------------------------------------------------------ disputes


def record_dispute(data: dict[str, Any]) -> None:
    payment = _payment_for_intent(data.get("payment_intent") or "")
    if payment is None:
        return
    previous = payment.metadata.get("dispute") or {}
    dispute = {"id": data["id"], "status": data["status"], "reason": data.get("reason") or ""}
    if previous == dispute:
        return
    with transaction.atomic():
        payment.metadata = {**payment.metadata, "dispute": dispute}
        payment.save(update_fields=["metadata", "updated_at"])
        audit.record(category="financial", action="payment.dispute", obj=payment, changes=dispute)
        if previous.get("id") != dispute["id"]:
            _alert_staff(
                f"Chargeback on {payment.order.order_number}",
                f"The customer's bank opened a dispute for AED {from_minor(data['amount'])} ({dispute['reason']}). "
                "Respond in the Stripe Dashboard before its deadline, and hold the vendor settlement until it is resolved.",
            )


# ------------------------------------------------------------------------ webhooks


def handle_event(event: dict[str, Any]) -> None:
    """
    Process one verified webhook event. Raises on a temporary problem, so the view answers 5xx and Stripe
    redelivers; the event is remembered only after it was fully handled.
    """
    if WebhookEvent.objects.filter(event_id=event["id"]).exists():
        return
    event_type = event["type"]
    object_id = event["data"]["object"].get("id", "")      # some event types we do not handle have no object id
    adapter = _adapter()

    if event_type in ("checkout.session.completed", "checkout.session.async_payment_succeeded",
                      "checkout.session.expired", "checkout.session.async_payment_failed"):
        session = adapter.retrieve_session(object_id)
        if session.get("payment_status") == "paid":
            confirm_session(session)
        elif session["status"] == "expired" or event_type == "checkout.session.async_payment_failed":
            payment = _find_payment(session)
            if payment is not None:
                _release(payment.pk, note="Payment was not completed")
    elif event_type in ("refund.created", "refund.updated", "refund.failed"):
        sync_refund(adapter.retrieve_refund(object_id))
    elif event_type.startswith("charge.dispute."):
        record_dispute(adapter.retrieve_dispute(object_id))

    WebhookEvent.objects.get_or_create(event_id=event["id"], defaults={"gateway_key": GATEWAY_KEY, "event_type": event_type})


# ------------------------------------------------------------------- reconciliation


def reconcile() -> dict[str, int]:
    """Catch up with Stripe on anything a missed webhook or an abandoned browser left undecided."""
    now = timezone.now()
    counts = {outcome.value: 0 for outcome in Outcome}
    counts["refunds_checked"] = 0

    open_payments = PaymentTransaction.objects.filter(
        gateway_key=GATEWAY_KEY, status=PaymentStatus.PENDING, order__order_status=OrderStatus.AWAITING_PAYMENT,
        created_at__lt=now - timedelta(minutes=2),
    ).values_list("pk", "created_at")
    for payment_id, created_at in list(open_payments):
        outcome = settle(payment_id=payment_id, cancel=created_at < now - PAYMENT_PAGE_LIFETIME)
        counts[outcome.value] += 1

    pending = PaymentRefund.objects.filter(
        status=RefundStatus.PENDING, payment__gateway_key=GATEWAY_KEY, created_at__lt=now - timedelta(minutes=2)
    ).values_list("pk", "external_id")
    for refund_id, external_id in list(pending):
        counts["refunds_checked"] += 1
        if not external_id:
            send_refund(refund_id)
            continue
        try:
            sync_refund(_adapter().retrieve_refund(external_id))
        except PaymentGatewayError as exc:
            logger.warning("Could not check refund %s: %s", refund_id, exc)
    return counts
