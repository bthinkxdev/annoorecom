"""Vendor-funded coupons: validation, discount maths, commission, limits, isolation."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.services import login_or_create_customer_by_email
from cart.selectors import get_cart_summary
from checkout.exceptions import CheckoutSessionError
from coupons.models import Coupon, CouponRedemption
from coupons.services import CouponError, apply_coupon_to_cart
from finance.models import CommissionEntry
from vendors.testing import make_cart, make_product, make_vendor, place_cod_order

D = Decimal


def make_coupon(vendor, code="SAVE10", **kw):
    defaults = dict(vendor=vendor, code=code, discount_type="percent", value=D("10"), per_customer_limit=None)
    defaults.update(kw)
    return Coupon.objects.create(**defaults)


class CouponMathTests(TestCase):
    def setUp(self):
        self.a = make_vendor(slug="coupon-a", charges_vat=True, prices_include_vat=True, delivery_charge=D("15.00"))
        self.b = make_vendor(slug="coupon-b", charges_vat=True, prices_include_vat=True, delivery_charge=D("0"))
        self.pa = make_product(self.a, price="105.00")
        self.pb = make_product(self.b, price="52.50")

    def test_percent_coupon_discounts_only_that_vendors_items_and_never_delivery(self):
        make_coupon(self.a)
        cart = make_cart([(self.pa, 1), (self.pb, 2)])
        cart.coupon_code = "save10"          # customers type it in any case
        cart.save()
        order = place_cod_order(cart)

        va = order.vendor_orders.get(vendor=self.a)
        vb = order.vendor_orders.get(vendor=self.b)
        self.assertEqual(va.discount_total, D("10.50"))          # 10% of the VAT-inclusive 105.00
        self.assertEqual(vb.discount_total, D("0.00"))
        item = va.items.get()
        self.assertEqual(item.line_total, D("94.50"))            # gross after discount
        self.assertEqual(item.line_net + item.vat_amount, item.line_total)
        self.assertEqual(item.unit_price, D("105.00"))           # the shelf price is kept
        self.assertEqual(item.discount_amount, D("10.50"))
        # delivery is untouched and the stored parts still add up exactly (DB constraints enforce it too)
        self.assertEqual(va.delivery_gross, D("15.00"))      # the vendor charge, VAT-inclusive, never discounted
        self.assertEqual(va.total, va.items_net + va.items_vat + va.delivery_net + va.delivery_vat)
        self.assertEqual(order.discount_total, D("10.50"))
        self.assertEqual(order.total_amount, order.subtotal + order.delivery_charge + order.vat_total)
        self.assertEqual(order.coupon_code, "SAVE10")

    def test_commission_is_taken_on_the_discounted_amount(self):
        make_coupon(self.a, value=D("20"))
        cart = make_cart([(self.pa, 1)])
        cart.coupon_code = "SAVE10"
        cart.save()
        order = place_cod_order(cart)
        item = order.items.get()
        entry = CommissionEntry.objects.get(order_item=item)
        # default global commission is 10% of the item's net after the discount
        self.assertEqual(entry.amount, (item.line_net * D("0.10")).quantize(D("0.01")))
        self.assertLess(item.line_net, D("100.00"))

    def test_fixed_coupon_is_capped_at_the_vendors_items(self):
        make_coupon(self.b, code="BIG", discount_type="fixed", value=D("500"))
        cart = make_cart([(self.pb, 1)])
        cart.coupon_code = "BIG"
        cart.save()
        order = place_cod_order(cart)
        self.assertEqual(order.discount_total, D("52.50"))
        self.assertEqual(order.total_amount, D("0.00") + order.delivery_charge + order.vat_total)

    def test_percent_cap(self):
        make_coupon(self.a, code="CAPPED", value=D("50"), max_discount_amount=D("20"))
        cart = make_cart([(self.pa, 1)])
        cart.coupon_code = "CAPPED"
        cart.save()
        self.assertEqual(get_cart_summary(cart=cart).coupon.discount, D("20.00"))

    def test_redemption_is_recorded_and_counted(self):
        coupon = make_coupon(self.a)
        cart = make_cart([(self.pa, 1)])
        cart.coupon_code = "SAVE10"
        cart.save()
        order = place_cod_order(cart)
        coupon.refresh_from_db()
        self.assertEqual(coupon.times_used, 1)
        self.assertEqual(CouponRedemption.objects.get(order=order).amount, D("10.50"))
        cart.refresh_from_db()
        self.assertEqual(cart.coupon_code, "")


class MarketplaceCouponSplitTests(TestCase):
    """A marketplace coupon is shared between the vendor orders, so each one asks for the right cash."""

    def setUp(self):
        self.a = make_vendor(slug="split-a", charges_vat=False, delivery_charge=D("15.00"))
        self.b = make_vendor(slug="split-b", charges_vat=False, delivery_charge=D("0"))
        self.pa = make_product(self.a, price="100.00")
        self.pb = make_product(self.b, price="50.00")
        make_coupon(None, code="MKT30", discount_type="fixed", value=D("30"))
        self.cart = make_cart([(self.pa, 1), (self.pb, 1)])
        self.cart.coupon_code = "MKT30"
        self.cart.save()

    def place(self):
        order = place_cod_order(self.cart)
        return order, order.vendor_orders.get(vendor=self.a), order.vendor_orders.get(vendor=self.b)

    def test_split_is_proportional_to_items_and_adds_up_to_the_order_total(self):
        quoted = get_cart_summary(cart=self.cart).grand_total
        order, va, vb = self.place()
        self.assertEqual((va.platform_discount, vb.platform_discount), (D("20.00"), D("10.00")))
        self.assertEqual((va.amount_due, vb.amount_due), (D("95.00"), D("40.00")))   # delivery is never discounted
        self.assertEqual(order.total_amount, va.amount_due + vb.amount_due)
        self.assertEqual(order.total_amount, quoted)
        self.assertEqual(order.payment_transactions.get().amount, D("135.00"))

    def test_shares_add_up_to_the_fils_when_the_split_does_not_divide_evenly(self):
        Coupon.objects.filter(code="MKT30").update(value=D("10"))
        products = [make_product(make_vendor(slug=f"third-{i}", charges_vat=False, delivery_charge=D("0")), price="10.00") for i in range(3)]
        cart = make_cart([(p, 1) for p in products])
        cart.coupon_code = "MKT30"
        cart.save()
        order = place_cod_order(cart)
        shares = sorted(vo.platform_discount for vo in order.vendor_orders.all())
        self.assertEqual(shares, [D("3.33"), D("3.33"), D("3.34")])
        self.assertEqual(order.total_amount, D("20.00"))

    def test_cancelling_one_vendor_order_keeps_the_other_vendors_discount(self):
        from orders.models import OrderStatus
        from orders.services import transition_vendor_order

        order, va, vb = self.place()
        transition_vendor_order(vendor_order=vb, new_status=OrderStatus.CANCELLED)
        self.assertEqual(order.payment_transactions.get().amount, va.amount_due)

    def test_the_vendor_is_paid_in_full_because_the_marketplace_funds_the_coupon(self):
        from finance.models import LedgerEntry
        from orders.models import OrderStatus
        from orders.services import transition_vendor_order

        order, va, vb = self.place()
        commission = CommissionEntry.objects.get(vendor_order=va).amount
        self.assertEqual(commission, D("10.00"))
        transition_vendor_order(vendor_order=va, new_status=OrderStatus.DELIVERED, force=True)
        self.assertEqual(LedgerEntry.objects.get(vendor_order=va, entry_type="sale").amount, D("115.00"))

    def test_the_vendor_is_told_the_discounted_amount_to_collect(self):
        order, va, vb = self.place()
        self.client.force_login(self.a.user)
        page = self.client.get(reverse("vendors:portal-order-detail", kwargs={"pk": va.pk}))
        self.assertContains(page, "collect AED 95.00")
        self.assertNotContains(page, "collect AED 115.00")

    def test_a_vendor_coupon_has_no_marketplace_share(self):
        make_coupon(self.a, code="OWN10")
        self.cart.coupon_code = "OWN10"
        self.cart.save()
        order, va, vb = self.place()
        self.assertEqual((va.platform_discount, vb.platform_discount), (D("0.00"), D("0.00")))


class CouponRuleTests(TestCase):
    def setUp(self):
        self.a = make_vendor(slug="rule-a")
        self.b = make_vendor(slug="rule-b")
        self.pa = make_product(self.a, price="100.00")
        self.pb = make_product(self.b, price="100.00")

    def _apply(self, code, items=None):
        cart = make_cart(items or [(self.pa, 1)])
        return cart, lambda: apply_coupon_to_cart(cart=cart, code=code)

    def test_unknown_inactive_expired_and_future_codes_are_rejected(self):
        make_coupon(self.a, code="OFF", is_active=False)
        make_coupon(self.a, code="OLD", ends_at=timezone.now() - timedelta(days=1))
        make_coupon(self.a, code="SOON", starts_at=timezone.now() + timedelta(days=1))
        for code, text in (("NOPE", "not valid"), ("OFF", "not valid"), ("OLD", "expired"), ("SOON", "not active yet")):
            _, apply = self._apply(code)
            with self.assertRaisesMessage(CouponError, text):
                apply()

    def test_coupon_needs_that_vendors_items_in_the_cart(self):
        make_coupon(self.a, code="ONLYA")
        _, apply = self._apply("ONLYA", [(self.pb, 1)])
        with self.assertRaisesMessage(CouponError, "only valid for items from"):
            apply()

    def test_minimum_spend_counts_only_that_vendors_items(self):
        make_coupon(self.a, code="MIN150", min_order_amount=D("150"))
        _, apply = self._apply("MIN150", [(self.pa, 1), (self.pb, 5)])   # plenty from vendor B, only 100 from A
        with self.assertRaisesMessage(CouponError, "Spend at least"):
            apply()

    def test_suspended_vendor_coupon_is_not_valid(self):
        make_coupon(self.a, code="SUSP")
        self.a.status = "suspended"
        self.a.save()
        _, apply = self._apply("SUSP")
        with self.assertRaises(CouponError):
            apply()

    def test_total_usage_limit_blocks_the_second_order(self):
        make_coupon(self.a, code="ONCE", usage_limit=1)
        first = make_cart([(self.pa, 1)])
        first.coupon_code = "ONCE"
        first.save()
        place_cod_order(first)
        second = make_cart([(self.pa, 1)])
        second.coupon_code = "ONCE"
        second.save()
        summary = get_cart_summary(cart=second)
        self.assertIn("fully redeemed", summary.coupon_error)
        self.assertEqual(summary.discount_total, D("0.00"))
        with self.assertRaisesMessage(CheckoutSessionError, "fully redeemed"):
            place_cod_order(second)

    def test_per_customer_limit(self):
        make_coupon(self.a, code="ME1", per_customer_limit=1)
        profile = login_or_create_customer_by_email(email="shopper@example.com", name="Shopper")
        first = make_cart([(self.pa, 1)], profile=profile)
        first.coupon_code = "ME1"
        first.save()
        place_cod_order(first, profile=profile)
        again = make_cart([(self.pa, 1)], profile=profile)
        again.coupon_code = "ME1"
        again.save()
        self.assertIn("already used", get_cart_summary(cart=again).coupon_error)

    def test_coupon_that_stops_being_valid_blocks_order_instead_of_silently_charging_more(self):
        coupon = make_coupon(self.a, code="LATE")
        cart = make_cart([(self.pa, 1)])
        apply_coupon_to_cart(cart=cart, code="LATE")
        coupon.is_active = False
        coupon.save()
        with self.assertRaisesMessage(CheckoutSessionError, "Remove the coupon"):
            place_cod_order(cart)


class CouponViewTests(TestCase):
    def setUp(self):
        cache.clear()
        self.vendor = make_vendor(slug="view-v")
        self.product = make_product(self.vendor, price="100.00")
        make_coupon(self.vendor, code="VIEW10")
        session = self.client.session
        session.save()
        self.cart = make_cart([(self.product, 1)], session_key=session.session_key)

    def test_apply_and_remove_on_the_cart(self):
        self.client.post(reverse("checkout:coupon-apply"), {"code": "view10", "next": "cart"})
        self.cart.refresh_from_db()
        self.assertEqual(self.cart.coupon_code, "VIEW10")
        page = self.client.get(reverse("cart:page")).content.decode()
        self.assertIn("Coupon discount", page)
        self.client.post(reverse("checkout:coupon-remove"), {"next": "cart"})
        self.cart.refresh_from_db()
        self.assertEqual(self.cart.coupon_code, "")

    def test_bad_code_is_not_stored(self):
        r = self.client.post(reverse("checkout:coupon-apply"), {"code": "WRONG", "next": "cart"}, follow=True)
        self.cart.refresh_from_db()
        self.assertEqual(self.cart.coupon_code, "")
        self.assertContains(r, "not valid")

    @override_settings(COUPON_ATTEMPT_LIMIT=2)
    def test_guessing_codes_is_throttled(self):
        for _ in range(3):
            r = self.client.post(reverse("checkout:coupon-apply"), {"code": "GUESS", "next": "cart"}, follow=True)
        self.assertContains(r, "Too many attempts")

    def test_next_is_not_an_open_redirect(self):
        r = self.client.post(reverse("checkout:coupon-apply"), {"code": "VIEW10", "next": "https://evil.example/"})
        self.assertEqual(r["Location"], reverse("checkout:checkout"))


class VendorPortalCouponTests(TestCase):
    def setUp(self):
        self.a = make_vendor(slug="portal-a")
        self.b = make_vendor(slug="portal-b")
        self.coupon_b = make_coupon(self.b, code="BONLY")

    def _login(self, vendor):
        self.client.login(username=vendor.user.username, password="Pass-12345-xyz")

    def test_vendor_creates_a_coupon_and_it_is_theirs(self):
        self._login(self.a)
        r = self.client.post(reverse("coupons:portal-create"), {
            "code": "eid20", "discount_type": "percent", "value": "20", "min_order_amount": "0", "per_customer_limit": "1", "is_active": "on",
        })
        self.assertEqual(r.status_code, 302)
        coupon = Coupon.objects.get(code="EID20")
        self.assertEqual(coupon.vendor, self.a)

    def test_vendor_cannot_see_or_edit_another_vendors_coupon(self):
        self._login(self.a)
        self.assertNotContains(self.client.get(reverse("coupons:portal-list")), "BONLY")
        self.assertEqual(self.client.get(reverse("coupons:portal-update", args=[self.coupon_b.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("coupons:portal-toggle", args=[self.coupon_b.pk])).status_code, 404)
        self.coupon_b.refresh_from_db()
        self.assertTrue(self.coupon_b.is_active)

    def test_duplicate_codes_and_percent_over_100_are_rejected(self):
        self._login(self.a)
        r = self.client.post(reverse("coupons:portal-create"), {"code": "BONLY", "discount_type": "percent", "value": "10", "min_order_amount": "0"})
        self.assertContains(r, "already taken")
        r = self.client.post(reverse("coupons:portal-create"), {"code": "TOOMUCH", "discount_type": "percent", "value": "150", "min_order_amount": "0"})
        self.assertContains(r, "more than 100")

    def test_anonymous_users_are_sent_to_login(self):
        r = self.client.get(reverse("coupons:portal-list"))
        self.assertEqual(r.status_code, 302)
        self.assertIn(reverse("vendors:login"), r["Location"])


class CartMergeTests(TestCase):
    def test_guest_coupon_survives_merge_into_an_existing_account_cart(self):
        from cart.services import merge_carts

        vendor = make_vendor(slug="merge-v")
        product = make_product(vendor, price="100.00")
        make_coupon(vendor, code="MERGE5")
        profile = login_or_create_customer_by_email(email="merge@example.com", name="Merge")
        user_cart = make_cart([(product, 1)], profile=profile)
        guest = make_cart([(product, 1)])
        guest.coupon_code = "MERGE5"
        guest.save()
        merge_carts(guest_cart=guest, user_profile=profile)
        user_cart.refresh_from_db()
        self.assertEqual(user_cart.coupon_code, "MERGE5")
