"""Checkout: per-vendor pricing, stock reservation, atomic order placement, idempotency."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from accounts.services import register_customer_email
from cart.selectors import get_cart_summary
from catalog.exceptions import InsufficientStockError
from catalog.models import ReservationStatus, StockReservation
from catalog.services import (
    expire_stock_reservations,
    get_available_stock,
    reserve_for_checkout,
)
from checkout.services import create_checkout_session, place_order, start_checkout_reservation
from core.models import AuditLog
from finance.models import CommissionEntry
from orders.models import Order, OrderItem, OrderSource, OrderStatus, VendorOrder
from payments.models import PaymentStatus, PaymentTransaction
from vendors.testing import make_cart, make_product, make_vendor, place_cod_order


class PerVendorPricingTests(TestCase):
    def setUp(self):
        # vendor A: prices include VAT, AED 10 delivery
        self.a = make_vendor(slug="vendor-a", prices_include_vat=True, delivery_charge=Decimal("10.00"))
        # vendor B: prices exclude VAT, free delivery
        self.b = make_vendor(slug="vendor-b", prices_include_vat=False, delivery_charge=Decimal("0.00"))
        # vendor C: not VAT registered
        self.c = make_vendor(slug="vendor-c", charges_vat=False, delivery_charge=Decimal("5.00"))

    def test_each_vendor_has_its_own_delivery_and_vat(self):
        pa = make_product(self.a, price="105.00", stock=10)
        pb = make_product(self.b, price="100.00", stock=10)
        pc = make_product(self.c, price="50.00", stock=10)
        cart = make_cart([(pa, 2), (pb, 1), (pc, 2)])
        q = get_cart_summary(cart=cart).quote
        by = {vq.vendor.slug: vq for vq in q.vendors}

        # A: 2 x 105 inclusive -> net 200, vat 10; delivery 10 inclusive -> net 9.52, vat 0.48
        self.assertEqual(by["vendor-a"].items_net, Decimal("200.00"))
        self.assertEqual(by["vendor-a"].items_vat, Decimal("10.00"))
        self.assertEqual(by["vendor-a"].delivery_net + by["vendor-a"].delivery_vat, Decimal("10.00"))
        # B: 100 exclusive -> vat 5, free delivery
        self.assertEqual(by["vendor-b"].items_net, Decimal("100.00"))
        self.assertEqual(by["vendor-b"].items_vat, Decimal("5.00"))
        self.assertEqual(by["vendor-b"].delivery_gross, Decimal("0.00"))
        # C: no VAT at all
        self.assertEqual(by["vendor-c"].items_vat, Decimal("0.00"))
        self.assertEqual(by["vendor-c"].items_net, Decimal("100.00"))
        self.assertEqual(by["vendor-c"].delivery_gross, Decimal("5.00"))

        total = sum((vq.total for vq in q.vendors), Decimal("0"))
        self.assertEqual(q.total, total)
        self.assertEqual(get_cart_summary(cart=cart).grand_total, total)

    def test_delivery_charged_once_per_vendor_not_per_line(self):
        p1 = make_product(self.a, price="10.00")
        p2 = make_product(self.a, price="20.00")
        q = get_cart_summary(cart=make_cart([(p1, 1), (p2, 1)])).quote
        self.assertEqual(len(q.vendors), 1)
        self.assertEqual(q.vendors[0].delivery_gross, Decimal("10.00"))

    def test_vat_rate_is_configurable_by_super_admin(self):
        from core.services import get_site_settings

        site = get_site_settings()
        site.vat_rate_percent = Decimal("0.00")
        site.save()
        q = get_cart_summary(cart=make_cart([(make_product(self.b, price="100.00"), 1)])).quote
        self.assertEqual(q.vendors[0].items_vat, Decimal("0.00"))


class ReservationTests(TestCase):
    def setUp(self):
        self.vendor = make_vendor(slug="res-vendor")
        self.product = make_product(self.vendor, price="50.00", stock=5)

    def _session(self, qty):
        cart = make_cart([(self.product, qty)])
        return create_checkout_session(cart=cart, session_key=cart.session_key), cart

    def test_opening_checkout_holds_stock_for_the_configured_minutes(self):
        session, _ = self._session(3)
        result = start_checkout_reservation(session=session)
        self.assertTrue(result.ok)
        remaining = result.expires_at - timezone.now()
        self.assertTrue(timedelta(minutes=14) < remaining <= timedelta(minutes=15))
        self.assertEqual(get_available_stock(target=self.product), 2)

    def test_reserved_stock_is_not_available_to_other_customers(self):
        s1, _ = self._session(4)
        self.assertTrue(start_checkout_reservation(session=s1).ok)
        s2, _ = self._session(3)  # only 1 left for them
        result = start_checkout_reservation(session=s2)
        self.assertFalse(result.ok)
        self.assertEqual(result.shortages[0][1:], (3, 1))
        self.assertEqual(StockReservation.objects.filter(checkout_session=s2).count(), 0)  # all-or-nothing

    def test_expired_reservation_releases_stock_automatically(self):
        session, _ = self._session(5)
        start_checkout_reservation(session=session)
        self.assertEqual(get_available_stock(target=self.product), 0)
        StockReservation.objects.filter(checkout_session=session).update(expires_at=timezone.now() - timedelta(seconds=1))
        # available immediately, even before the periodic task runs
        self.assertEqual(get_available_stock(target=self.product), 5)
        self.assertEqual(expire_stock_reservations(), 1)
        self.assertEqual(StockReservation.objects.get(checkout_session=session).status, ReservationStatus.EXPIRED)

    def test_reopening_checkout_does_not_extend_the_timer(self):
        session, _ = self._session(2)
        first = start_checkout_reservation(session=session)
        StockReservation.objects.filter(checkout_session=session).update(expires_at=first.expires_at - timedelta(minutes=10))
        second = start_checkout_reservation(session=session)
        self.assertLess(second.expires_at, first.expires_at)

    def test_changing_the_cart_replaces_the_hold(self):
        session, cart = self._session(2)
        start_checkout_reservation(session=session)
        cart.items.update(quantity=4)
        start_checkout_reservation(session=session)
        self.assertEqual(get_available_stock(target=self.product), 1)
        active = StockReservation.objects.filter(checkout_session=session, status=ReservationStatus.RESERVED)
        self.assertEqual(active.count(), 1)
        self.assertEqual(active.first().quantity, 4)

    def test_custom_reservation_minutes_from_site_settings(self):
        from core.services import get_site_settings

        site = get_site_settings()
        site.reservation_minutes = 30
        site.save()
        session, _ = self._session(1)
        result = start_checkout_reservation(session=session)
        self.assertTrue(timedelta(minutes=29) < result.expires_at - timezone.now() <= timedelta(minutes=30))


class PlaceOrderTests(TestCase):
    def setUp(self):
        self.a = make_vendor(slug="po-a", delivery_charge=Decimal("10.00"))
        self.b = make_vendor(slug="po-b", delivery_charge=Decimal("0.00"), prices_include_vat=False)
        self.pa = make_product(self.a, price="105.00", stock=10)
        self.pb = make_product(self.b, price="200.00", stock=10)

    def test_multi_vendor_cart_creates_one_parent_and_one_order_per_vendor(self):
        order = place_cod_order(make_cart([(self.pa, 2), (self.pb, 1)]))
        self.assertEqual(order.order_status, OrderStatus.PENDING)
        self.assertEqual(order.vendor_orders.count(), 2)
        self.assertEqual({vo.vendor_id for vo in order.vendor_orders.all()}, {self.a.pk, self.b.pk})
        for vo in order.vendor_orders.all():
            self.assertEqual(vo.status, OrderStatus.PENDING)
            self.assertTrue(vo.items.exists())
        # parent totals are the sum of the vendor orders, to the fils
        self.assertEqual(order.total_amount, sum((vo.total for vo in order.vendor_orders.all()), Decimal("0")))
        self.assertEqual(order.vat_total, sum((vo.vat_amount for vo in order.vendor_orders.all()), Decimal("0")))

    def test_stock_is_deducted_exactly_once_and_reservation_committed(self):
        order = place_cod_order(make_cart([(self.pa, 3)]))
        self.pa.refresh_from_db()
        self.assertEqual(self.pa.stock_quantity, 7)
        res = StockReservation.objects.get(order=order)
        self.assertEqual(res.status, ReservationStatus.COMMITTED)
        self.assertEqual(get_available_stock(target=self.pa), 7)

    def test_cod_payment_record_is_pending(self):
        order = place_cod_order(make_cart([(self.pa, 1)]))
        tx = PaymentTransaction.objects.get(order=order)
        self.assertEqual((tx.gateway_key, tx.status, tx.amount), ("cod", PaymentStatus.PENDING, order.total_amount))

    def test_order_has_unguessable_public_reference_and_source(self):
        order = place_cod_order(make_cart([(self.pa, 1)]))
        self.assertRegex(order.public_reference, r"^YG-[A-Z2-9]{10}$")
        self.assertEqual(order.source, OrderSource.MARKETPLACE)

    def test_commission_entries_are_created_pending_and_snapshot_the_rule(self):
        order = place_cod_order(make_cart([(self.pa, 2)]))
        entry = CommissionEntry.objects.get(vendor_order__order=order)
        self.assertEqual(entry.status, "pending")
        self.assertEqual(entry.commission_type, "percent")
        self.assertEqual(entry.rate, Decimal("10.0000"))
        self.assertEqual(entry.order_item.line_net, Decimal("200.00"))
        self.assertEqual(entry.amount, Decimal("20.00"))

    def test_double_submit_with_same_key_returns_same_order_and_deducts_once(self):
        cart = make_cart([(self.pa, 2)])
        session = create_checkout_session(cart=cart, session_key=cart.session_key)
        start_checkout_reservation(session=session)
        kwargs = dict(checkout_session_id=session.pk, idempotency_key="dup-1", gateway_key="cod", customer_profile=None, is_guest_checkout=True)
        with patch("checkout.services._after_order_placed"):
            first = place_order(terms_accepted=True, **kwargs)
            second = place_order(terms_accepted=True, **kwargs)
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(Order.objects.count(), 1)
        self.pa.refresh_from_db()
        self.assertEqual(self.pa.stock_quantity, 8)

    def test_second_attempt_with_a_new_key_for_the_same_session_does_not_duplicate(self):
        cart = make_cart([(self.pa, 1)])
        session = create_checkout_session(cart=cart, session_key=cart.session_key)
        start_checkout_reservation(session=session)
        with patch("checkout.services._after_order_placed"):
            first = place_order(terms_accepted=True, checkout_session_id=session.pk, idempotency_key="k1", gateway_key="cod")
            second = place_order(terms_accepted=True, checkout_session_id=session.pk, idempotency_key="k2", gateway_key="cod")
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(Order.objects.count(), 1)

    def test_cannot_oversell_when_stock_changed_after_reservation(self):
        cart = make_cart([(self.pa, 5)])
        session = create_checkout_session(cart=cart, session_key=cart.session_key)
        start_checkout_reservation(session=session)
        # stock disappears (vendor edit / other channel) before the customer submits
        type(self.pa).objects.filter(pk=self.pa.pk).update(stock_quantity=2)
        with patch("checkout.services._after_order_placed"):
            with self.assertRaises(InsufficientStockError):
                place_order(terms_accepted=True, checkout_session_id=session.pk, idempotency_key="over-1", gateway_key="cod")
        self.pa.refresh_from_db()
        self.assertEqual(self.pa.stock_quantity, 2)       # untouched, never negative
        self.assertEqual(Order.objects.count(), 0)          # whole order rolled back
        self.assertEqual(VendorOrder.objects.count(), 0)
        self.assertEqual(CommissionEntry.objects.count(), 0)

    def test_another_customers_reservation_blocks_checkout_of_the_same_stock(self):
        p = make_product(self.a, price="10.00", stock=3)
        first = make_cart([(p, 3)])
        s1 = create_checkout_session(cart=first, session_key=first.session_key)
        self.assertTrue(start_checkout_reservation(session=s1).ok)
        second = make_cart([(p, 1)])
        s2 = create_checkout_session(cart=second, session_key=second.session_key)
        with patch("checkout.services._after_order_placed"):
            with self.assertRaises(InsufficientStockError):
                place_order(terms_accepted=True, checkout_session_id=s2.pk, idempotency_key="blocked-1", gateway_key="cod")
        # the holder can still complete
        with patch("checkout.services._after_order_placed"):
            order = place_order(terms_accepted=True, checkout_session_id=s1.pk, idempotency_key="holder-1", gateway_key="cod")
        p.refresh_from_db()
        self.assertEqual(p.stock_quantity, 0)
        self.assertEqual(order.vendor_orders.count(), 1)

    def test_expired_hold_can_still_order_when_stock_is_free(self):
        cart = make_cart([(self.pa, 2)])
        session = create_checkout_session(cart=cart, session_key=cart.session_key)
        start_checkout_reservation(session=session)
        StockReservation.objects.filter(checkout_session=session).update(expires_at=timezone.now() - timedelta(minutes=1))
        with patch("checkout.services._after_order_placed"):
            order = place_order(terms_accepted=True, checkout_session_id=session.pk, idempotency_key="late-1", gateway_key="cod")
        self.pa.refresh_from_db()
        self.assertEqual(self.pa.stock_quantity, 8)
        self.assertEqual(order.order_status, OrderStatus.PENDING)

    def test_suspended_vendor_cannot_receive_new_orders(self):
        from vendors.services import suspend_vendor

        cart = make_cart([(self.pa, 1)])
        session = create_checkout_session(cart=cart, session_key=cart.session_key)
        suspend_vendor(vendor=self.a, actor=None, reason="test")
        with self.assertRaises(Exception):
            place_order(terms_accepted=True, checkout_session_id=session.pk, idempotency_key="susp-1", gateway_key="cod")
        self.assertEqual(Order.objects.count(), 0)

    def test_cart_is_emptied_after_order(self):
        cart = make_cart([(self.pa, 1)])
        place_cod_order(cart)
        self.assertEqual(cart.items.count(), 0)

    def test_placing_an_order_is_audited(self):
        place_cod_order(make_cart([(self.pa, 1)]))
        self.assertTrue(AuditLog.objects.filter(category="order", action="order.placed").exists())
        self.assertTrue(AuditLog.objects.filter(category="financial", action="payment.created").exists())
        self.assertTrue(AuditLog.objects.filter(category="financial", action="commission.pending").exists())


class StockNeverNegativeTests(TestCase):
    def test_sequential_buyers_race_for_the_last_unit(self):
        vendor = make_vendor(slug="race-vendor")
        product = make_product(vendor, price="10.00", stock=1)
        winners, losers = 0, 0
        for _ in range(5):
            cart = make_cart([(product, 1)])
            session = create_checkout_session(cart=cart, session_key=cart.session_key)
            try:
                start_checkout_reservation(session=session)
                with patch("checkout.services._after_order_placed"):
                    place_order(terms_accepted=True, checkout_session_id=session.pk, idempotency_key=f"race-{session.pk}", gateway_key="cod")
                winners += 1
            except InsufficientStockError:
                losers += 1
        product.refresh_from_db()
        self.assertEqual((winners, losers, product.stock_quantity), (1, 4, 0))
