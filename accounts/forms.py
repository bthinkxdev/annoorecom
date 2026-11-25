"""Django forms for the accounts app."""

from __future__ import annotations

import hashlib
import socket
from concurrent.futures import ThreadPoolExecutor

from django import forms
from django.conf import settings
from django.core.cache import cache
from django.utils.translation import gettext as _

from accounts.models import Address
from core.models import Emirate
from core.validators import validate_uae_mobile, validate_postal_code


DNS_CACHE_SECONDS = 3600
DNS_TIMEOUT_SECONDS = 1.0
_INVALID_EMAIL_DOMAINS = {
    "123.com", "000.com", "test.com", "example.com", "example.org",
    "sample.com", "dummy.com", "fake.com", "mailinator.com",
    "tempmail.com", "yopmail.com", "10minutemail.com", "guerrillamail.com", "disposable.com"
}


def _domain_resolves(domain: str) -> bool:
    """
    One DNS lookup, bounded by ``DNS_TIMEOUT_SECONDS`` and cached per domain for an hour.

    Fails OPEN (True) when the resolver is slow or unreachable: the check is a typo filter, not a security
    control, and a request must never hang on a hostname an attacker chose. Only a definite "no such
    host" answer rejects the address.
    """
    key = "accounts:email_domain_ok:" + hashlib.sha256(domain.encode("utf-8")).hexdigest()[:32]
    cached = cache.get(key)
    if cached is not None:
        return bool(cached)
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        future = pool.submit(socket.getaddrinfo, domain, None)
        try:
            future.result(timeout=DNS_TIMEOUT_SECONDS)
            resolved = True
        except socket.gaierror:
            resolved = False
        except Exception:       # timeout / resolver trouble: do not reject; remember briefly so retries do not pile up threads
            cache.set(key, True, timeout=300)
            return True
    finally:
        pool.shutdown(wait=False)
    cache.set(key, resolved, timeout=DNS_CACHE_SECONDS)
    return resolved


def validate_real_email_domain(email: str) -> str:
    """Validate email shape, reject dummy domains and domains that definitely do not exist."""
    email_clean = (email or "").strip().lower()
    if "@" not in email_clean:
        raise forms.ValidationError(_("Please enter a valid email address."))

    _local, domain = email_clean.rsplit("@", 1)
    if "." not in domain or len(domain.split(".")[-1]) < 2:
        raise forms.ValidationError(_("Please enter a valid email address with a complete domain."))
    if domain.split(".")[0].isdigit() or domain in _INVALID_EMAIL_DOMAINS:
        raise forms.ValidationError(_("Please enter a valid, active email address."))
    if not _domain_resolves(domain):
        raise forms.ValidationError(_("Please enter a valid, active email address."))
    return email_clean


class GoogleLoginForm(forms.Form):
    """Form accepting a Google ID token from the client."""

    id_token = forms.CharField(widget=forms.HiddenInput)


class AddressForm(forms.ModelForm):
    """Create or update a customer delivery address."""

    class Meta:
        model = Address
        fields = ("label", "line1", "line2", "city", "state", "pincode", "is_default")


class AddressBookForm(AddressForm):
    """Saved-address form for the account area: UAE emirate select and postal-code validation."""

    state = forms.ChoiceField(
        label="Emirate",
        choices=[("", "Select emirate")] + list(Emirate.choices),
        widget=forms.Select(attrs={"class": "form-select"}),
    )

    class Meta(AddressForm.Meta):
        widgets = {
            "label": forms.TextInput(attrs={"class": "form-control", "placeholder": "Home, Office"}),
            "line1": forms.TextInput(attrs={"class": "form-control", "autocomplete": "address-line1"}),
            "line2": forms.TextInput(attrs={"class": "form-control", "autocomplete": "address-line2"}),
            "city": forms.TextInput(attrs={"class": "form-control", "autocomplete": "address-level2"}),
            "pincode": forms.TextInput(attrs={"class": "form-control", "autocomplete": "postal-code"}),
            "is_default": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }

    def clean_pincode(self):
        value = self.cleaned_data.get("pincode", "")
        validate_postal_code(value)
        return value


class AccountSettingsForm(forms.Form):
    """Language and newsletter preferences."""

    preferred_language = forms.ChoiceField(
        label="Language",
        choices=settings.LANGUAGES,
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    newsletter = forms.BooleanField(
        label="Send me offers and news by email",
        required=False,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )


class EmailOTPRequestForm(forms.Form):
    """Form to request an OTP for email-based login/signup (also the password-reset request)."""

    email = forms.EmailField(
        label="Email address",
        widget=forms.EmailInput(attrs={"class": "form-control", "placeholder": "you@example.com"}),
    )

    def clean_email(self):
        return validate_real_email_domain(self.cleaned_data["email"])


class _OTPCodeField(forms.CharField):
    """Exactly ``OTP_LENGTH`` digits."""

    def __init__(self, **kwargs):
        from accounts.services import OTP_LENGTH

        kwargs.setdefault("min_length", OTP_LENGTH)
        kwargs.setdefault("max_length", OTP_LENGTH)
        kwargs.setdefault("label", f"{OTP_LENGTH}-Digit OTP Code")
        kwargs.setdefault(
            "widget",
            forms.TextInput(attrs={
                "class": "form-control text-center fs-2 letter-spacing-lg",
                "placeholder": "• " * OTP_LENGTH,
                "autocomplete": "one-time-code",
                "inputmode": "numeric",
                "maxlength": str(OTP_LENGTH),
            }),
        )
        super().__init__(**kwargs)

    def clean(self, value):
        value = super().clean(value)
        if value and not value.isdigit():
            raise forms.ValidationError(_("Enter the digits from the email."))
        return value


class EmailOTPVerifyForm(forms.Form):
    """Form to verify an email OTP code."""

    email = forms.EmailField(widget=forms.HiddenInput())
    otp_code = _OTPCodeField()


class ResetPasswordEmailForm(forms.Form):
    """Form to reset password after email OTP verification."""

    email = forms.EmailField(widget=forms.HiddenInput())
    otp_code = _OTPCodeField()
    new_password = forms.CharField(
        widget=forms.PasswordInput(attrs={"class": "form-control", "placeholder": "New Password", "autocomplete": "new-password"}),
        min_length=8,
        label="New Password",
    )
    confirm_password = forms.CharField(
        widget=forms.PasswordInput(attrs={"class": "form-control", "placeholder": "Confirm Password", "autocomplete": "new-password"}),
        min_length=8,
        label="Confirm Password",
    )

    def clean(self):
        cleaned_data = super().clean()
        new_password = cleaned_data.get("new_password")
        confirm_password = cleaned_data.get("confirm_password")
        if new_password and confirm_password and new_password != confirm_password:
            self.add_error("confirm_password", _("Passwords do not match."))
        return cleaned_data


class CustomerProfileEditForm(forms.Form):
    """Form to edit retail customer profile and default address."""
    
    name = forms.CharField(max_length=150, label="Full name", widget=forms.TextInput(attrs={"class": "form-control"}))
    email = forms.EmailField(label="Email", required=False, widget=forms.EmailInput(attrs={"class": "form-control", "readonly": True}))
    phone = forms.CharField(max_length=20, label="Phone number", required=False, validators=[validate_uae_mobile], widget=forms.TextInput(attrs={"class": "form-control"}))

    address_line1 = forms.CharField(max_length=255, label="Address Line 1", required=False, widget=forms.TextInput(attrs={"class": "form-control"}))
    address_line2 = forms.CharField(max_length=255, label="Address Line 2", required=False, widget=forms.TextInput(attrs={"class": "form-control"}))
    city = forms.CharField(label="City", required=False, widget=forms.TextInput(attrs={"class": "form-control"}))
    state = forms.ChoiceField(
        label="Emirate",
        required=False,
        choices=[("", "Select emirate")] + list(Emirate.choices),
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    pincode = forms.CharField(max_length=20, label="PO Box / Postal Code", required=False, validators=[validate_postal_code], widget=forms.TextInput(attrs={"class": "form-control"}))
