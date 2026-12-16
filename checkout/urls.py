"""URL routing for the checkout app."""

from __future__ import annotations

from django.urls import path

from checkout import views

app_name = "checkout"

urlpatterns = [
    path("", views.checkout_view, name="checkout"),
    path("place-order/", views.checkout_place_order_view, name="place-order"),
    path("payment/return/", views.payment_return_view, name="payment-return"),
    path("payment/cancel/", views.payment_cancel_view, name="payment-cancel"),
    path("fix-stock/", views.checkout_fix_stock_view, name="fix-stock"),
    path("coupon/apply/", views.coupon_apply_view, name="coupon-apply"),
    path("coupon/remove/", views.coupon_remove_view, name="coupon-remove"),
    path("confirmation/", views.checkout_confirmation_latest_view, name="confirmation-latest"),
    path("confirmation/<str:reference>/", views.checkout_confirmation_view, name="confirmation"),
]
