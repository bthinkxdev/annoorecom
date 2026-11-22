"""Vendor-portal coupon routes (mounted under /vendor/coupons/)."""

from __future__ import annotations

from django.urls import path

from coupons import views

app_name = "coupons"

urlpatterns = [
    path("", views.coupon_list, name="portal-list"),
    path("new/", views.coupon_edit, name="portal-create"),
    path("<int:pk>/edit/", views.coupon_edit, name="portal-update"),
    path("<int:pk>/toggle/", views.coupon_toggle, name="portal-toggle"),
]
