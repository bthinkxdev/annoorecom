"""Storefront template helpers for currency display."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from django import template
from django.utils.translation import gettext
from django.utils.html import json_script

from core import i18n, meta_pixel

register = template.Library()


@register.filter
def loc(obj, field: str) -> str:
    """``{{ product|loc:"name" }}``: the Arabic text while browsing in Arabic (if entered), else English."""
    return i18n.localized(obj, field)


@register.filter
def loc_alt(image, product) -> str:
    """Alt text of a product photo in the active language, falling back to the product's name."""
    return i18n.localized(image, "alt_text") or i18n.localized(product, "name")


@register.filter
def currency_symbol(currency) -> str:
    """Symbol of a Currency (or a plain symbol string) in the active language: AED becomes د.إ in Arabic."""
    return i18n.currency_symbol(getattr(currency, "symbol", currency) or "")


@register.simple_tag
def aed() -> str:
    """The dirham sign in the active language, for amounts that are always in AED."""
    return i18n.currency_symbol("AED")


@register.filter
def clean_html(value) -> str:
    """Render staff-authored HTML safely: sanitised against an allow-list, then marked safe."""
    from django.utils.safestring import mark_safe

    from core.sanitize import clean_html as _clean

    return mark_safe(_clean(value))  # nosec B703 B308 - the value was just sanitised by nh3 against an allow-list


@register.filter
def reviewer_label(customer) -> str:
    """Public reviewer name: 'First L.' from the profile's real name, else 'Verified buyer'. Never an email or username."""
    user = getattr(customer, "user", None)
    first = (getattr(user, "first_name", "") or "").strip()
    last = (getattr(user, "last_name", "") or "").strip()
    if not first or "@" in first:
        return gettext("Verified buyer")
    return f"{first} {last[:1].upper()}." if last and "@" not in last else first


@register.simple_tag
def published_policies() -> list:
    """Live policy documents (title/slug) for the footer."""
    from cms.selectors import get_published_policies

    return get_published_policies()


@register.simple_tag
def policy_url(slug: str) -> str:
    """URL of a published policy, or '' when it is unpublished (so footers never link to a 404)."""
    from django.urls import reverse

    from cms.selectors import get_published_policies

    return reverse("core:policy", args=[slug]) if any(p.slug == slug for p in get_published_policies()) else ""


def _format_money_amount(value: Decimal) -> str:
    """Format money without trailing .00; keep decimals only when needed."""
    quantized = value.quantize(Decimal("0.01"), ROUND_HALF_UP)
    if quantized == quantized.to_integral_value():
        return f"{int(quantized)}"
    text = f"{quantized:.2f}".rstrip("0").rstrip(".")
    return text


@register.filter
def in_display_currency(amount, currency) -> str:
    """Convert a base-currency amount into the active display currency."""
    if amount is None or amount == "":
        return ""
    if currency is None:
        try:
            return _format_money_amount(Decimal(str(amount)))
        except Exception:
            return str(amount)
    base = Decimal(str(amount))
    rate = Decimal(str(currency.exchange_rate_to_base))
    if rate <= 0:
        return _format_money_amount(base)
    converted = (base / rate).quantize(Decimal("0.01"), ROUND_HALF_UP)
    return _format_money_amount(converted)


@register.simple_tag(takes_context=True)
def meta_pixel_events(context) -> str:
    """
    Render this page's Meta Pixel events as ``<script id="mpx-events">`` JSON.

    Events queued in the session by an earlier redirect come first, then the view's own
    ``mpx_events``. HTMX requests never drain the queue: their markup is often
    discarded by ``hx-select``, so the events would be lost without ever being sent.
    """
    request = context.get("request")
    events = []
    if request is not None and request.headers.get("HX-Request") != "true":
        events.extend(meta_pixel.pop_queued_events(request))
    events.extend(context.get("mpx_events") or [])
    if not events:
        return ""
    return json_script(events, "mpx-events")


@register.simple_tag
def money_label(amount, currency) -> str:
    """Format amount with currency symbol for templates."""
    symbol = i18n.currency_symbol(getattr(currency, "symbol", ""))
    value = in_display_currency(amount, currency)
    return f"{symbol} {value}".strip()
