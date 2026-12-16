"""Stripe adapter — card payments through Stripe's hosted Checkout page.

This is the only module that talks to the Stripe SDK. Everything it returns is a plain dict and
everything it raises is a ``PaymentGatewayError``, so the rest of the app never sees SDK types.
The business flow around it (orders, stock, refunds) lives in ``payments.stripe_services``.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from functools import lru_cache
from typing import Any, Callable

import stripe
from django.conf import settings

from payments.adapters.base import (
    PaymentCaptureResult,
    PaymentGatewayAdapter,
    PaymentGatewayError,
    PaymentIntentResult,
)


def to_minor(amount: Decimal) -> int:
    """AED has two decimals: Stripe takes amounts in fils."""
    return int((amount * 100).to_integral_value())


def from_minor(amount: int) -> Decimal:
    return (Decimal(amount) / 100).quantize(Decimal("0.01"))


@lru_cache(maxsize=4)
def _client(api_key: str, api_version: str) -> stripe.StripeClient:
    return stripe.StripeClient(
        api_key,
        stripe_version=api_version,
        max_network_retries=2,
        # a customer is waiting on most of these calls; the SDK default of 80s would hold a worker far too long
        http_client=stripe.RequestsClient(timeout=20),
    )


class StripeAdapter(PaymentGatewayAdapter):
    key = "stripe"
    display_name = "Credit / Debit Card"
    is_async = True

    def is_configured(self) -> bool:
        return bool(settings.STRIPE_SECRET_KEY and settings.STRIPE_WEBHOOK_SECRET)

    @property
    def _api(self):
        if not settings.STRIPE_SECRET_KEY:
            raise PaymentGatewayError("Stripe is not configured.")
        return _client(settings.STRIPE_SECRET_KEY, settings.STRIPE_API_VERSION).v1

    def _call(self, request: Callable[[], Any]) -> dict[str, Any]:
        try:
            return request().to_dict()
        except (stripe.InvalidRequestError, stripe.CardError) as exc:
            raise PaymentGatewayError(str(exc), definitive=True) from exc
        except stripe.StripeError as exc:
            raise PaymentGatewayError(str(exc)) from exc

    def create_payment_intent(
        self,
        *,
        amount: Decimal,
        currency: str,
        metadata: dict[str, Any],
        line_items: list[tuple[str, Decimal]] = (),
        success_url: str = "",
        cancel_url: str = "",
        customer_email: str = "",
        expires_at: datetime | None = None,
        idempotency_key: str = "",
    ) -> PaymentIntentResult:
        """Create the hosted Checkout Session. ``line_items`` are ``(label, amount)`` and must add up to ``amount``."""
        if sum(to_minor(value) for _label, value in line_items) != to_minor(amount):
            raise PaymentGatewayError("Line items do not add up to the amount to charge.", definitive=True)
        params: dict[str, Any] = {
            "mode": "payment",
            # cards (incl. Apple Pay / Google Pay) confirm immediately; delayed methods would hold stock for days
            "allowed_payment_method_types": ["card"],
            # prices, VAT and refunds are in AED: without this Stripe offers to charge in the visitor's currency, plus a fee
            "adaptive_pricing": {"enabled": False},
            "line_items": [
                {
                    "quantity": 1,
                    "price_data": {
                        "currency": currency.lower(),
                        "unit_amount": to_minor(value),
                        "product_data": {"name": label[:250]},
                    },
                }
                for label, value in line_items
                if value > 0
            ],
            "success_url": success_url,
            "cancel_url": cancel_url,
            "client_reference_id": metadata["payment_id"],
            "metadata": metadata,
            "payment_intent_data": {
                "metadata": metadata,
                "description": f"Order {metadata['order_number']}",
            },
        }
        if customer_email:
            params["customer_email"] = customer_email
        if expires_at is not None:
            params["expires_at"] = int(expires_at.timestamp())
        session = self._call(
            lambda: self._api.checkout.sessions.create(params, {"idempotency_key": idempotency_key})
        )
        return PaymentIntentResult(
            intent_id=session["id"], metadata={"url": session["url"]}, requires_webhook=True
        )

    def retrieve_session(self, session_id: str) -> dict[str, Any]:
        return self._call(lambda: self._api.checkout.sessions.retrieve(session_id))

    def find_session(self, payment_intent_id: str) -> dict[str, Any] | None:
        sessions = self._call(lambda: self._api.checkout.sessions.list({"payment_intent": payment_intent_id, "limit": 1}))
        return sessions["data"][0] if sessions["data"] else None

    def expire_session(self, session_id: str) -> dict[str, Any]:
        return self._call(lambda: self._api.checkout.sessions.expire(session_id))

    def verify_webhook(self, *, payload: bytes, signature: str) -> dict[str, Any]:
        if not settings.STRIPE_WEBHOOK_SECRET:
            raise PaymentGatewayError("Stripe webhook secret is not configured.")
        try:
            event = stripe.Webhook.construct_event(payload, signature, settings.STRIPE_WEBHOOK_SECRET)
        except (ValueError, stripe.SignatureVerificationError) as exc:
            raise PaymentGatewayError("Invalid webhook signature or payload.", definitive=True) from exc
        return event.to_dict()

    def capture(self, *, intent_id: str) -> PaymentCaptureResult:
        raise NotImplementedError("Stripe Checkout captures automatically.")

    def refund(
        self,
        *,
        transaction_id: str,
        amount: Decimal,
        idempotency_key: str = "",
        metadata: dict[str, str] | None = None,
    ) -> PaymentCaptureResult:
        params = {
            "payment_intent": transaction_id,
            "amount": to_minor(amount),
            "reason": "requested_by_customer",
            "metadata": metadata or {},
        }
        data = self._call(lambda: self._api.refunds.create(params, {"idempotency_key": idempotency_key}))
        return PaymentCaptureResult(success=True, transaction_id=data["id"], metadata=data)

    def retrieve_refund(self, refund_id: str) -> dict[str, Any]:
        return self._call(lambda: self._api.refunds.retrieve(refund_id))

    def list_refunds(self, payment_intent_id: str) -> list[dict[str, Any]]:
        return self._call(lambda: self._api.refunds.list({"payment_intent": payment_intent_id, "limit": 100}))["data"]

    def retrieve_dispute(self, dispute_id: str) -> dict[str, Any]:
        return self._call(lambda: self._api.disputes.retrieve(dispute_id))
