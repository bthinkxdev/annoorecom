"""Arabic versions of shop content.

Shop text (product, category, store and CMS names and copy) is typed once in English and, optionally,
again in Arabic in a ``<field>_ar`` column next to it. ``localized`` picks the right one for the
language of the current request and falls back to English, so a customer never sees a blank.
"""

from __future__ import annotations

from collections.abc import Mapping

from django.utils import translation
from django.utils.translation import get_language

ARABIC = "ar"
AED_SYMBOL_AR = "د.إ"

# Staff screens are English-only. Without this an Arabic storefront choice leaks into them
# (Arabic month names in dates, translated status labels, ...).
STAFF_PATH_PREFIXES = ("/vendor/", "/dashboard/", "/admin/", "/reports/")


class StaffEnglishMiddleware:
    """Keep the vendor portal, admin dashboard and Django admin in English whatever language the visitor chose.

    Runs right after ``LocaleMiddleware`` and only changes the active translation for this request; the
    visitor's saved language is left alone, so the storefront is still Arabic when they go back to it.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path_info.startswith(STAFF_PATH_PREFIXES):
            translation.activate("en")
            request.LANGUAGE_CODE = "en"
        return self.get_response(request)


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
