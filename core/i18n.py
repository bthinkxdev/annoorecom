"""Arabic versions of shop content.

Shop text (product, category, store and CMS names and copy) is typed once in English and, optionally,
again in Arabic in a ``<field>_ar`` column next to it. ``localized`` picks the right one for the
language of the current request and falls back to English, so a customer never sees a blank.
"""

from __future__ import annotations

from collections.abc import Mapping

from django.utils.translation import get_language

ARABIC = "ar"
AED_SYMBOL_AR = "د.إ"


def is_arabic() -> bool:
    return (get_language() or "").split("-")[0] == ARABIC


def _read(obj, field: str):
    return obj.get(field, "") if isinstance(obj, Mapping) else getattr(obj, field, "")


def localized(obj, field: str) -> str:
    """``obj.<field>_ar`` while browsing in Arabic when it is filled in, else ``obj.<field>`` (objects or dicts)."""
    if obj is None:
        return ""
    if is_arabic():
        arabic = _read(obj, f"{field}_ar")
        if arabic and str(arabic).strip():
            return arabic
    return _read(obj, field) or ""


def currency_symbol(symbol: str) -> str:
    """The UAE dirham is written د.إ in Arabic; every other symbol is left alone."""
    if is_arabic() and (symbol or "").strip().upper() == "AED":
        return AED_SYMBOL_AR
    return symbol or ""
