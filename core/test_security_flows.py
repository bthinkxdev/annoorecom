"""Regression tests for the security hardening pass: checkout, reviews, sanitiser, CSV, cart, vendors."""

from __future__ import annotations

import re
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, TestCase
from django.urls import reverse

from core.test_security import make_staff
from vendors.testing import make_cart, make_product, make_vendor, place_cod_order


def fill_cart(client, product, quantity=1):
    return client.post(reverse("cart:add"), {"product_id": product.pk, "quantity": quantity}, HTTP_HX_REQUEST="true")


def checkout_form(client, **over):
    page = client.get(reverse("checkout:checkout"))
    key = re.search(r'name="idempotency_key" value="([^"]+)"', page.content.decode()).group(1)
    data = {
        "guest_name": "Attacker Name", "guest_email": "victim@example.com", "guest_phone": "50 765 4321",
        "guest_address_line1": "Villa 7, Palm Street", "guest_address_line2": "", "guest_city": "Jumeirah",
        "guest_state": "Dubai", "guest_pincode": "", "gateway_key": "cod", "idempotency_key": key, "accept_terms": "on",
    }
    data.update(over)
    return data


class CheckoutIdempotencyTests(TestCase):
    """H2: the placement key is server generated and can never return another customer's order."""

    def setUp(self):
        cache.clear()
        self.vendor = make_vendor(slug="idem")
        self.product = make_product(self.vendor, stock=20)

    def test_key_on_the_page_is_random_not_derivable(self):
        keys = set()
        for _ in range(2):
            c = Client()
            fill_cart(c, self.product)
            page = c.get(reverse("checkout:checkout")).content.decode()
            keys.add(re.search(r'name="idempotency_key" value="([^"]+)"', page).group(1))
        self.assertEqual(len(keys), 2)
        for key in keys:
            self.assertFalse(key.startswith("co-"))
            self.assertGreaterEqual(len(key), 30)

    def test_foreign_key_never_returns_someone_elses_order(self):
        from orders.models import Order

        victim = Client()
        fill_cart(victim, self.product)
        data = checkout_form(victim, guest_name="Victim Person", guest_address_line1="Secret Villa 1")
        victim.post(reverse("checkout:place-order"), data, HTTP_HX_REQUEST="true")
        victim_order = Order.objects.get()

        attacker = Client()
        fill_cart(attacker, self.product)
        data2 = checkout_form(attacker, idempotency_key=data["idempotency_key"], guest_name="Mallory")
        response = attacker.post(reverse("checkout:place-order"), data2, HTTP_HX_REQUEST="true")
        self.assertEqual(Order.objects.count(), 2)
        mine = Order.objects.exclude(pk=victim_order.pk).get()
        self.assertEqual(mine.delivery_address_snapshot["name"], "Mallory")
        self.assertNotEqual(mine.idempotency_key, victim_order.idempotency_key)
        self.assertEqual(attacker.session["last_order_reference"], mine.public_reference)
        page = attacker.get(response["HX-Redirect"])
        self.assertNotContains(page, "Secret Villa 1")
        self.assertNotContains(page, victim_order.public_reference)

    def test_double_submit_with_the_page_key_returns_the_same_order(self):
        from orders.models import Order

        fill_cart(self.client, self.product)
        data = checkout_form(self.client)
        first = self.client.post(reverse("checkout:place-order"), data, HTTP_HX_REQUEST="true")
        second = self.client.post(reverse("checkout:place-order"), data, HTTP_HX_REQUEST="true")
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(first["HX-Redirect"], second["HX-Redirect"])
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 19)

    def test_service_never_returns_an_order_found_by_key_alone(self):
        from checkout.exceptions import CheckoutSessionError
        from checkout.services import create_checkout_session, place_order
        from orders.models import Order

        place_cod_order(make_cart([(self.product, 1)]), key="taken-key")
        cart = make_cart([(self.product, 1)])
        session = create_checkout_session(cart=cart, session_key=cart.session_key)
        with patch("checkout.services._after_order_placed"), self.assertRaises(CheckoutSessionError):
            place_order(checkout_session_id=session.pk, idempotency_key="taken-key", gateway_key="cod", terms_accepted=True)
        self.assertEqual(Order.objects.count(), 1)


class GuestCheckoutOwnershipTests(TestCase):
    """M1: a typed email never attaches an order to (or creates) an account."""

    def setUp(self):
        cache.clear()
        self.vendor = make_vendor(slug="m1")
        self.product = make_product(self.vendor, stock=20)

    def test_guest_order_is_not_attached_to_the_victims_account(self):
        from accounts.models import CustomerProfile
        from accounts.services import register_customer_email
        from orders.models import Order

        victim = register_customer_email(email="victim@example.com", password="Pass-12345-xyz", name="Real Victim")
        fill_cart(self.client, self.product)
        self.client.post(reverse("checkout:place-order"), checkout_form(self.client), HTTP_HX_REQUEST="true")
        order = Order.objects.get()
        self.assertIsNone(order.customer_profile)
        self.assertTrue(order.is_guest_checkout)
        self.assertEqual(Order.objects.filter(customer_profile=victim).count(), 0)
        victim.user.refresh_from_db()
        self.assertEqual(victim.user.first_name, "Real")
        self.assertEqual(CustomerProfile.objects.count(), 1)

    def test_guest_checkout_does_not_create_accounts(self):
        from accounts.models import CustomerProfile

        fill_cart(self.client, self.product)
        self.client.post(reverse("checkout:place-order"), checkout_form(self.client, guest_email="new@example.com"), HTTP_HX_REQUEST="true")
        self.assertEqual(CustomerProfile.objects.count(), 0)

    def test_coupon_customer_key_collapses_aliases(self):
        from coupons.services import customer_key

        base = customer_key(email="jane.doe@gmail.com")
        for alias in ("janedoe@gmail.com", "Jane.Doe+promo1@gmail.com", "j.a.n.e.d.o.e+x@googlemail.com"):
            self.assertEqual(customer_key(email=alias), base)
        self.assertEqual(customer_key(email="jane+a@corp.com"), customer_key(email="jane@corp.com"))
        self.assertNotEqual(customer_key(email="jane.x@corp.com"), customer_key(email="janex@corp.com"))   # dots only collapse on gmail

    def test_guest_coupon_use_is_capped_per_ip(self):
        from coupons.models import Coupon
        from orders.models import Order

        Coupon.objects.create(vendor=self.vendor, code="SAVE10", discount_type="fixed", value=Decimal("10"))
        with self.settings(COUPON_GUEST_ORDERS_PER_IP=1):
            fill_cart(self.client, self.product)
            self.client.post(reverse("checkout:coupon-apply"), {"code": "SAVE10"})
            ok = self.client.post(reverse("checkout:place-order"), checkout_form(self.client, guest_email="a@example.com"), HTTP_HX_REQUEST="true")
            self.assertIn("HX-Redirect", ok)
            self.assertEqual(Order.objects.count(), 1)
            fill_cart(self.client, self.product)
            self.client.post(reverse("checkout:coupon-apply"), {"code": "SAVE10"})
            blocked = self.client.post(reverse("checkout:place-order"), checkout_form(self.client, guest_email="b+alias@example.com"), HTTP_HX_REQUEST="true")
            self.assertNotIn("HX-Redirect", blocked)
            self.assertEqual(Order.objects.count(), 1)


class ConfirmationPrivacyTests(TestCase):
    """M8: only the placing session or the owner sees the address; Meta never receives the reference."""

    def setUp(self):
        cache.clear()
        self.vendor = make_vendor(slug="m8")
        self.product = make_product(self.vendor, stock=20)
        fill_cart(self.client, self.product)
        data = checkout_form(self.client, guest_address_line1="Hidden Street 99")
        self.response = self.client.post(reverse("checkout:place-order"), data, HTTP_HX_REQUEST="true")
        from orders.models import Order

        self.order = Order.objects.get()

    def test_redirect_url_carries_no_reference(self):
        self.assertEqual(self.response["HX-Redirect"], reverse("checkout:confirmation-latest"))
        self.assertNotIn(self.order.public_reference, self.response["HX-Redirect"])

    def test_placing_session_sees_full_address(self):
        self.assertContains(self.client.get(reverse("checkout:confirmation-latest")), "Hidden Street 99")
        self.assertContains(self.client.get(reverse("checkout:confirmation", args=[self.order.public_reference])), "Hidden Street 99")

    def test_anyone_with_the_reference_sees_only_masked_details(self):
        page = Client().get(reverse("checkout:confirmation", args=[self.order.public_reference]))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "Hidden Street 99")
        self.assertNotContains(page, "507654321")
        self.assertContains(page, "Jumeirah")

    def test_latest_confirmation_without_a_session_goes_to_tracking(self):
        self.assertRedirects(Client().get(reverse("checkout:confirmation-latest")), reverse("orders:track"))

    def test_meta_source_url_does_not_contain_the_reference(self):
        from core import meta_pixel
        from orders.models import Order

        c = Client()
        fill_cart(c, self.product)
        data = checkout_form(c)
        with patch.object(meta_pixel, "is_enabled", return_value=True), patch.object(meta_pixel, "dispatch_purchase_event"):
            c.post(reverse("checkout:place-order"), data, HTTP_HX_REQUEST="true")
        newest = Order.objects.order_by("-pk").first()
        self.assertNotIn(newest.public_reference, newest.meta_tracking["source_url"])


class StockHoldCapTests(TestCase):
    """M10: holds are capped and creating them is throttled per client."""

    def setUp(self):
        cache.clear()
        self.vendor = make_vendor(slug="m10")

    def test_hold_is_capped_per_line_but_checkout_still_works(self):
        from catalog.services import get_available_stock

        product = make_product(self.vendor, stock=100)
        fill_cart(self.client, product, quantity=40)
        self.assertEqual(self.client.get(reverse("checkout:checkout")).status_code, 200)
        self.assertEqual(get_available_stock(target=product), 100 - 10)

    def test_reservation_creation_is_throttled_per_ip(self):
        from catalog.models import StockReservation

        product = make_product(self.vendor, stock=100)
        with self.settings(CHECKOUT_RESERVATIONS_PER_IP=2):
            for _ in range(5):
                c = Client()
                fill_cart(c, product, quantity=3)
                self.assertEqual(c.get(reverse("checkout:checkout")).status_code, 200)
        self.assertEqual(StockReservation.objects.count(), 2)

    def test_reopening_checkout_keeps_the_existing_hold(self):
        from catalog.models import StockReservation

        product = make_product(self.vendor, stock=100)
        fill_cart(self.client, product, quantity=3)
        for _ in range(4):
            self.client.get(reverse("checkout:checkout"))
        self.assertEqual(StockReservation.objects.count(), 1)


class CheckoutHoldPageTests(TestCase):
    """What the checkout page offers, with and without a stock hold."""

    PLACE_ORDER = 'id="place-order-btn"'
    TIMER = 'id="reservation-banner"'

    def setUp(self):
        cache.clear()
        self.product = make_product(make_vendor(slug="hold-page"), stock=3)

    def open_checkout(self, client, quantity):
        fill_cart(client, self.product, quantity=quantity)
        return client.get(reverse("checkout:checkout"))

    def test_with_a_hold_the_timer_and_the_button_are_shown(self):
        page = self.open_checkout(self.client, 2)
        self.assertContains(page, self.TIMER)
        self.assertContains(page, self.PLACE_ORDER)

    def test_over_the_hold_limit_the_customer_can_still_order_but_is_promised_no_hold(self):
        with self.settings(CHECKOUT_RESERVATIONS_PER_IP=0):
            page = self.open_checkout(self.client, 2)
        self.assertNotContains(page, self.TIMER)
        self.assertContains(page, self.PLACE_ORDER)

    def test_stock_held_by_another_customer_blocks_the_button(self):
        self.open_checkout(Client(), 3)
        page = self.open_checkout(Client(), 1)
        self.assertEqual(page.context["shortages"], [(self.product.name, 1, 0)])
        self.assertNotContains(page, self.TIMER)
        self.assertNotContains(page, self.PLACE_ORDER)


class ReviewIntegrityTests(TestCase):
    """M3 + M4."""

    def setUp(self):
        cache.clear()
        self.vendor = make_vendor(slug="m3")
        self.product = make_product(self.vendor, stock=20)
        from accounts.services import register_customer_email

        self.profile = register_customer_email(email="buyer@example.com", password="Pass-12345-xyz", name="")
        self.client.force_login(self.profile.user)
        self.url = reverse("catalog:submit-review", args=[self.product.pk])
        self.payload = {"rating": 5, "title": "Great", "body": "Loved it"}

    def deliver(self):
        from orders.models import OrderStatus
        from orders.services import transition_vendor_order

        order = place_cod_order(make_cart([(self.product, 1)], profile=self.profile), profile=self.profile)
        vo = order.vendor_orders.get()
        for status in (OrderStatus.CONFIRMED, OrderStatus.PROCESSING, OrderStatus.READY_FOR_DISPATCH, OrderStatus.DISPATCHED, OrderStatus.DELIVERED):
            transition_vendor_order(vendor_order=vo, new_status=status)

    def test_cannot_review_without_a_delivered_purchase(self):
        from catalog.models import Review

        self.client.post(self.url, self.payload)
        self.assertEqual(Review.objects.count(), 0)

    def test_delivered_buyer_can_review_once_and_it_is_verified(self):
        from catalog.models import Review

        self.deliver()
        self.client.post(self.url, self.payload)
        self.client.post(self.url, self.payload)
        review = Review.objects.get()
        self.assertTrue(review.is_verified_purchase)
        self.assertEqual(review.moderation_status, "pending")

    def test_undelivered_order_does_not_count(self):
        from catalog.models import Review

        place_cod_order(make_cart([(self.product, 1)], profile=self.profile), profile=self.profile)
        self.client.post(self.url, self.payload)
        self.assertEqual(Review.objects.count(), 0)

    def test_hidden_product_cannot_be_reviewed(self):
        from catalog.models import Review

        self.deliver()
        self.product.is_active = False
        self.product.save()
        self.assertEqual(self.client.post(self.url, self.payload).status_code, 404)
        self.assertEqual(Review.objects.count(), 0)

    def test_vendor_cannot_review_own_product(self):
        from accounts.services import ensure_customer_profile_for_user
        from catalog.models import Review
        from catalog.services import ReviewNotAllowed, submit_review

        owner = ensure_customer_profile_for_user(user=self.vendor.user)
        with self.assertRaises(ReviewNotAllowed):
            submit_review(product=self.product, customer=owner, rating=5, title="t", body="b")
        self.assertEqual(Review.objects.count(), 0)

    def test_overlong_body_rejected_and_submissions_throttled(self):
        from catalog.models import Review

        self.deliver()
        self.client.post(self.url, {**self.payload, "body": "x" * 5000})
        self.assertEqual(Review.objects.count(), 0)
        statuses = [self.client.post(self.url, {**self.payload, "rating": 0}).status_code for _ in range(7)]
        self.assertIn(429, statuses)

    def test_duplicate_live_reviews_are_rejected_by_the_database(self):
        from django.db import IntegrityError, transaction

        from catalog.models import Review

        Review.objects.create(product=self.product, customer=self.profile, rating=4, title="a", body="b")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Review.objects.create(product=self.product, customer=self.profile, rating=4, title="a", body="b")

    def test_reviewer_is_never_shown_as_email_or_username(self):
        from catalog.models import Review

        Review.objects.create(product=self.product, customer=self.profile, rating=5, title="Nice", body="Good", moderation_status="approved")
        page = self.client.get(f"/shop/products/{self.product.slug}/")
        self.assertEqual(page.status_code, 200)
        self.assertNotIn("buyer@example.com", page.content.decode())
        self.assertContains(page, "Verified buyer")

    def test_reviewer_label_formats(self):
        from core.templatetags.storefront_tags import reviewer_label

        user = User(first_name="Layla", last_name="Hassan", email="l@x.com", username="l@x.com")
        self.assertEqual(reviewer_label(type("P", (), {"user": user})()), "Layla H.")
        user.first_name = ""
        self.assertEqual(reviewer_label(type("P", (), {"user": user})()), "Verified buyer")


class HtmlSanitiserTests(TestCase):
    """M5."""

    EVIL = '<p onclick="x()">Hi<script>alert(1)</script><a href="javascript:alert(1)">l</a><img src="data:text/html,x" onerror="x()"><iframe src="//e"></iframe><style>*{}</style></p>'

    def test_clean_html_removes_active_content_and_keeps_formatting(self):
        from core.sanitize import clean_html

        out = clean_html(self.EVIL + '<h2>1. Title</h2><ul><li><strong>a</strong></li></ul><a href="https://ok.com">ok</a>')
        for bad in ("<script", "onclick", "onerror", "javascript:", "<iframe", "<style", "data:"):
            self.assertNotIn(bad, out)
        self.assertIn("<h2>1. Title</h2>", out)
        self.assertIn('href="https://ok.com"', out)
        self.assertIn("noopener", out)
        self.assertEqual(clean_html(out), out)

    def test_models_sanitise_on_save(self):
        from catalog.models import SizeChart
        from cms.models import BlogPost, FAQItem, Page, PolicyDocument

        page = Page.objects.create(title="p", slug="p-x", body=self.EVIL)
        policy = PolicyDocument.objects.create(title="q", slug="q-x", body=self.EVIL)
        faq = FAQItem.objects.create(question="?", answer=self.EVIL)
        post = BlogPost.objects.create(title="b", slug="b-x", body=self.EVIL)
        chart = SizeChart.objects.create(name="c", content_html=self.EVIL + "<table><tr><td>1</td></tr></table>")
        for text in (page.body, policy.body, faq.answer, post.body, chart.content_html):
            self.assertNotIn("<script", text)
            self.assertNotIn("onclick", text)
        self.assertIn("<table>", chart.content_html)

    def test_render_cleans_rows_written_behind_the_models_back(self):
        from cms.models import Page

        page = Page.objects.create(title="p", slug="raw-p", body="x", is_published=True)
        Page.objects.filter(pk=page.pk).update(body=self.EVIL)
        html = self.client.get(reverse("core:page", args=["raw-p"])).content.decode()
        article = html.split('<article class="an-prose">')[1].split("</article>")[0]
        self.assertIn("Hi", article)
        for bad in ("alert(1)", "onclick", "<script", "javascript:"):
            self.assertNotIn(bad, article)

    def test_default_policies_keep_their_numbered_sections(self):
        from cms.default_policies import DEFAULT_POLICIES
        from core.sanitize import clean_html

        checked = 0
        for entry in DEFAULT_POLICIES:
            for text in entry:
                if isinstance(text, str) and "<h2>" in text:
                    cleaned = clean_html(text)
                    self.assertEqual(cleaned.count("<h2>"), text.count("<h2>"))
                    self.assertEqual(cleaned.count("<li>"), text.count("<li>"))
                    checked += 1
        self.assertGreater(checked, 0)


class CsvInjectionTests(TestCase):
    """M6."""

    def test_safe_cell(self):
        from core.csv_safe import safe_cell, safe_row

        for evil in ('=HYPERLINK("http://x")', "+1+1", "-2+3", "@SUM(A1)", "\t=1", "\r=1"):
            self.assertTrue(safe_cell(evil).startswith("'"), evil)
        self.assertEqual(safe_cell("plain"), "plain")
        self.assertEqual(safe_cell(-5), -5)
        self.assertEqual(safe_row(["=1", 3, None]), ["'=1", 3, None])

    def test_audit_export_neutralises_formulas(self):
        from core.models import AuditLog

        AuditLog.objects.create(category="auth", action="login.failed", object_repr="=cmd|calc", actor_label="@evil")
        self.client.force_login(make_staff(role="SuperAdmin"))
        body = self.client.get(reverse("dashboard:audit-list") + "?export=csv").content.decode()
        self.assertIn("'=cmd", body)
        self.assertNotIn(",=cmd", body)
        self.assertIn("'@evil", body)

    def test_every_csv_export_uses_the_safe_writer(self):
        import pathlib

        root = pathlib.Path(__file__).resolve().parent.parent
        offenders = []
        for path in root.rglob("*.py"):
            if ".venv" in path.parts or path.name in ("csv_safe.py", "test_security_flows.py"):
                continue
            if re.search(r"\bcsv\.writer\(|\bcsv\.DictWriter\(", path.read_text(encoding="utf-8", errors="ignore")):
                offenders.append(str(path))
        self.assertEqual(offenders, [])


class CartInputValidationTests(TestCase):
    """M9 + L1."""

    def setUp(self):
        cache.clear()
        self.vendor = make_vendor(slug="m9")
        self.product = make_product(self.vendor, stock=50)

    def test_malformed_quantities_answer_400_not_500(self):
        from cart.models import CartItem

        for bad in ("abc", "0", "-3", "1.5", "100000"):
            r = self.client.post(reverse("cart:add"), {"product_id": self.product.pk, "quantity": bad}, HTTP_HX_REQUEST="true")
            self.assertEqual(r.status_code, 400, bad)
        self.assertEqual(CartItem.objects.count(), 0)

    def test_missing_quantity_defaults_to_one(self):
        r = self.client.post(reverse("cart:add"), {"product_id": self.product.pk}, HTTP_HX_REQUEST="true")
        self.assertEqual(r.status_code, 200)

    def test_malformed_ids_answer_400(self):
        for data in ({"product_id": "x"}, {"product_id": "0"}, {}, {"product_id": self.product.pk, "variant_id": "zz"}):
            self.assertEqual(self.client.post(reverse("cart:add"), data).status_code, 400, data)
        self.assertEqual(self.client.post(reverse("cart:wishlist-toggle"), {"product_id": "x"}).status_code, 400)
        self.assertEqual(self.client.post(reverse("cart:remove"), {"cart_item_id": "x"}, HTTP_HX_REQUEST="true").status_code, 200)

    def test_variant_price_validates_input_and_visibility(self):
        url = reverse("catalog:variant-price", args=[self.product.pk])
        self.assertEqual(self.client.get(url, {"variant_id": "abc"}).status_code, 400)
        self.assertEqual(self.client.get(url, {"quantity": "abc"}).status_code, 200)
        hidden = make_product(self.vendor, approval_status="pending")
        self.assertEqual(self.client.get(reverse("catalog:variant-price", args=[hidden.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("catalog:variant-price", args=[999999])).status_code, 404)


class NoRowsForReadOnlyRequestsTests(TestCase):
    """M13."""

    def test_browsing_creates_no_session_cart_or_wishlist(self):
        from accounts.models import Wishlist
        from cart.models import Cart
        from django.contrib.sessions.models import Session

        product = make_product(make_vendor(slug="m13"), stock=5)
        for url in ("/", "/shop/", reverse("cart:count"), reverse("cart:status"), reverse("cart:page"), reverse("checkout:checkout")):
            self.client.get(url, follow=True)
        self.assertEqual(self.client.get(f"/shop/products/{product.slug}/").status_code, 200)
        self.assertEqual(Cart.objects.count(), 0)
        self.assertEqual(Wishlist.objects.count(), 0)
        self.assertEqual(Session.objects.count(), 0)

    def test_first_add_to_cart_creates_them(self):
        from cart.models import Cart

        product = make_product(make_vendor(slug="m13b"), stock=5)
        fill_cart(self.client, product)
        self.assertEqual(Cart.objects.count(), 1)


class ReportsEndpointPermissionTests(TestCase):
    """M11."""

    def test_requires_view_reports(self):
        url = reverse("reports:admin-dashboard")
        self.assertEqual(self.client.get(url).status_code, 401)
        self.client.force_login(make_staff(perms=("manage_content",)))
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(make_staff(perms=("view_reports",)))
        self.assertEqual(self.client.get(url).status_code, 200)


class ServiceWorkerCacheTests(TestCase):
    """M12."""

    def test_worker_never_caches_html(self):
        body = self.client.get("/sw.js").content.decode()
        self.assertNotIn("PAGE_CACHE", body)
        self.assertNotIn('headers.get("Set-Cookie")', body)
        for prefix in ("notifications", "reports", "marketing"):
            self.assertIn(prefix, body)
        self.assertIn("annoor-v4", body)
        navigation = body.split("Pages: NETWORK ONLY")[1]
        self.assertNotIn(".put(", navigation)


class SelfDealingTests(TestCase):
    """M2."""

    def setUp(self):
        cache.clear()
        self.vendor = make_vendor(slug="m2", phone="+971501112223")
        self.product = make_product(self.vendor, stock=20)

    def to_dispatched(self, vo):
        from orders.models import OrderStatus
        from orders.services import transition_vendor_order

        for status in (OrderStatus.CONFIRMED, OrderStatus.PROCESSING, OrderStatus.READY_FOR_DISPATCH, OrderStatus.DISPATCHED):
            transition_vendor_order(vendor_order=vo, new_status=status, actor=self.vendor.user)

    def own_order(self, **contact):
        base = {"name": "Self", "email": "someone@else.com", "phone": "+971509998887", "line1": "x", "city": "Dubai", "state": "Dubai"}
        base.update(contact)
        order = place_cod_order(make_cart([(self.product, 1)]), contact=base)
        return order.vendor_orders.get()

    def test_vendor_cannot_deliver_an_order_to_its_own_email_or_phone(self):
        from orders.exceptions import InvalidOrderStatusTransitionError
        from orders.models import OrderStatus
        from orders.services import self_dealing_reasons, transition_vendor_order

        for contact in ({"email": "M2@Example.com"}, {"email": "m2+shop@example.com"}, {"phone": "050 111 2223"}):
            vo = self.own_order(**contact)
            self.assertTrue(self_dealing_reasons(vo), contact)
            self.to_dispatched(vo)
            with self.assertRaises(InvalidOrderStatusTransitionError):
                transition_vendor_order(vendor_order=vo, new_status=OrderStatus.DELIVERED, actor=self.vendor.user)
            vo.refresh_from_db()
            self.assertEqual(vo.status, OrderStatus.DISPATCHED)
            transition_vendor_order(vendor_order=vo, new_status=OrderStatus.DELIVERED, actor=make_staff(role="SuperAdmin"))
            vo.refresh_from_db()
            self.assertEqual(vo.status, OrderStatus.DELIVERED)

    def test_normal_orders_are_unaffected(self):
        from orders.models import OrderStatus
        from orders.services import self_dealing_reasons, transition_vendor_order

        order = place_cod_order(
            make_cart([(self.product, 1)]),
            contact={"name": "Real", "email": "real@buyer.com", "phone": "+971521234567", "line1": "x", "city": "Dubai", "state": "Dubai"},
        )
        vo = order.vendor_orders.get()
        self.assertEqual(self_dealing_reasons(vo), [])
        self.to_dispatched(vo)
        transition_vendor_order(vendor_order=vo, new_status=OrderStatus.DELIVERED, actor=self.vendor.user)

    def test_portal_hides_deliver_action_and_dashboard_shows_flag(self):
        vo = self.own_order(email="m2@example.com")
        self.to_dispatched(vo)
        self.client.force_login(self.vendor.user)
        page = self.client.get(reverse("vendors:portal-order-detail", args=[vo.pk]))
        self.assertContains(page, "flagged for review")
        self.assertNotContains(page, "Mark delivered")
        self.client.post(reverse("vendors:portal-order-transition", args=[vo.pk]), {"new_status": "delivered"})
        vo.refresh_from_db()
        self.assertEqual(vo.status, "dispatched")
        self.client.force_login(make_staff(role="SuperAdmin"))
        self.assertContains(self.client.get(reverse("dashboard:order-detail", args=[vo.order_id])), "possible self-dealing")


class SuspendedVendorTests(TestCase):
    """L7."""

    def test_suspended_vendor_is_read_only_but_can_fulfil(self):
        vendor = make_vendor(slug="l7")
        product = make_product(vendor, stock=5)
        vo = place_cod_order(make_cart([(product, 1)])).vendor_orders.get()      #placed before the suspension
        vendor.status = "suspended"
        vendor.save()
        self.client.force_login(vendor.user)
        self.assertEqual(self.client.get(reverse("vendors:portal-products")).status_code, 200)
        response = self.client.post(reverse("vendors:portal-product-toggle", args=[product.pk]))
        self.assertEqual(response.status_code, 302)
        product.refresh_from_db()
        self.assertTrue(product.is_active)
        self.client.post(reverse("vendors:portal-store"), {"store_name": "Hacked"})
        vendor.refresh_from_db()
        self.assertNotEqual(vendor.store_name, "Hacked")
        self.client.post(reverse("vendors:portal-order-transition", args=[vo.pk]), {"new_status": "confirmed"})
        vo.refresh_from_db()
        self.assertEqual(vo.status, "confirmed")


class NginxMediaHeadersTests(TestCase):
    """L8."""

    def test_media_location_is_locked_down(self):
        import pathlib

        conf = (pathlib.Path(__file__).resolve().parent.parent / "deploy/nginx/annoor.conf").read_text(encoding="utf-8")
        block = conf.split("location /media/")[1].split("location / {")[0]
        for needle in ("nosniff", "default-src 'none'", "X-Frame-Options", "Content-Disposition"):
            self.assertIn(needle, block)
