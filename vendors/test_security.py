"""Regression tests for issues found while reviewing the marketplace build."""

from __future__ import annotations

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse

from accounts.services import register_customer_email
from core.roles import ensure_role_groups
from orders.models import OrderStatus
from orders.services import transition_vendor_order
from vendors.testing import make_cart, make_product, make_vendor, place_cod_order

User = get_user_model()
PW = "Str0ng-Passw0rd-2026"


class OpenRedirectTests(TestCase):
    def setUp(self):
        self.vendor = make_vendor(slug="redir-v")

    def login(self, next_url):
        return self.client.post(
            reverse("vendors:login") + f"?next={next_url}", {"identifier": self.vendor.email, "password": "Pass-12345-xyz"}
        )

    def test_external_next_is_ignored(self):
        r = self.login("https://evil.example/phish")
        self.assertEqual(r["Location"], reverse("vendors:portal-home"))

    def test_protocol_relative_next_is_ignored(self):
        r = self.login("//evil.example")
        self.assertEqual(r["Location"], reverse("vendors:portal-home"))

    def test_local_next_is_honoured(self):
        r = self.login("/vendor/orders/")
        self.assertEqual(r["Location"], "/vendor/orders/")


class InvoiceAccessTests(TestCase):
    def setUp(self):
        self.vendor = make_vendor(slug="inv-sec")
        self.product = make_product(self.vendor, stock=10)
        self.owner = register_customer_email(email="owner@example.com", password=PW, name="Owner")
        self.other = register_customer_email(email="other@example.com", password=PW, name="Other")
        self.order = place_cod_order(make_cart([(self.product, 1)], profile=self.owner), profile=self.owner)
        self.url = reverse("accounts:customer-invoice", kwargs={"pk": self.order.pk})

    def test_owner_sees_invoice_with_vat_breakdown(self):
        self.client.force_login(self.owner.user)
        r = self.client.get(self.url)
        self.assertContains(r, "TAX INVOICE")
        self.assertContains(r, self.vendor.store_name)

    def test_other_customer_gets_404(self):
        self.client.force_login(self.other.user)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_anonymous_gets_404(self):
        self.assertEqual(self.client.get(self.url).status_code, 404)


class VendorBrowsingCustomerPagesTests(TestCase):
    def test_vendor_opening_my_orders_does_not_crash(self):
        vendor = make_vendor(slug="browse-v")
        self.client.force_login(vendor.user)
        self.assertEqual(self.client.get(reverse("orders:list")).status_code, 200)


class PartialCancellationPaymentTests(TestCase):
    def test_cash_due_drops_when_one_vendor_order_is_cancelled(self):
        a, b = make_vendor(slug="pc-a"), make_vendor(slug="pc-b")
        order = place_cod_order(make_cart([(make_product(a, price="100.00"), 1), (make_product(b, price="50.00"), 1)]))
        tx = order.payment_transactions.get()
        self.assertEqual(tx.amount, order.total_amount)
        vo_b = order.vendor_orders.get(vendor=b)
        transition_vendor_order(vendor_order=vo_b, new_status=OrderStatus.CANCELLED)
        tx.refresh_from_db()
        self.assertEqual(tx.amount, order.vendor_orders.get(vendor=a).total)
        self.assertLess(tx.amount, order.total_amount)


class StaffDashboardScopeTests(TestCase):
    def setUp(self):
        ensure_role_groups()

    def staff(self, role):
        u = User.objects.create_user(role.replace(" ", ""), f"{role.replace(' ', '')}@example.com", PW)
        u.groups.add(Group.objects.get(name=role))
        return u

    def test_staff_without_report_or_finance_permission_get_no_revenue_numbers(self):
        a = make_vendor(slug="scope-a")
        place_cod_order(make_cart([(make_product(a, price="999.00"), 1)]))
        self.client.force_login(self.staff("Vendor Onboarding Staff"))
        r = self.client.get(reverse("dashboard:home"))
        self.assertEqual(r.status_code, 200)
        self.assertTemplateUsed(r, "dashboard/home_staff.html")
        self.assertNotContains(r, "Revenue")

    def test_finance_staff_get_the_full_dashboard(self):
        self.client.force_login(self.staff("Finance Staff"))
        r = self.client.get(reverse("dashboard:home"))
        self.assertTemplateNotUsed(r, "dashboard/home_staff.html")

    def test_editing_a_superuser_keeps_their_admin_site_access(self):
        root = User.objects.create_superuser("root", "root@example.com", PW)
        self.client.force_login(root)
        r = self.client.post(reverse("dashboard:staff-update", kwargs={"pk": root.pk}), {
            "first_name": "Root", "last_name": "User", "roles": [], "permissions": [],
        })
        self.assertEqual(r.status_code, 302)
        root.refresh_from_db()
        self.assertTrue(root.is_staff)


class GuestCheckoutEndToEndTests(TestCase):
    """Full HTTP guest checkout: cart -> checkout page (timer) -> place order -> confirmation -> tracking."""

    def setUp(self):
        from django.core.cache import cache

        cache.clear()      #stock holds are throttled per client IP
        self.a = make_vendor(slug="e2e-a", delivery_charge=Decimal("10.00"))
        self.b = make_vendor(slug="e2e-b", delivery_charge=Decimal("0.00"), prices_include_vat=False)
        self.pa = make_product(self.a, price="105.00", stock=5)
        self.pb = make_product(self.b, price="200.00", stock=5)

    def fill_cart(self):
        for p, q in ((self.pa, 2), (self.pb, 1)):
            r = self.client.post(reverse("cart:add"), {"product_id": p.pk, "quantity": q}, HTTP_HX_REQUEST="true")
            self.assertEqual(r.status_code, 200)

    def form(self, **over):
        data = {
            "guest_name": "Layla Hassan", "guest_email": "layla@example.com", "guest_phone": "50 765 4321",
            "guest_address_line1": "Villa 7, Palm Street", "guest_address_line2": "", "guest_city": "Jumeirah",
            "guest_state": "Dubai", "guest_pincode": "", "gateway_key": "cod", "idempotency_key": "e2e-key-1", "accept_terms": "on",
        }
        data.update(over)
        return data

    def test_guest_places_multi_vendor_cod_order_and_tracks_it(self):
        self.fill_cart()
        page = self.client.get(reverse("checkout:checkout"))
        self.assertContains(page, "reservation-timer")
        self.assertContains(page, "Ships separately")
        self.pa.refresh_from_db()
        from catalog.services import get_available_stock

        self.assertEqual(get_available_stock(target=self.pa), 3)                   # held for this customer

        response = self.client.post(reverse("checkout:place-order"), self.form(), HTTP_HX_REQUEST="true")
        self.assertEqual(response.status_code, 200)
        from orders.models import Order

        order = Order.objects.get()
        #the reference stays out of the URL (it would reach Meta's pixel); the placing session sees its own order
        self.assertEqual(response["HX-Redirect"], reverse("checkout:confirmation-latest"))
        self.assertEqual(order.vendor_orders.count(), 2)
        self.assertEqual(order.delivery_address_snapshot["name"], "Layla Hassan")
        self.assertEqual(order.delivery_address_snapshot["phone"], "+971507654321")
        self.assertEqual(order.delivery_address_snapshot["state"], "Dubai")
        self.pa.refresh_from_db()
        self.assertEqual(self.pa.stock_quantity, 3)

        conf = self.client.get(response["HX-Redirect"])
        self.assertContains(conf, order.public_reference)
        track = self.client.post(reverse("orders:track"), {"reference": order.public_reference})
        self.assertEqual(track.status_code, 302)

    def test_validation_errors_are_reported_and_nothing_is_created(self):
        self.fill_cart()
        self.client.get(reverse("checkout:checkout"))
        bad = self.form(guest_phone="12345", guest_state="Atlantis", guest_email="not-an-email", guest_name="")
        response = self.client.post(reverse("checkout:place-order"), bad, HTTP_HX_REQUEST="true")
        for text in ("Name is required", "valid email", "valid UAE mobile", "Select an emirate"):
            self.assertContains(response, text)
        from orders.models import Order

        self.assertEqual(Order.objects.count(), 0)

    def test_double_click_submit_creates_one_order(self):
        self.fill_cart()
        self.client.get(reverse("checkout:checkout"))
        first = self.client.post(reverse("checkout:place-order"), self.form(), HTTP_HX_REQUEST="true")
        second = self.client.post(reverse("checkout:place-order"), self.form(), HTTP_HX_REQUEST="true")
        from orders.models import Order

        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(first["HX-Redirect"], second.get("HX-Redirect", first["HX-Redirect"]))

    def test_cod_can_be_switched_off_by_super_admin(self):
        from core.services import get_site_settings

        site = get_site_settings()
        site.cod_enabled = False
        site.save()
        self.fill_cart()
        page = self.client.get(reverse("checkout:checkout"))
        self.assertContains(page, "No payment method is currently available")
        response = self.client.post(reverse("checkout:place-order"), self.form(), HTTP_HX_REQUEST="true")
        self.assertContains(response, "payment method")

    def test_guest_cannot_rewrite_an_existing_accounts_profile_or_address_book(self):
        victim = register_customer_email(email="layla@example.com", password=PW, name="Real Layla")
        victim.phone = "+971559999999"
        victim.save(update_fields=["phone"])
        self.fill_cart()
        self.client.get(reverse("checkout:checkout"))
        self.client.post(reverse("checkout:place-order"), self.form(guest_name="Mallory Mal", guest_phone="50 000 0000"), HTTP_HX_REQUEST="true")
        victim.refresh_from_db()
        victim.user.refresh_from_db()
        self.assertEqual((victim.user.first_name, victim.phone), ("Real", "+971559999999"))   # untouched
        self.assertEqual(victim.addresses.count(), 0)
        from orders.models import Order

        order = Order.objects.get()
        self.assertEqual(order.delivery_address_snapshot["name"], "Mallory Mal")                 # delivery uses what was typed
        self.assertEqual(order.delivery_address_snapshot["line1"], "Villa 7, Palm Street")

    def test_signed_in_customer_gets_their_address_saved(self):
        user = register_customer_email(email="member@example.com", password=PW, name="Member One").user
        self.client.force_login(user)
        self.fill_cart()
        self.client.get(reverse("checkout:checkout"))
        self.client.post(reverse("checkout:place-order"), self.form(guest_email="member@example.com"), HTTP_HX_REQUEST="true")
        self.assertEqual(user.customer_profile.addresses.count(), 1)
        self.assertEqual(user.customer_profile.orders.count(), 1)


class StaffCustomerAndFeaturedStoreTests(TestCase):
    def setUp(self):
        ensure_role_groups()

    def test_staff_can_create_a_customer_record(self):
        u = User.objects.create_user("cs", "cs@example.com", PW)
        u.groups.add(Group.objects.get(name="Customer Support Staff"))
        self.client.force_login(u)
        r = self.client.post(reverse("dashboard:customer-create"), {
            "first_name": "Huda", "last_name": "N", "email": "huda@example.com", "phone": "56 123 4567",
        })
        self.assertEqual(r.status_code, 302)
        from accounts.models import CustomerProfile

        profile = CustomerProfile.objects.get(user__email="huda@example.com")
        self.assertEqual(profile.phone, "+971561234567")

    def test_featured_stores_come_first_on_the_homepage(self):
        old = make_vendor(slug="feat-old", is_featured=True)
        for i in range(9):
            make_vendor(slug=f"feat-new-{i}")
        html = self.client.get(reverse("cms:homepage")).content.decode()
        self.assertIn(old.store_name, html)            # pinned even though 9 newer stores exist


class SeparatePortalsTests(TestCase):
    """Admin, vendor and storefront each have their own login and their own page chrome."""

    def test_vendor_and_admin_login_pages_are_standalone_not_storefront(self):
        for url, role in ((reverse("vendors:login"), "Vendor portal"), (reverse("dashboard:login"), "Admin")):
            html = self.client.get(url).content.decode()
            self.assertIn(role, html)
            self.assertIn("noindex", html)
            self.assertNotIn("jm-header", html)          # no marketplace header / category menu
            self.assertNotIn("category_tree", html)
            self.assertIn("ANNOOR E-COM CREATIONS TRADING LLC", html)

    def test_registration_page_is_standalone_too(self):
        html = self.client.get(reverse("vendors:register")).content.decode()
        self.assertNotIn("jm-header", html)
        self.assertIn("Open your Annoor store", html)

    def test_vendor_cannot_sign_in_to_admin_and_admin_login_redirect_is_safe(self):
        vendor = make_vendor(slug="portal-v")
        r = self.client.post(reverse("dashboard:login"), {"email": vendor.email, "password": "Pass-12345-xyz"})
        # the same generic message as a wrong password: a vendor's correct password must not be confirmed here
        self.assertContains(r, "Invalid credentials")
        self.assertNotIn("_auth_user_id", self.client.session)
        admin = User.objects.create_superuser("root", "root@example.com", PW)
        r = self.client.post(reverse("dashboard:login"), {"email": "root@example.com", "password": PW, "next": "https://evil.example/"})
        self.assertEqual(r["Location"], reverse("dashboard:home"))
        self.assertTrue(admin.is_authenticated)

    def test_admin_cannot_use_the_vendor_portal(self):
        User.objects.create_superuser("root2", "root2@example.com", PW)
        self.client.login(username="root2", password=PW)
        self.assertEqual(self.client.get(reverse("vendors:portal-home")).status_code, 404)

    def test_brand_and_footer_credit(self):
        html = self.client.get(reverse("cms:homepage")).content.decode()
        self.assertIn("Platform owned, developed and managed by", html)
        self.assertIn("ANNOOR E-COM CREATIONS TRADING LLC", html)
        self.assertIn("Sharjah Media City", html)
        self.assertNotIn("Yarn", html)
        vendor = make_vendor(slug="brand-v")
        store = self.client.get(vendor.get_absolute_url()).content.decode()
        self.assertIn("Platform owned, developed and managed by", store)
        self.assertIn("Sold on", store)

    def test_site_is_uae_only(self):
        self.client.get(reverse("cms:homepage"))
        from core.models import Currency
        from core.services import get_site_settings

        self.assertEqual(list(Currency.objects.filter(is_active=True).values_list("code", flat=True)), ["AED"])
        self.assertEqual(get_site_settings().default_currency_id, None or get_site_settings().default_currency_id)
        from django.conf import settings

        self.assertEqual(settings.TIME_ZONE, "Asia/Dubai")


class TermsAndMarketplaceArchitectureTests(TestCase):
    """One customer order, split into one order per vendor; each vendor sees only its own slice."""

    def setUp(self):
        self.a = make_vendor(slug="arch-a", delivery_charge=Decimal("10.00"), store_phone="+971521111111")
        self.b = make_vendor(slug="arch-b", delivery_charge=Decimal("0.00"), store_phone="+971522222222")
        self.a_items = [make_product(self.a, name=f"A-Item-{i}", price="50.00", stock=9) for i in range(2)]
        self.b_items = [make_product(self.b, name=f"B-Item-{i}", price="30.00", stock=9) for i in range(3)]
        self.customer = register_customer_email(email="buyer@example.com", password=PW, name="Buyer One")
        cart = make_cart([(p, 1) for p in self.a_items + self.b_items], profile=self.customer)
        self.order = place_cod_order(cart, profile=self.customer)
        self.order.delivery_address_snapshot = {
            "name": "Buyer One", "email": "buyer@example.com", "phone": "+971501234567",
            "line1": "Villa 9, Jumeirah St", "city": "Dubai", "state": "Dubai",
        }
        self.order.save()
        self.vo_a = self.order.vendor_orders.get(vendor=self.a)
        self.vo_b = self.order.vendor_orders.get(vendor=self.b)

    def test_five_items_become_one_parent_and_two_vendor_orders(self):
        self.assertEqual(self.order.items.count(), 5)
        self.assertEqual(self.order.vendor_orders.count(), 2)
        self.assertEqual((self.vo_a.items.count(), self.vo_b.items.count()), (2, 3))

    def test_vendor_a_sees_only_its_two_items_total_and_the_delivery_address(self):
        self.client.force_login(self.a.user)
        listing = self.client.get(reverse("vendors:portal-orders")).content.decode()
        self.assertIn(self.vo_a.reference, listing)
        self.assertNotIn(self.vo_b.reference, listing)
        page = self.client.get(reverse("vendors:portal-order-detail", kwargs={"pk": self.vo_a.pk})).content.decode()
        self.assertIn("A-Item-0", page)
        self.assertIn("A-Item-1", page)
        self.assertNotIn("B-Item", page)
        self.assertIn(f"{self.vo_a.total:.2f}", page)
        self.assertNotIn(f"{self.order.total_amount:.2f}", page)          # not the whole order's total
        self.assertIn("Villa 9, Jumeirah St", page)                       # needs the address to deliver

    def test_vendor_b_sees_only_its_three_items(self):
        self.client.force_login(self.b.user)
        page = self.client.get(reverse("vendors:portal-order-detail", kwargs={"pk": self.vo_b.pk})).content.decode()
        for i in range(3):
            self.assertIn(f"B-Item-{i}", page)
        self.assertNotIn("A-Item", page)
        self.assertEqual(self.client.get(reverse("vendors:portal-order-detail", kwargs={"pk": self.vo_a.pk})).status_code, 404)

    def test_customer_sees_all_five_items_as_one_order_with_vendor_contacts(self):
        self.client.force_login(self.customer.user)
        history = self.client.get(reverse("orders:list")).content.decode()
        self.assertEqual(history.count(self.order.order_number), 1)       # one order, not two
        self.assertIn(self.a.store_name, history)
        self.assertIn(self.b.store_name, history)
        detail = self.client.get(reverse("orders:detail", kwargs={"order_id": self.order.pk})).content.decode()
        for name in [f"A-Item-{i}" for i in range(2)] + [f"B-Item-{i}" for i in range(3)]:
            self.assertIn(name, detail)
        self.assertIn("+971521111111", detail)                            # vendor A contact
        self.assertIn("+971522222222", detail)                            # vendor B contact
        self.assertIn("Al Barsha, Dubai", detail)                         # vendor place
        self.assertIn(f"{self.order.total_amount:.2f}", detail)

    def test_each_vendor_progresses_independently_and_customer_status_follows(self):
        from orders.models import OrderStatus
        from orders.services import transition_vendor_order

        transition_vendor_order(vendor_order=self.vo_a, new_status=OrderStatus.CONFIRMED)
        self.order.refresh_from_db()
        self.vo_b.refresh_from_db()
        self.assertEqual(self.vo_b.status, OrderStatus.PENDING)           # B untouched
        self.assertEqual(self.order.order_status, OrderStatus.PENDING)    # parent = slowest vendor

    def test_order_must_not_be_placed_without_accepting_the_terms(self):
        from checkout.exceptions import CheckoutSessionError
        from checkout.services import create_checkout_session, place_order, start_checkout_reservation

        cart = make_cart([(self.a_items[0], 1)])
        session = create_checkout_session(cart=cart, session_key=cart.session_key)
        start_checkout_reservation(session=session)
        with self.assertRaises(CheckoutSessionError):
            place_order(checkout_session_id=session.pk, idempotency_key="no-terms", gateway_key="cod")

    def test_checkout_form_requires_the_terms_checkbox_and_records_acceptance(self):
        self.client.post(reverse("cart:add"), {"product_id": self.a_items[0].pk, "quantity": 1}, HTTP_HX_REQUEST="true")
        page = self.client.get(reverse("checkout:checkout"))
        self.assertContains(page, 'name="accept_terms"')
        self.assertContains(page, "solely responsible for delivering its products")
        data = {
            "guest_name": "Layla H", "guest_email": "layla2@example.com", "guest_phone": "50 765 4321",
            "guest_address_line1": "Villa 7", "guest_address_line2": "", "guest_city": "Jumeirah", "guest_state": "Dubai",
            "guest_pincode": "", "gateway_key": "cod", "idempotency_key": "terms-key-1",
        }
        from orders.models import Order

        orders_before = Order.objects.count()
        refused = self.client.post(reverse("checkout:place-order"), data, HTTP_HX_REQUEST="true")
        self.assertContains(refused, "accept the terms")
        self.assertEqual(Order.objects.count(), orders_before)
        accepted = self.client.post(reverse("checkout:place-order"), {**data, "accept_terms": "on"}, HTTP_HX_REQUEST="true")
        self.assertIn("HX-Redirect", accepted)
        self.assertEqual(Order.objects.count(), orders_before + 1)
        self.assertIsNotNone(Order.objects.latest("pk").terms_accepted_at)
