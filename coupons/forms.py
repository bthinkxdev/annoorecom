"""Vendor coupon form."""

from __future__ import annotations

import re

from django import forms

from coupons.models import Coupon, DiscountType

CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9_-]{2,31}$")
_DATETIME = forms.DateTimeInput(attrs={"type": "datetime-local", "class": "form-control"}, format="%Y-%m-%dT%H:%M")


class CouponForm(forms.ModelForm):
    starts_at = forms.DateTimeField(required=False, widget=_DATETIME, input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S"])
    ends_at = forms.DateTimeField(required=False, widget=_DATETIME, input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S"])

    class Meta:
        model = Coupon
        fields = [
            "code", "discount_type", "value", "min_order_amount", "max_discount_amount",
            "starts_at", "ends_at", "usage_limit", "per_customer_limit", "is_active",
        ]
        widgets = {
            "code": forms.TextInput(attrs={"class": "form-control text-uppercase", "autocomplete": "off", "maxlength": 32}),
            "discount_type": forms.Select(attrs={"class": "form-select"}),
            "value": forms.NumberInput(attrs={"class": "form-control", "step": "0.01", "min": "0.01"}),
            "min_order_amount": forms.NumberInput(attrs={"class": "form-control", "step": "0.01", "min": "0"}),
            "max_discount_amount": forms.NumberInput(attrs={"class": "form-control", "step": "0.01", "min": "0.01"}),
            "usage_limit": forms.NumberInput(attrs={"class": "form-control", "min": "1"}),
            "per_customer_limit": forms.NumberInput(attrs={"class": "form-control", "min": "1"}),
            "is_active": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            #a code is what customers hold; changing it would silently break shared codes
            self.fields["code"].disabled = True

    def clean_code(self):
        code = (self.cleaned_data.get("code") or "").strip().upper()
        if not CODE_RE.match(code):
            raise forms.ValidationError("Use 3-32 letters, numbers, dashes or underscores (for example EID20).")
        if not self.instance.pk and Coupon.objects.filter(code=code).exists():
            raise forms.ValidationError("This code is already taken. Choose another.")
        return code

    def clean(self):
        data = super().clean()
        kind, value = data.get("discount_type"), data.get("value")
        if kind == DiscountType.PERCENT and value is not None and value > 100:
            self.add_error("value", "A percentage cannot be more than 100.")
        if kind == DiscountType.FIXED and data.get("max_discount_amount") is not None:
            data["max_discount_amount"] = None  # the cap only applies to percentage coupons
        start, end = data.get("starts_at"), data.get("ends_at")
        if start and end and end <= start:
            self.add_error("ends_at", "The end must be after the start.")
        return data
