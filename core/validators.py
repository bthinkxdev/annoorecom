"""Shared validators for UAE mobile numbers, emirates and postal references.

Checkout, saved addresses and the dashboard address editor all call these, so a
value accepted in one place is never rejected in another.
"""

from __future__ import annotations

import re

from django.core.exceptions import ValidationError

EMIRATES: tuple[str, ...] = (
    "Abu Dhabi",
    "Dubai",
    "Sharjah",
    "Ajman",
    "Umm Al Quwain",
    "Ras Al Khaimah",
    "Fujairah",
)

MOBILE_ERROR = "Enter a valid UAE mobile number, e.g. 50 123 4567 or +971 50 123 4567."
PINCODE_ERROR = "Enter a valid postal code / PO Box (letters, digits, spaces or dashes only)."

# UAE mobile numbers: 9 national digits starting with 5 (50, 52, 54, 55, 56, 58),
# optionally written with a leading 0 or the +971 / 00971 country code.
_MOBILE_RE = re.compile(r"5[0245689]\d{7}")
_POSTAL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9 \-]{0,18}")


def normalize_uae_mobile(raw: object) -> str:
    """
    Return the 9-digit national UAE mobile number, or "" when ``raw`` is not valid.

    Accepts ``501234567``, ``0501234567``, ``+971 50 123 4567`` and ``00971501234567``.
    """
    value = re.sub(r"[\s\-()]", "", str(raw or ""))
    if value.startswith("+971"):
        value = value[4:]
    elif value.startswith("00971"):
        value = value[5:]
    elif value.startswith("971") and len(value) == 12:
        value = value[3:]
    elif value.startswith("0") and len(value) == 10:
        value = value[1:]
    return value if _MOBILE_RE.fullmatch(value) else ""


def format_uae_mobile(raw: object) -> str:
    """Canonical ``+971XXXXXXXXX`` form, or "" when invalid."""
    national = normalize_uae_mobile(raw)
    return f"+971{national}" if national else ""


def normalize_postal_code(raw: object) -> str:
    """Return a cleaned postal code / PO Box, or "" when empty or invalid."""
    value = str(raw or "").strip()
    return value if _POSTAL_RE.fullmatch(value) else ""


def validate_uae_mobile(value: object) -> None:
    if not normalize_uae_mobile(value):
        raise ValidationError(MOBILE_ERROR, code="invalid_mobile")


def validate_postal_code(value: object) -> None:
    """Postal code is optional in the UAE; validate only when supplied."""
    if str(value or "").strip() and not normalize_postal_code(value):
        raise ValidationError(PINCODE_ERROR, code="invalid_postal_code")


# Historical migrations (accounts.0012) import this name; kept so the migration graph loads.
validate_indian_pincode = validate_postal_code
