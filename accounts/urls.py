"""URL routing for the accounts app."""

from __future__ import annotations

from django.urls import path

from accounts import views

app_name = "accounts"

urlpatterns = [
    path("register/", views.email_register_view, name="register"),
    path("login/email-otp/", views.email_otp_request_view, name="login-email-otp"),
    path("verify-email-otp/", views.email_otp_verify_view, name="verify-email-otp"),
    path("resend-email-otp/", views.resend_email_otp_view, name="resend-email-otp"),
    path("logout/", views.email_logout_view, name="logout"),
    path("login/google/", views.google_login_view, name="login-google"),
    path("guest-checkout/", views.guest_checkout_view, name="guest-checkout"),
    path("password/forgot/", views.forgot_password_view, name="forgot-password"),
    path("password/reset/", views.reset_password_view, name="reset-password"),
    path("dashboard/", views.dashboard_view, name="dashboard"),
    path("profile/edit/", views.edit_profile_view, name="edit-profile"),
    path("dashboard/orders/<int:pk>/invoice/", views.customer_invoice_detail, name="customer-invoice"),
    path("addresses/", views.address_list_create_view, name="address-list-create"),
    path("addresses/<int:address_id>/", views.address_detail_view, name="address-detail"),
    path("address-book/", views.address_book_view, name="addresses"),
    path("address-book/new/", views.address_create_view, name="address-create"),
    path("address-book/<int:address_id>/edit/", views.address_edit_view, name="address-edit"),
    path("address-book/<int:address_id>/delete/", views.address_delete_view, name="address-delete"),
    path("address-book/<int:address_id>/default/", views.address_set_default_view, name="address-set-default"),
    path("settings/", views.account_settings_view, name="settings"),

    path("wishlist/shared/", views.wishlist_shared_view, name="wishlist-shared"),
    path("wishlist/add/", views.wishlist_add_view, name="wishlist-add"),
    path("wishlist/remove/", views.wishlist_remove_view, name="wishlist-remove"),
    path(
        "wishlist/shared/mutate/",
        views.wishlist_shared_mutate_view,
        name="wishlist-shared-mutate",
    ),
    path("wishlist/", views.wishlist_view, name="wishlist"),

]
