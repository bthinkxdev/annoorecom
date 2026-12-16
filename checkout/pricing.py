"""Per-vendor pricing: VAT, delivery and totals for a cart (PRD §6 / clarifications 6–7).

One pure function, ``build_quote``, turns cart lines into a transparent breakdown:
each vendor gets its own delivery charge and its own VAT treatment (prices
VAT-inclusive or VAT-exclusive). The checkout page, cart summary and the order
creation service all use this same function, so what the customer sees is exactly
what is stored on the order.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Iterable

from core.money import ZERO, price_lines, quantize_aed, split_vat_inclusive


@dataclass
class QuoteLine:
    source: Any            # the cart item (or any object the caller wants echoed back)
    product: Any
    variant: Any
    quantity: int
    unit_price: Decimal
    net: Decimal
    vat: Decimal
    gross: Decimal
    vat_rate: Decimal
    prices_include_vat: bool
    discount: Decimal = ZERO   # this line's share of the vendor's coupon (VAT-inclusive AED); net/vat/gross are AFTER it


@dataclass
class VendorQuote:
    vendor: Any
    lines: list[QuoteLine] = field(default_factory=list)
    items_net: Decimal = ZERO
    items_vat: Decimal = ZERO
    delivery_net: Decimal = ZERO
    delivery_vat: Decimal = ZERO
    vat_rate: Decimal = ZERO
    discount: Decimal = ZERO   # vendor-funded coupon discount, VAT-inclusive; items_* are already net of it
    coupon: Any = None
    platform_discount: Decimal = ZERO   # this vendor's share of a marketplace coupon; NOT deducted from items_* or total

    @property
    def amount_due(self) -> Decimal:
        return self.total - self.platform_discount

    @property
    def delivery_gross(self) -> Decimal:
        return self.delivery_net + self.delivery_vat

    @property
    def vat_amount(self) -> Decimal:
        return self.items_vat + self.delivery_vat

    @property
    def items_gross(self) -> Decimal:
        return self.items_net + self.items_vat

    @property
    def total(self) -> Decimal:
        return self.items_net + self.items_vat + self.delivery_net + self.delivery_vat

    @property
    def unit_count(self) -> int:
        return sum(l.quantity for l in self.lines)


@dataclass
class CartQuote:
    vendors: list[VendorQuote] = field(default_factory=list)

    @property
    def platform_discount(self) -> Decimal:
        return sum((v.platform_discount for v in self.vendors), ZERO)

    @property
    def lines(self) -> list[QuoteLine]:
        return [l for vq in self.vendors for l in vq.lines]

    @property
    def items_net(self) -> Decimal:
        return sum((v.items_net for v in self.vendors), ZERO)

    @property
    def items_vat(self) -> Decimal:
        return sum((v.items_vat for v in self.vendors), ZERO)

    @property
    def discount_total(self) -> Decimal:
        return sum((v.discount for v in self.vendors), ZERO) + self.platform_discount

    @property
    def delivery_net(self) -> Decimal:
        return sum((v.delivery_net for v in self.vendors), ZERO)

    @property
    def delivery_vat(self) -> Decimal:
        return sum((v.delivery_vat for v in self.vendors), ZERO)

    @property
    def delivery_gross(self) -> Decimal:
        return self.delivery_net + self.delivery_vat

    @property
    def vat_total(self) -> Decimal:
        return self.items_vat + self.delivery_vat

    @property
    def total(self) -> Decimal:
        return sum((v.amount_due for v in self.vendors), ZERO)


def _apply_discount(vq: VendorQuote, discount: Decimal) -> None:
    """
    Spread a vendor-funded coupon (VAT-inclusive AED) over that vendor's lines in proportion to
    their value, then re-split each reduced line into net + VAT. Because the discount lands on
    the stored line amounts, every downstream total, VAT figure and commission is computed on
    the discounted price and ``net + vat == gross`` still holds exactly for every line.
    """
    gross_before = sum((l.gross for l in vq.lines), ZERO)
    discount = min(quantize_aed(discount), gross_before)
    if discount <= 0:
        return
    remaining = discount
    for index, line in enumerate(vq.lines):
        is_last = index == len(vq.lines) - 1
        share = remaining if is_last else quantize_aed(discount * line.gross / gross_before)
        share = min(share, remaining, line.gross)
        line.net, line.vat = split_vat_inclusive(line.gross - share, line.vat_rate)
        line.gross = line.gross - share
        line.discount = share
        remaining -= share
    vq.items_net = sum((l.net for l in vq.lines), ZERO)
    vq.items_vat = sum((l.vat for l in vq.lines), ZERO)
    vq.discount = discount - remaining


def _split_platform_discount(vendors: list[VendorQuote], discount: Decimal) -> None:
    """
    Split a marketplace coupon (VAT-inclusive AED) between the vendors in proportion to the value
    of their items. Rounding is cumulative, so the shares add up to the discount to the fils and
    no share exceeds that vendor's items.
    """
    items_total = sum((v.items_gross for v in vendors), ZERO)
    discount = min(quantize_aed(discount), items_total)
    if discount <= 0:
        return
    seen = allocated = ZERO
    for vq in vendors:
        seen += vq.items_gross
        upto = quantize_aed(discount * seen / items_total)
        vq.platform_discount = upto - allocated
        allocated = upto


def build_quote(
    *,
    entries: Iterable[tuple[Any, Any, Any, int, Decimal]],
    vat_rate_percent: Decimal,
    discounts: dict[int, tuple[Any, Decimal]] | None = None,
    platform_discount: Decimal = ZERO,
) -> CartQuote:
    """
    Build the quote.

    ``entries`` are ``(source, product, variant, quantity, unit_price)`` tuples, where
    ``product.vendor`` is loaded. Vendors appear in first-seen order. ``discounts`` maps a
    vendor id to ``(coupon, discount_amount)`` (already validated by ``coupons.services``).
    """
    groups: dict[int, VendorQuote] = {}
    for source, product, variant, quantity, unit_price in entries:
        vendor = product.vendor
        vq = groups.get(vendor.pk)
        if vq is None:
            rate = Decimal(vat_rate_percent) if vendor.charges_vat else ZERO
            vq = groups[vendor.pk] = VendorQuote(vendor=vendor, vat_rate=rate)
        net, vat, gross = price_lines(
            unit_price=unit_price,
            quantity=quantity,
            vat_rate_percent=vq.vat_rate,
            prices_include_vat=vendor.prices_include_vat,
        )
        vq.lines.append(
            QuoteLine(
                source=source,
                product=product,
                variant=variant,
                quantity=quantity,
                unit_price=quantize_aed(unit_price),
                net=net,
                vat=vat,
                gross=gross,
                vat_rate=vq.vat_rate,
                prices_include_vat=vendor.prices_include_vat,
            )
        )
        vq.items_net += net
        vq.items_vat += vat

    for vendor_id, (coupon, amount) in (discounts or {}).items():
        vq = groups.get(vendor_id)
        if vq is not None:
            _apply_discount(vq, amount)
            vq.coupon = coupon

    for vq in groups.values():
        d_net, d_vat, _ = price_lines(
            unit_price=vq.vendor.delivery_charge,
            quantity=1,
            vat_rate_percent=vq.vat_rate,
            prices_include_vat=vq.vendor.prices_include_vat,
        )
        vq.delivery_net, vq.delivery_vat = d_net, d_vat
    vendors = list(groups.values())
    _split_platform_discount(vendors, platform_discount)
    return CartQuote(vendors=vendors)
