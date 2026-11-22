"""Concrete payment adapters.

Only Cash on Delivery is enabled in this release. To add ACE Bank (or any other
gateway) later: implement ``PaymentGatewayAdapter`` in a new module, then register
it in ``payments.registry.PAYMENT_GATEWAYS``. Checkout, orders and finance code
select adapters by string key and need no changes.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from payments.adapters.base import (
    PaymentCaptureResult,
    PaymentGatewayAdapter,
    PaymentIntentResult,
)


class CashOnDeliveryAdapter(PaymentGatewayAdapter):
    """Cash on Delivery — no online session; cash is collected on delivery."""

    key = "cod"
    display_name = "Cash on Delivery"
    is_async = False

    def create_payment_intent(
        self,
        *,
        amount: Decimal,
        currency: str,
        metadata: dict[str, Any],
    ) -> PaymentIntentResult:
        return PaymentIntentResult(
            intent_id=f"cod_pi_{uuid.uuid4().hex[:16]}",
            metadata={"amount": str(amount), "currency": currency, **metadata},
        )

    def verify_webhook(self, *, payload: bytes, signature: str) -> dict[str, Any]:
        raise NotImplementedError("Cash on Delivery does not use webhooks.")

    def capture(self, *, intent_id: str) -> PaymentCaptureResult:
        return PaymentCaptureResult(
            success=True,
            transaction_id=f"cod_tx_{intent_id}",
            metadata={"gateway": self.key},
        )

    def refund(self, *, transaction_id: str, amount: Decimal) -> PaymentCaptureResult:
        return PaymentCaptureResult(success=True, transaction_id=f"cod_refund_{transaction_id}")
