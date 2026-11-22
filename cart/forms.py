"""Django forms for the cart app."""

from __future__ import annotations

from django import forms


class CartQuantityForm(forms.Form):
    """Increment/decrement a single cart line by a +1/-1 delta."""

    cart_item_id = forms.IntegerField(min_value=1)
    delta = forms.IntegerField(min_value=-1, max_value=1)

