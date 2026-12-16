"""URL routing for the core app."""

from __future__ import annotations

from django.urls import path

from core import views

app_name = "core"

urlpatterns = [
    path("health/", views.health_view, name="health"),
    path("manifest.webmanifest", views.manifest_view, name="manifest"),
    path("sw.js", views.service_worker_view, name="service-worker"),
    path("offline/", views.offline_view, name="offline"),
    path("preferences/currency/", views.set_currency_view, name="set-currency"),
    path("preferences/emirate/", views.set_emirate_view, name="set-emirate"),
    path("preferences/country/", views.set_country_view, name="set-country"),
    path("about-us/", views.about_us_view, name="about-us"),
    path("privacy-policy/", views.policy_view, {"slug": "privacy-policy"}, name="privacy-policy"),
    path("shipping-policy/", views.policy_view, {"slug": "shipping-and-delivery-policy"}, name="shipping-policy"),
    path("terms-of-service/", views.policy_view, {"slug": "terms-and-conditions"}, name="terms-of-service"),
    path("policies/<slug:slug>/", views.policy_view, name="policy"),
    path("help/", views.help_view, name="help"),
    path("contact-us/", views.contact_us_view, name="contact-us"),
    path("contact-us/submit/", views.submit_inquiry_view, name="submit-inquiry"),
    path("faq/", views.faq_view, name="faq"),
    path("blog/", views.blog_view, name="blog"),
    path("blog/<slug:slug>/", views.blog_detail_view, name="blog-detail"),
    path("p/<slug:slug>/", views.page_view, name="page"),
    path("captcha/<slug:scope>.png", views.ImageCaptchaImageView.as_view(), name="image_captcha"),
]
