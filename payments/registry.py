"""Payment gateway registry — checkout selects by string key only.

Future ACE Bank integration: add ``payments/adapters/ace_bank.py`` with an
``AceBankAdapter(PaymentGatewayAdapter)`` (``is_async = True`` for redirect + callback
flows), then add it to ``PAYMENT_GATEWAYS`` below. No checkout view edits are needed.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from payments.adapters.concrete import CashOnDeliveryAdapter

if TYPE_CHECKING:
    from payments.adapters.base import PaymentGatewayAdapter

PAYMENT_GATEWAYS: dict[str, PaymentGatewayAdapter] = {
    CashOnDeliveryAdapter.key: CashOnDeliveryAdapter(),
}


def get_payment_adapter(*, gateway_key: str) -> PaymentGatewayAdapter:
    """Look up a registered adapter by key."""
    adapter = PAYMENT_GATEWAYS.get(gateway_key)
    if adapter is None:
        raise KeyError(f"Unknown payment gateway: {gateway_key}")
    return adapter


def register_payment_adapter(*, adapter: PaymentGatewayAdapter) -> None:
    """Register an adapter at runtime (used by tests and future plugins)."""
    PAYMENT_GATEWAYS[adapter.key] = adapter


def get_enabled_gateways() -> dict[str, PaymentGatewayAdapter]:
    """Gateways currently offered at checkout (admin can switch COD off)."""
    from core.services import get_site_settings

    site = get_site_settings()
    return {
        key: adapter
        for key, adapter in PAYMENT_GATEWAYS.items()
        if key != "cod" or site.cod_enabled
    }
