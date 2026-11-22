"""Decimal money helpers — every financial calculation goes through here.

Rules:
  * Money is always ``Decimal``; floats are never used.
  * AED has 2 decimal places (fils). Amounts are rounded ROUND_HALF_UP.
  * Rounding happens once per line, then lines are summed, so a stored total is
    always exactly the sum of its stored parts.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Union

Number = Union[int, str, Decimal]

AED_QUANT = Decimal("0.01")
RATE_QUANT = Decimal("0.0001")
ZERO = Decimal("0.00")
HUNDRED = Decimal("100")


def to_decimal(value: Number | None) -> Decimal:
    """Convert to Decimal via ``str`` (never via float); None / junk → 0."""
    if value is None or value == "":
        return Decimal("0")
    if isinstance(value, Decimal):
        return value
    if isinstance(value, float):
        value = repr(value)
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return Decimal("0")


def quantize_aed(value: Number | None) -> Decimal:
    """Round to 2 decimal places (fils), half-up."""
    return to_decimal(value).quantize(AED_QUANT, rounding=ROUND_HALF_UP)


def percent_of(amount: Number, rate_percent: Number) -> Decimal:
    """``amount × rate%`` rounded to AED precision."""
    return quantize_aed(to_decimal(amount) * to_decimal(rate_percent) / HUNDRED)


def vat_on_net(net: Number, rate_percent: Number) -> Decimal:
    """VAT to add on top of a VAT-exclusive amount."""
    return percent_of(net, rate_percent)


def split_vat_inclusive(gross: Number, rate_percent: Number) -> tuple[Decimal, Decimal]:
    """
    Split a VAT-inclusive amount into ``(net, vat)``.

    ``vat`` is derived as ``gross − net`` so that ``net + vat == gross`` exactly.
    """
    gross_q = quantize_aed(gross)
    rate = to_decimal(rate_percent)
    if rate <= 0:
        return gross_q, ZERO
    net = quantize_aed(gross_q / (Decimal("1") + rate / HUNDRED))
    return net, gross_q - net


def price_lines(
    *,
    unit_price: Number,
    quantity: int,
    vat_rate_percent: Number,
    prices_include_vat: bool,
) -> tuple[Decimal, Decimal, Decimal]:
    """
    Price one order line.

    Returns ``(net, vat, gross)`` where ``net + vat == gross`` exactly.
    ``unit_price`` is interpreted as VAT-inclusive when ``prices_include_vat``.
    """
    line_amount = quantize_aed(to_decimal(unit_price) * int(quantity))
    if prices_include_vat:
        net, vat = split_vat_inclusive(line_amount, vat_rate_percent)
        return net, vat, line_amount
    vat = vat_on_net(line_amount, vat_rate_percent)
    return line_amount, vat, line_amount + vat


def format_aed(value: Number | None) -> str:
    """``1,234.50`` style string for emails and invoices."""
    return f"{quantize_aed(value):,.2f}"
