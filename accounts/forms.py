"""Django forms for the accounts app."""

from __future__ import annotations

from django import forms
from django.conf import settings
import socket
from accounts.models import Address
from core.models import Emirate
from core.validators import validate_uae_mobile, validate_postal_code


def validate_real_email_domain(email: str) -> str:
    """Validate email formatting, reject purely numeric/dummy domains, and check DNS resolvability."""
    email_clean = (email or "").strip().lower()
    if "@" not in email_clean:
        raise forms.ValidationError("Please enter a valid email address.")
    
    local_part, domain = email_clean.rsplit("@", 1)
    if "." not in domain or len(domain.split(".")[-1]) < 2:
        raise forms.ValidationError("Please enter a valid email address with a complete domain.")
        
    domain_parts = domain.split(".")
    domain_prefix = domain_parts[0]
    
    if domain_prefix.isdigit():
        raise forms.ValidationError("Please enter a valid, active email address.")
        
    invalid_domains = {
        "123.com", "000.com", "test.com", "example.com", "example.org", 
        "sample.com", "dummy.com", "fake.com", "mailinator.com", 
        "tempmail.com", "yopmail.com", "10minutemail.com", "guerrillamail.com", "disposable.com"
    }
    if domain in invalid_domains:
        raise forms.ValidationError("Please enter a valid, active email address.")

    resolved = False
    old_timeout = socket.getdefaulttimeout()
    try:
        socket.setdefaulttimeout(2.5)
        for host in (domain, f"mail.{domain}", f"mx.{domain}"):
            try:
                socket.getaddrinfo(host, None)
                resolved = True
                break
            except (socket.gaierror, socket.timeout, Exception):
                continue
    finally:
        socket.setdefaulttimeout(old_timeout)
            
    if not resolved:
        raise forms.ValidationError("Please enter a valid, active email address.")
        
    return email_clean


class OTPRequestForm(forms.Form):
    """Form to request an OTP for phone-based authentication."""

    phone = forms.CharField(
        max_length=20,
        label="Phone number",
        widget=forms.TextInput(attrs={"autocomplete": "tel"}),
    )
    purpose = forms.ChoiceField(
        choices=[
            ("login", "Login"),
            ("signup", "Sign Up"),
            ("password_reset", "Password Reset"),
        ],
        label="Purpose",
    )


class OTPVerifyForm(forms.Form):
    """Form to verify a submitted OTP code."""

    phone = forms.CharField(max_length=20, label="Phone number")
    otp_code = forms.CharField(max_length=6, min_length=6, label="OTP code")
    purpose = forms.ChoiceField(
        choices=[
            ("login", "Login"),
            ("signup", "Sign Up"),
            ("password_reset", "Password Reset"),
        ],
        label="Purpose",
    )


class EmailRegistrationForm(forms.Form):
    """Form for email-based customer registration."""

    email = forms.EmailField(label="Email")
    password = forms.CharField(
        widget=forms.PasswordInput,
        min_length=8,
        label="Password",
    )
    name = forms.CharField(max_length=150, label="Full name")

    def clean_email(self):
        return validate_real_email_domain(self.cleaned_data["email"])


class GoogleLoginForm(forms.Form):
    """Form accepting a Google ID token from the client."""

    id_token = forms.CharField(widget=forms.HiddenInput)


class GuestCheckoutForm(forms.Form):
    """Form to issue a guest checkout token for a cart session."""

    cart_id = forms.CharField(max_length=64, label="Cart ID")


class ForgotPasswordForm(forms.Form):
    """Form to initiate password reset via OTP."""

    phone = forms.CharField(max_length=20, label="Phone number")


class ResetPasswordForm(forms.Form):
    """Form to set a new password after OTP verification."""

    phone = forms.CharField(max_length=20, label="Phone number")
    otp_code = forms.CharField(max_length=6, min_length=6, label="OTP code")
    new_password = forms.CharField(widget=forms.PasswordInput, min_length=8, label="New password")


class ForgotPasswordEmailForm(forms.Form):
    """Form to initiate password reset via email OTP."""

    email = forms.EmailField(
        label="Email address",
        widget=forms.EmailInput(attrs={"class": "form-control"}),
    )

    def clean_email(self):
        email = validate_real_email_domain(self.cleaned_data["email"])
        from django.contrib.auth import get_user_model
        User = get_user_model()
        if not User.objects.filter(email=email).exists():
            raise forms.ValidationError("No account is registered with this email address.")
        return email


class ResetPasswordEmailForm(forms.Form):
    """Form to reset password after email OTP verification."""

    email = forms.EmailField(widget=forms.HiddenInput())
    otp_code = forms.CharField(
        max_length=4,
        min_length=4,
        label="4-Digit OTP Code",
        widget=forms.TextInput(attrs={
            "class": "form-control text-center fs-2 letter-spacing-lg",
            "placeholder": "• • • •",
            "autocomplete": "one-time-code",
            "maxlength": "4",
        }),
    )
    new_password = forms.CharField(
        widget=forms.PasswordInput(attrs={"class": "form-control", "placeholder": "New Password"}),
        min_length=8,
        label="New Password",
    )
    confirm_password = forms.CharField(
        widget=forms.PasswordInput(attrs={"class": "form-control", "placeholder": "Confirm Password"}),
        min_length=8,
        label="Confirm Password",
    )

    def clean(self):
        cleaned_data = super().clean()
        new_password = cleaned_data.get("new_password")
        confirm_password = cleaned_data.get("confirm_password")
        if new_password and confirm_password and new_password != confirm_password:
            self.add_error("confirm_password", "Passwords do not match.")
        return cleaned_data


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
    """Form to request an OTP for email-based login/signup."""

    email = forms.EmailField(
        label="Email address",
        widget=forms.EmailInput(attrs={"class": "form-control", "placeholder": "you@example.com"}),
    )

    def clean_email(self):
        return validate_real_email_domain(self.cleaned_data["email"])


class EmailOTPVerifyForm(forms.Form):
    """Form to verify an email OTP code."""

    email = forms.EmailField(widget=forms.HiddenInput())
    otp_code = forms.CharField(
        max_length=4,
        min_length=4,
        label="4-Digit OTP Code",
        widget=forms.TextInput(attrs={
            "class": "form-control text-center fs-2 letter-spacing-lg",
            "placeholder": "• • • •",
            "autocomplete": "one-time-code",
            "maxlength": "4",
        }),
    )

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
