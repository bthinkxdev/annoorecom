"""URL routing for vendor storefronts, onboarding and the vendor portal."""

from __future__ import annotations

from django.urls import path

from vendors.views import onboarding, portal, public

app_name = "vendors"

urlpatterns = [
    # --- public storefronts
    path("stores/", public.stores_directory, name="stores"),
    path("store/<slug:slug>/", public.store_home, name="store-home"),
    path("store/<slug:slug>/collection/<slug:collection_slug>/", public.store_home, name="store-collection"),
    path("store/<slug:slug>/products/<slug:product_slug>/", public.store_product, name="store-pdp"),

    # --- onboarding & auth
    path("vendor/register/", onboarding.register, name="register"),
    path("vendor/register/done/", onboarding.register_done, name="register-done"),
    path("vendor/verify/resend/", onboarding.resend_verification, name="resend-verification"),
    path("vendor/verify/<str:token>/", onboarding.verify_email, name="verify-email"),
    path("vendor/invite/<str:token>/", onboarding.accept_invite, name="accept-invite"),
    path("vendor/login/", onboarding.vendor_login, name="login"),
    path("vendor/logout/", onboarding.vendor_logout, name="logout"),
    path("vendor/password-reset/", onboarding.VendorPasswordResetView.as_view(), name="password-reset"),
    path("vendor/password-reset/done/", onboarding.VendorPasswordResetDoneView.as_view(), name="password-reset-done"),
    path("vendor/reset/<uidb64>/<token>/", onboarding.VendorPasswordResetConfirmView.as_view(), name="password-reset-confirm"),
    path("vendor/reset/done/", onboarding.VendorPasswordResetCompleteView.as_view(), name="password-reset-complete"),

    # --- vendor portal
    path("vendor/", portal.portal_home, name="portal-home"),
    path("vendor/products/", portal.product_list, name="portal-products"),
    path("vendor/products/new/", portal.product_create, name="portal-product-create"),
    path("vendor/products/<int:pk>/edit/", portal.product_update, name="portal-product-update"),
    path("vendor/products/<int:pk>/edit/advanced/", portal.product_update_advanced, name="portal-product-update-advanced"),
    path("vendor/products/<int:pk>/toggle-active/", portal.product_toggle_active, name="portal-product-toggle"),
    path("vendor/collections/", portal.collection_list, name="portal-collections"),
    path("vendor/collections/new/", portal.collection_edit, name="portal-collection-create"),
    path("vendor/collections/<int:pk>/edit/", portal.collection_edit, name="portal-collection-update"),
    path("vendor/collections/<int:pk>/delete/", portal.collection_delete, name="portal-collection-delete"),
    path("vendor/inventory/", portal.inventory, name="portal-inventory"),
    path("vendor/orders/", portal.order_list, name="portal-orders"),
    path("vendor/orders/<int:pk>/", portal.order_detail, name="portal-order-detail"),
    path("vendor/orders/<int:pk>/transition/", portal.order_transition, name="portal-order-transition"),
    path("vendor/earnings/", portal.earnings, name="portal-earnings"),
    path("vendor/store/", portal.store_settings, name="portal-store"),
]
