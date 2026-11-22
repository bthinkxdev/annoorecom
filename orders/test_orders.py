"""Order lifecycle: derived parent status, vendor-order transitions, cancellation, COD delivery."""

from __future__ import annotations

from decimal import Decimal

from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from core.models import AuditLog
from finance.models import CommissionEntry, LedgerEntry
from finance.services import get_outstanding_balance
from orders.exceptions import InvalidOrderStatusTransitionError
from orders.models import OrderStatus
from orders.services import derive_parent_status, transition_order_status, transition_vendor_order
from payments.models import PaymentStatus
from vendors.testing import make_cart, make_product, make_vendor, place_cod_order

S = OrderStatus


class DeriveParentStatusTests(SimpleTestCase):
    def test_all_same_status(self):
        self.assertEqual(derive_parent_status([S.PENDING, S.PENDING]), S.PENDING)
        self.assertEqual(derive_parent_status([S.DELIVERED, S.DELIVERED]), S.DELIVERED)

    def test_all_cancelled(self):
        self.assertEqual(derive_parent_status([S.CANCELLED, S.CANCELLED]), S.CANCELLED)

    def test_parent_is_only_as_far_along_as_slowest_vendor(self):
        self.assertEqual(derive_parent_status([S.CONFIRMED, S.DISPATCHED]), S.CONFIRMED)
        self.assertEqual(derive_parent_status([S.PROCESSING, S.READY_FOR_DISPATCH, S.DISPATCHED]), S.PROCESSING)

    def test_partially_delivered(self):
        self.assertEqual(derive_parent_status([S.DELIVERED, S.DISPATCHED]), S.PARTIALLY_DELIVERED)
        self.assertEqual(derive_parent_status([S.DELIVERED, S.PENDING, S.CANCELLED]), S.PARTIALLY_DELIVERED)

    def test_delivered_with_some_cancelled_is_partially_cancelled(self):
        self.assertEqual(derive_parent_status([S.DELIVERED, S.CANCELLED]), S.PARTIALLY_CANCELLED)

    def test_cancelled_vendor_does_not_hold_back_the_rest(self):
        self.assertEqual(derive_parent_status([S.CANCELLED, S.DISPATCHED]), S.DISPATCHED)


class OrderFlowTests(TestCase):
    def setUp(self):
        self.a = make_vendor(slug="flow-a", delivery_charge=Decimal("10.00"))
        self.b = make_vendor(slug="flow-b", delivery_charge=Decimal("0.00"))
        self.pa = make_product(self.a, price="105.00", stock=10)
        self.pb = make_product(self.b, price="200.00", stock=10)
        self.order = place_cod_order(make_cart([(self.pa, 2), (self.pb, 1)]))
        self.vo_a = self.order.vendor_orders.get(vendor=self.a)
        self.vo_b = self.order.vendor_orders.get(vendor=self.b)

    def walk(self, vo, *statuses):
        for status in statuses:
            transition_vendor_order(vendor_order=vo, new_status=status)

    FULL = (S.CONFIRMED, S.PROCESSING, S.READY_FOR_DISPATCH, S.DISPATCHED, S.DELIVERED)

    # ---- transitions
    def test_cannot_skip_states(self):
        with self.assertRaises(InvalidOrderStatusTransitionError):
            transition_vendor_order(vendor_order=self.vo_a, new_status=S.DELIVERED)
        with self.assertRaises(InvalidOrderStatusTransitionError):
            transition_vendor_order(vendor_order=self.vo_a, new_status=S.DISPATCHED)

    def test_dispatch_and_delivery_timestamps_and_tracking_reference(self):
        self.walk(self.vo_a, S.CONFIRMED, S.PROCESSING, S.READY_FOR_DISPATCH)
        transition_vendor_order(vendor_order=self.vo_a, new_status=S.DISPATCHED, tracking_reference="AWB123", courier_name="Aramex")
        self.vo_a.refresh_from_db()
        self.assertEqual((self.vo_a.tracking_reference, self.vo_a.courier_name), ("AWB123", "Aramex"))
        self.assertIsNotNone(self.vo_a.dispatched_at)
        self.assertIsNone(self.vo_a.delivered_at)

    def test_parent_status_follows_vendor_orders(self):
        self.walk(self.vo_a, *self.FULL)
        self.order.refresh_from_db()
        self.assertEqual(self.order.order_status, S.PARTIALLY_DELIVERED)
        self.walk(self.vo_b, *self.FULL)
        self.order.refresh_from_db()
        self.assertEqual(self.order.order_status, S.DELIVERED)

    def test_status_changes_are_written_to_history_and_audit_log(self):
        self.walk(self.vo_a, S.CONFIRMED)
        self.assertTrue(self.order.status_history.filter(vendor_order=self.vo_a, to_status=S.CONFIRMED).exists())
        self.assertTrue(AuditLog.objects.filter(category="order", action="vendor_order.status_changed", object_id=str(self.vo_a.pk)).exists())

    def test_staff_can_confirm_all_pending_vendor_orders(self):
        transition_order_status(order=self.order, new_status=S.CONFIRMED)
        self.assertEqual(set(self.order.vendor_orders.values_list("status", flat=True)), {S.CONFIRMED})

    def test_terminal_states_cannot_be_reopened_even_with_force(self):
        self.walk(self.vo_a, *self.FULL)
        with self.assertRaises(InvalidOrderStatusTransitionError):
            transition_vendor_order(vendor_order=self.vo_a, new_status=S.CANCELLED, force=True)

    # ---- cancellation
    def test_cancellation_restores_stock_and_voids_commission(self):
        self.pa.refresh_from_db()
        self.assertEqual(self.pa.stock_quantity, 8)
        transition_vendor_order(vendor_order=self.vo_a, new_status=S.CANCELLED, note="Customer request")
        self.pa.refresh_from_db()
        self.assertEqual(self.pa.stock_quantity, 10)
        self.assertEqual(CommissionEntry.objects.get(vendor_order=self.vo_a).status, "void")
        self.assertEqual(LedgerEntry.objects.filter(vendor=self.a).count(), 0)   # nothing was ever earned
        self.vo_a.refresh_from_db()
        self.assertEqual(self.vo_a.cancel_reason, "Customer request")
        # the other vendor is unaffected
        self.pb.refresh_from_db()
        self.assertEqual(self.pb.stock_quantity, 9)

    def test_cancelling_the_last_open_vendor_order_cancels_the_parent_and_payment(self):
        transition_vendor_order(vendor_order=self.vo_a, new_status=S.CANCELLED)
        transition_vendor_order(vendor_order=self.vo_b, new_status=S.CANCELLED)
        self.order.refresh_from_db()
        self.assertEqual(self.order.order_status, S.CANCELLED)
        self.assertEqual(self.order.payment_transactions.get().status, PaymentStatus.CANCELLED)

    def test_cannot_cancel_after_dispatch(self):
        self.walk(self.vo_a, S.CONFIRMED, S.PROCESSING, S.READY_FOR_DISPATCH, S.DISPATCHED)
        with self.assertRaises(InvalidOrderStatusTransitionError):
            transition_vendor_order(vendor_order=self.vo_a, new_status=S.CANCELLED)

    def test_double_cancel_restocks_only_once(self):
        transition_vendor_order(vendor_order=self.vo_a, new_status=S.CANCELLED)
        transition_vendor_order(vendor_order=self.vo_a, new_status=S.CANCELLED)  # no-op
        self.pa.refresh_from_db()
        self.assertEqual(self.pa.stock_quantity, 10)

    # ---- delivery -> commission & ledger
    def test_commission_is_pending_until_delivery_then_earned(self):
        entry = CommissionEntry.objects.get(vendor_order=self.vo_a)
        self.assertEqual(entry.status, "pending")
        self.assertEqual(get_outstanding_balance(vendor=self.a), Decimal("0.00"))
        self.walk(self.vo_a, S.CONFIRMED, S.PROCESSING, S.READY_FOR_DISPATCH, S.DISPATCHED)
        entry.refresh_from_db()
        self.assertEqual(entry.status, "pending")                       # dispatched is not delivered
        transition_vendor_order(vendor_order=self.vo_a, new_status=S.DELIVERED)
        entry.refresh_from_db()
        self.assertEqual(entry.status, "earned")
        self.assertIsNotNone(entry.earned_at)

    def test_delivery_credits_sale_and_debits_commission(self):
        self.walk(self.vo_a, *self.FULL)
        sale = LedgerEntry.objects.get(vendor=self.a, entry_type="sale")
        commission = LedgerEntry.objects.get(vendor=self.a, entry_type="commission")
        self.assertEqual(sale.amount, self.vo_a.total)
        self.assertEqual(commission.amount, Decimal("-20.00"))          # 10% of net 200.00
        self.assertEqual(get_outstanding_balance(vendor=self.a), self.vo_a.total - Decimal("20.00"))

    def test_delivering_twice_never_double_posts(self):
        self.walk(self.vo_a, *self.FULL)
        from finance.services import on_vendor_order_delivered

        on_vendor_order_delivered(vendor_order=self.vo_a)
        self.assertEqual(LedgerEntry.objects.filter(vendor=self.a).count(), 2)

    def test_cod_is_marked_collected_only_when_everything_is_delivered(self):
        self.walk(self.vo_a, *self.FULL)
        self.assertEqual(self.order.payment_transactions.get().status, PaymentStatus.PENDING)
        self.walk(self.vo_b, *self.FULL)
        self.assertEqual(self.order.payment_transactions.get().status, PaymentStatus.SUCCESS)

    def test_financial_postings_are_audited(self):
        self.walk(self.vo_a, *self.FULL)
        self.assertTrue(AuditLog.objects.filter(category="financial", action="commission.earned").exists())

    def test_ledger_entries_are_immutable(self):
        self.walk(self.vo_a, *self.FULL)
        entry = LedgerEntry.objects.filter(vendor=self.a).first()
        entry.amount = Decimal("1.00")
        with self.assertRaises(RuntimeError):
            entry.save()
        with self.assertRaises(RuntimeError):
            entry.delete()


class GuestTrackingTests(TestCase):
    def setUp(self):
        self.vendor = make_vendor(slug="track-vendor")
        self.product = make_product(self.vendor, price="50.00", stock=5)
        self.order = place_cod_order(make_cart([(self.product, 1)]))
        self.order.delivery_address_snapshot = {
            "name": "Fatima Ali", "email": "f@example.com", "phone": "+971559876543",
            "line1": "Secret Villa 12", "city": "Dubai", "state": "Dubai", "pincode": "",
        }
        self.order.save()

    def test_track_with_reference_alone_no_login_or_verification(self):
        response = self.client.get(reverse("orders:track-result", kwargs={"reference": self.order.public_reference}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.order.public_reference)
        self.assertContains(response, self.product.name)

    def test_lookup_form_redirects_to_result(self):
        response = self.client.post(reverse("orders:track"), {"reference": self.order.public_reference.lower()})
        self.assertRedirects(response, reverse("orders:track-result", kwargs={"reference": self.order.public_reference}))

    def test_unknown_reference_is_404_and_form_says_not_found(self):
        self.assertEqual(self.client.get(reverse("orders:track-result", kwargs={"reference": "YG-AAAAAAAAAA"})).status_code, 404)
        response = self.client.post(reverse("orders:track"), {"reference": "YG-AAAAAAAAAA"})
        self.assertContains(response, "find an order")

    def test_public_page_masks_personal_details(self):
        html = self.client.get(reverse("orders:track-result", kwargs={"reference": self.order.public_reference})).content.decode()
        self.assertNotIn("Secret Villa", html)
        self.assertNotIn("f@example.com", html)
        self.assertNotIn("+971559876543", html)
        self.assertNotIn("Fatima Ali", html)
        self.assertIn("Fatima", html)   # first name only

    def test_sequential_order_number_is_not_a_valid_lookup(self):
        self.assertEqual(self.client.get(reverse("orders:track-result", kwargs={"reference": self.order.order_number.lstrip("#")})).status_code, 404)

    def test_page_is_noindex(self):
        response = self.client.get(reverse("orders:track-result", kwargs={"reference": self.order.public_reference}))
        self.assertIn("noindex", response["X-Robots-Tag"])

    def test_confirmation_page_uses_reference_not_sequential_id(self):
        ok = self.client.get(reverse("checkout:confirmation", kwargs={"reference": self.order.public_reference}))
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(self.client.get(f"/checkout/confirmation/{self.order.pk}/").status_code, 404)

    def test_lookups_are_rate_limited(self):
        from django.core.cache import cache

        cache.clear()
        with self.settings(ORDER_TRACKING_RATE_LIMIT=3):
            codes = [self.client.post(reverse("orders:track"), {"reference": "YG-ZZZZZZZZZZ"}).status_code for _ in range(6)]
        self.assertIn(429, codes)
        cache.clear()
