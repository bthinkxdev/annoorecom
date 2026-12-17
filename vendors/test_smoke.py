"""Smoke test: every parameterless page renders for the right role (catches stale template references)."""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import NoReverseMatch, URLPattern, URLResolver, get_resolver, reverse

from accounts.services import register_customer_email
from orders.models import OrderStatus
from orders.services import transition_vendor_order
from vendors.testing import make_cart, make_product, make_vendor, place_cod_order

User = get_user_model()
PW = "Str0ng-Passw0rd-2026"

#views that need a specific payload / POST or are intentionally not plain pages
SKIP_NAMES = {
    "logout", "set-currency", "set-country", "submit-inquiry", "service-worker", "health", "sitemap-index",
    "reports-export", "reports-recompute", "order-bulk-invoice", "image_captcha", "search-suggest",
}


def collect(namespace: str):
    """(url_name, kwargs-less url) for every parameterless route in a namespace."""
    out = []

    def walk(patterns, prefix=""):
        for p in patterns:
            if isinstance(p, URLResolver):
                walk(p.url_patterns, prefix + str(p.pattern))
            elif isinstance(p, URLPattern) and p.name:
                out.append(p.name)

    ns = get_resolver().namespace_dict.get(namespace)
    if ns:
        walk(ns[1].url_patterns)
    names = []
    for name in out:
        try:
            names.append((name, reverse(f"{namespace}:{name}")))
        except NoReverseMatch:
            pass
    return names


class PageSmokeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser("root", "root@example.com", PW)
        cls.vendor = make_vendor(slug="smoke-v")
        cls.other = make_vendor(slug="smoke-w")
        cls.product = make_product(cls.vendor, price="30.00", stock=20)
        cls.product2 = make_product(cls.other, price="20.00", stock=20)
        cls.profile = register_customer_email(email="shopper@example.com", password=PW, name="Shopper One")
        cls.order = place_cod_order(make_cart([(cls.product, 1), (cls.product2, 2)], profile=cls.profile), profile=cls.profile)
        cls.order.delivery_address_snapshot = {"name": "Shopper One", "email": "shopper@example.com", "phone": "+971501234567",
                                               "line1": "1 Road", "city": "Dubai", "state": "Dubai"}
        cls.order.save()
        cls.vo = cls.order.vendor_orders.get(vendor=cls.vendor)
        for s in (OrderStatus.CONFIRMED, OrderStatus.PROCESSING, OrderStatus.READY_FOR_DISPATCH, OrderStatus.DISPATCHED, OrderStatus.DELIVERED):
            transition_vendor_order(vendor_order=cls.vo, new_status=s)

    def check_pages(self, namespace, expect=(200,)):
        bad = []
        for name, url in collect(namespace):
            if name in SKIP_NAMES:
                continue
            response = self.client.get(url, follow=False)
            if response.status_code not in expect and response.status_code not in (301, 302):
                bad.append(f"{namespace}:{name} {url} -> {response.status_code}")
        self.assertEqual(bad, [], "\n".join(bad))

    def test_dashboard_pages_render_for_super_admin(self):
        self.client.force_login(self.admin)
        self.check_pages("dashboard")

    def test_dashboard_detail_pages_render(self):
        self.client.force_login(self.admin)
        urls = [
            reverse("dashboard:order-detail", args=[self.order.pk]),
            reverse("dashboard:order-invoice", args=[self.order.pk]),
            reverse("dashboard:vendor-detail", args=[self.vendor.pk]),
            reverse("dashboard:vendor-update", args=[self.vendor.pk]),
            reverse("dashboard:finance-vendor", args=[self.vendor.pk]),
            reverse("dashboard:product-update", args=[self.product.pk]),
            reverse("dashboard:product-update-advanced", args=[self.product.pk]),
            reverse("dashboard:staff-update", args=[self.admin.pk]),
            reverse("dashboard:commission-list") + f"?vendor={self.vendor.pk}",
            reverse("dashboard:order-list") + f"?vendor={self.vendor.pk}&status=delivered&source=marketplace&q=x",
            reverse("dashboard:audit-list") + "?category=financial&q=commission",
            reverse("dashboard:audit-list") + "?export=csv",
        ]
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 200, url)
        post = self.client.post(reverse("dashboard:order-bulk-invoice"), {"order_ids": [self.order.pk]})
        self.assertEqual(post.status_code, 200)

    def test_public_storefront_pages_render(self):
        for name in ("cms:homepage", "catalog:plp", "vendors:stores", "orders:track", "core:offline", "core:manifest",
                     "vendors:register", "vendors:login", "vendors:password-reset", "core:about-us", "core:faq",
                     "core:contact-us", "cart:page", "cart:drawer"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        self.assertEqual(self.client.get(self.vendor.get_absolute_url()).status_code, 200)
        self.assertEqual(self.client.get(reverse("catalog:pdp", kwargs={"slug": self.product.slug})).status_code, 200)
        self.assertEqual(self.client.get(reverse("catalog:plp") + "?sort=price_asc&in_stock=1").status_code, 200)
        self.assertEqual(self.client.get(reverse("catalog:search-suggest") + "?q=prod").status_code, 200)
        self.assertEqual(self.client.get("/sitemap.xml").status_code, 200)

    def test_checkout_page_renders_with_timer_for_guest(self):
        from django.core.cache import cache

        cache.clear()      #stock holds are throttled per client IP
        cart_resp = self.client.post(reverse("cart:add"), {"product_id": self.product.pk, "quantity": 1}, HTTP_HX_REQUEST="true")
        self.assertEqual(cart_resp.status_code, 200)
        response = self.client.get(reverse("checkout:checkout"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "reservation-timer")
        self.assertContains(response, "Time left")
        self.assertContains(response, "Cash on Delivery")

    def test_customer_pages_render(self):
        self.client.force_login(self.profile.user)
        for name in ("orders:list", "accounts:dashboard"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        self.assertEqual(self.client.get(reverse("orders:detail", kwargs={"order_id": self.order.pk})).status_code, 200)
        self.assertEqual(self.client.get(reverse("orders:tracking", kwargs={"order_id": self.order.pk})).status_code, 200)
        self.assertEqual(self.client.get(reverse("accounts:customer-invoice", kwargs={"pk": self.order.pk})).status_code, 200)

    def test_vendor_portal_pages_render(self):
        self.client.force_login(self.vendor.user)
        for name in ("vendors:portal-home", "vendors:portal-products", "vendors:portal-product-create", "vendors:portal-inventory",
                     "vendors:portal-orders", "vendors:portal-earnings", "vendors:portal-store"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        self.assertEqual(self.client.get(reverse("vendors:portal-order-detail", kwargs={"pk": self.vo.pk})).status_code, 200)
        self.assertEqual(self.client.get(reverse("vendors:portal-product-update", kwargs={"pk": self.product.pk})).status_code, 200)
