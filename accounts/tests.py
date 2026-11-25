"""Account area: saved addresses, settings, order pages and per-customer isolation."""

from __future__ import annotations

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import Address
from accounts.services import create_address, register_customer_email
from marketing.models import NewsletterSubscriber
from vendors.testing import make_cart, make_product, make_vendor, place_cod_order

User = get_user_model()
PW = "Str0ng-Passw0rd-2026"

ADDRESS = {
    "label": "Home",
    "line1": "Villa 12, Street 4",
    "line2": "",
    "city": "Al Barsha",
    "state": "Dubai",
    "pincode": "",
}


def make_customer(email: str):
    return register_customer_email(email=email, password=PW, name="Test Customer")


class AddressBookTests(TestCase):
    def setUp(self):
        self.alice = make_customer("alice@example.com")
        self.bob = make_customer("bob@example.com")
        self.client.force_login(self.alice.user)

    def test_create_first_address_becomes_default(self):
        response = self.client.post(reverse("accounts:address-create"), ADDRESS)
        self.assertRedirects(response, reverse("accounts:addresses"))
        address = Address.objects.get(customer_profile=self.alice)
        self.assertTrue(address.is_default)
        self.alice.refresh_from_db()
        self.assertEqual(self.alice.default_address_id, address.pk)

    def test_emirate_is_restricted_to_uae_list(self):
        response = self.client.post(reverse("accounts:address-create"), {**ADDRESS, "state": "Texas"})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(Address.objects.filter(customer_profile=self.alice).exists())

    def test_edit_and_make_default_and_delete(self):
        first = create_address(customer_profile=self.alice, is_default=True, **ADDRESS)
        second = create_address(customer_profile=self.alice, **{**ADDRESS, "label": "Office"})
        self.client.post(reverse("accounts:address-edit", kwargs={"address_id": second.pk}), {**ADDRESS, "label": "Work", "city": "Deira"})
        second.refresh_from_db()
        self.assertEqual((second.label, second.city), ("Work", "Deira"))

        self.client.post(reverse("accounts:address-set-default", kwargs={"address_id": second.pk}))
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertFalse(first.is_default)
        self.assertTrue(second.is_default)

        self.client.post(reverse("accounts:address-delete", kwargs={"address_id": second.pk}))
        self.assertFalse(Address.objects.filter(pk=second.pk).exists())
        self.alice.refresh_from_db()
        self.assertIsNone(self.alice.default_address_id)

    def test_list_shows_only_own_addresses(self):
        create_address(customer_profile=self.alice, **{**ADDRESS, "line1": "Alice Tower"})
        create_address(customer_profile=self.bob, **{**ADDRESS, "line1": "Bob Heights"})
        response = self.client.get(reverse("accounts:addresses"))
        self.assertContains(response, "Alice Tower")
        self.assertNotContains(response, "Bob Heights")

    def test_cannot_touch_another_customers_address(self):
        bobs = create_address(customer_profile=self.bob, is_default=True, **ADDRESS)
        kw = {"address_id": bobs.pk}
        self.assertEqual(self.client.get(reverse("accounts:address-edit", kwargs=kw)).status_code, 404)
        self.assertEqual(self.client.post(reverse("accounts:address-edit", kwargs=kw), {**ADDRESS, "line1": "Hijacked"}).status_code, 404)
        self.assertEqual(self.client.post(reverse("accounts:address-delete", kwargs=kw)).status_code, 404)
        self.assertEqual(self.client.post(reverse("accounts:address-set-default", kwargs=kw)).status_code, 404)
        bobs.refresh_from_db()
        self.assertEqual(bobs.line1, ADDRESS["line1"])
        self.assertTrue(bobs.is_default)

    def test_mutations_require_post(self):
        mine = create_address(customer_profile=self.alice, **ADDRESS)
        self.assertEqual(self.client.get(reverse("accounts:address-delete", kwargs={"address_id": mine.pk})).status_code, 405)

    def test_anonymous_is_sent_to_login(self):
        self.client.logout()
        response = self.client.get(reverse("accounts:addresses"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response["Location"])


class AccountSettingsTests(TestCase):
    def setUp(self):
        self.profile = make_customer("settings@example.com")
        self.client.force_login(self.profile.user)

    def test_page_renders_with_reset_password_link(self):
        response = self.client.get(reverse("accounts:settings"))
        self.assertContains(response, reverse("accounts:forgot-password"))

    def test_language_saved_and_cookie_set(self):
        response = self.client.post(reverse("accounts:settings"), {"preferred_language": "ar"})
        self.assertRedirects(response, reverse("accounts:settings"), fetch_redirect_response=False)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.preferred_language, "ar")
        self.assertEqual(response.cookies[settings.LANGUAGE_COOKIE_NAME].value, "ar")

    def test_unsupported_language_rejected(self):
        response = self.client.post(reverse("accounts:settings"), {"preferred_language": "fr"})
        self.assertEqual(response.status_code, 200)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.preferred_language, settings.LANGUAGE_CODE)

    def test_newsletter_opt_in_and_out(self):
        self.client.post(reverse("accounts:settings"), {"preferred_language": "en", "newsletter": "on"})
        self.assertTrue(NewsletterSubscriber.objects.get(email="settings@example.com").is_active)
        self.client.post(reverse("accounts:settings"), {"preferred_language": "en"})
        self.assertFalse(NewsletterSubscriber.objects.get(email="settings@example.com").is_active)


class CustomerOrderPageTests(TestCase):
    def setUp(self):
        self.alice = make_customer("alice-orders@example.com")
        self.bob = make_customer("bob-orders@example.com")
        self.va = make_vendor(slug="acct-vendor-a")
        self.vb = make_vendor(slug="acct-vendor-b")
        pa = make_product(self.va, name="Alpha Widget")
        pb = make_product(self.vb, name="Beta Gadget")
        self.alice_order = place_cod_order(make_cart([(pa, 1), (pb, 2)], profile=self.alice), profile=self.alice)
        bob_product = make_product(self.va, name="Bobs Secret Item")
        self.bob_order = place_cod_order(make_cart([(bob_product, 1)], profile=self.bob), profile=self.bob)
        self.client.force_login(self.alice.user)

    def test_detail_shows_one_section_per_vendor_with_contact(self):
        response = self.client.get(reverse("orders:detail", kwargs={"order_id": self.alice_order.pk}))
        self.assertEqual(response.status_code, 200)
        for vendor, product in ((self.va, "Alpha Widget"), (self.vb, "Beta Gadget")):
            self.assertContains(response, vendor.store_name)
            self.assertContains(response, product)
        self.assertContains(response, "tel:+971501234567")
        self.assertEqual(response.content.decode().count('class="an-panel an-vendor"'), 2)

    def test_cannot_open_another_customers_order(self):
        for name in ("orders:detail", "orders:tracking"):
            response = self.client.get(reverse(name, kwargs={"order_id": self.bob_order.pk}))
            self.assertEqual(response.status_code, 404, name)

    def test_list_shows_only_own_orders(self):
        response = self.client.get(reverse("orders:list"))
        self.assertContains(response, self.alice_order.order_number)
        self.assertNotContains(response, self.bob_order.order_number)

    def test_tracking_has_a_timeline_per_vendor_order(self):
        response = self.client.get(reverse("orders:tracking", kwargs={"order_id": self.alice_order.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content.decode().count('class="an-panel an-vendor"'), 2)

    def test_empty_states(self):
        carol = make_customer("carol@example.com")
        self.client.force_login(carol.user)
        self.assertContains(self.client.get(reverse("orders:list")), "No orders yet")
        self.assertContains(self.client.get(reverse("accounts:addresses")), "No saved addresses")
        self.assertContains(self.client.get(reverse("accounts:wishlist")), "Your wishlist is empty")
        self.assertContains(self.client.get(reverse("notifications:list")), "No notifications yet")

    def test_account_shell_links_present(self):
        response = self.client.get(reverse("accounts:dashboard"))
        for name in ("orders:list", "accounts:wishlist", "accounts:addresses", "notifications:list", "accounts:edit-profile", "accounts:settings"):
            self.assertContains(response, f'href="{reverse(name)}"')

    def test_guest_tracking_page_lists_vendor_sections(self):
        self.client.logout()
        response = self.client.get(reverse("orders:track-result", kwargs={"reference": self.alice_order.public_reference}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.va.store_name)
        self.assertContains(response, self.vb.store_name)
