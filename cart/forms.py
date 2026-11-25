"""Django forms for the cart app."""

from __future__ import annotations

from django import forms


MAX_LINE_QUANTITY = 99


class CartAddForm(forms.Form):
    """Add-to-cart input: every number is validated here, never parsed with a bare ``int()``."""

    product_id = forms.IntegerField(min_value=1)
    variant_id = forms.IntegerField(min_value=1, required=False)
    quantity = forms.IntegerField(min_value=1, max_value=MAX_LINE_QUANTITY, required=False, initial=1)

    def clean_quantity(self):
        return self.cleaned_data.get("quantity") or 1


class CartLineForm(forms.Form):
    """Identify one cart line."""

    cart_item_id = forms.IntegerField(min_value=1)


class WishlistToggleForm(forms.Form):
    product_id = forms.IntegerField(min_value=1)


class CartQuantityForm(forms.Form):
    """Increment/decrement a single cart line by a +1/-1 delta."""

    cart_item_id = forms.IntegerField(min_value=1)
    delta = forms.IntegerField(min_value=-1, max_value=1)

