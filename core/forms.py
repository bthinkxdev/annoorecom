"""Django forms for the core app."""

from __future__ import annotations

from django import forms

from core.models import Currency


class ArabicFieldsMixin:
    """Mark every ``<field>_ar`` input as right-to-left Arabic text and explain what it is for."""

    ARABIC_HELP = "Shown instead of the English text when a customer browses in Arabic. Leave empty to show the English."

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            if name.endswith("_ar"):
                field.widget.attrs.update({"dir": "rtl", "lang": "ar"})
                field.widget.attrs.setdefault("placeholder", "Arabic (optional)")
                field.help_text = field.help_text or self.ARABIC_HELP


class CurrencyAdminForm(forms.ModelForm):
    """Admin form for Currency with uppercase code normalization."""

    class Meta:
        model = Currency
        fields = ("code", "symbol", "exchange_rate_to_base", "is_default")

    def clean_code(self) -> str:
        """Normalize currency code to uppercase."""
        return self.cleaned_data["code"].upper()


class ContactInquiryForm(forms.ModelForm):
    """Form for standard contact inquiries and quote requests."""

    class Meta:
        from core.models import ContactInquiry
        model = ContactInquiry
        fields = ("name", "email", "message")
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-control", "placeholder": "Your Name"}),
            "email": forms.EmailInput(attrs={"class": "form-control", "placeholder": "Your Email"}),
            "message": forms.Textarea(attrs={"class": "form-control", "rows": 4, "placeholder": "Your Message"}),
        }
