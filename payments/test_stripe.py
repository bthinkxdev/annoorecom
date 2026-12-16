"""Card payments through Stripe Checkout.

Stripe's API is replaced by an in-memory fake at the adapter boundary. Webhook signatures are NOT faked:
requests are signed with HMAC and verified by the real SDK.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from cart.models import CartItem
from catalog.models import StockReservation
from catalog.services import adjust_stock
from checkout.models import CheckoutSession
from core.services import get_site_settings
from coupons.models import Coupon, CouponRedemption
from finance.models import CommissionEntry
from notifications import tasks as notification_tasks
from orders.models import Order, OrderStatus, VendorOrder
from orders.services import transition_vendor_order
from payments.adapters.base import PaymentGatewayError
from payments.adapters.stripe import StripeAdapter, to_minor
from payments.models import PaymentRefund, PaymentStatus, PaymentTransaction, RefundStatus, WebhookEvent
from payments.registry import get_enabled_gateways
from payments.stripe_services import reconcile
from vendors.testing import make_cart, make_product, make_vendor, place_cod_order

WEBHOOK_SECRET = "whsec_unit_test"


class FakeStripe:
    """Stands in for the network calls of ``StripeAdapter``; keeps sessions and refunds in memory."""

    def __init__(self):
        self.sessions: dict[str, dict] = {}
        self.refunds: dict[str, dict] = {}
        self.disputes: dict[str, dict] = {}
        self.refund_keys: list[str] = []
        self.created_with: list[dict] = []
        self.fail: dict[str, PaymentGatewayError] = {}
        self.refund_status = "succeeded"

    def _maybe_fail(self, name):
        if name in self.fail:
            raise self.fail[name]

    def create_session(self, params):
        self._maybe_fail("create")
        self.created_with.append(params)
        session_id = f"cs_test_{len(self.sessions) + 1}"
        self.sessions[session_id] = {
            "id": session_id, "status": "open", "payment_status": "unpaid", "livemode": False,
            "amount_total": sum(i["price_data"]["unit_amount"] for i in params["line_items"]),
            "currency": "aed", "metadata": dict(params["metadata"]), "client_reference_id": params["client_reference_id"],
            "payment_intent": None, "url": f"https://checkout.stripe.com/c/pay/{session_id}",
        }
        return dict(self.sessions[session_id])

    def pay(self, session_id):
        self.sessions[session_id].update(status="complete", payment_status="paid", payment_intent=f"pi_{session_id}")

    def retrieve_session(self, session_id):
        self._maybe_fail("retrieve")
        return dict(self.sessions[session_id])

    def expire_session(self, session_id):
        self._maybe_fail("expire")
        if self.sessions[session_id]["status"] != "open":
            raise PaymentGatewayError("Only open sessions can be expired.", definitive=True)
        self.sessions[session_id]["status"] = "expired"
        return dict(self.sessions[session_id])

    def create_refund(self, params, key):
        self._maybe_fail("refund")
        self.refund_keys.append(key)
        refund_id = f"re_{len(self.refunds) + 1}"
        self.refunds[refund_id] = {
            "id": refund_id, "status": self.refund_status, "amount": params["amount"],
            "payment_intent": params["payment_intent"], "metadata": dict(params["metadata"]),
        }
        return dict(self.refunds[refund_id])


class _Resource:
    def __init__(self, data):
        self.data = data

    def to_dict(self):
        return self.data


class _FakeApi:
    """The slice of ``StripeClient.v1`` the adapter uses, so the adapter's own code runs in the tests."""

    def __init__(self, fake: FakeStripe):
        self.fake = fake
        api = self

        class Sessions:
            def create(self, params, options):
                return _Resource(api.fake.create_session(params))

            def retrieve(self, session_id):
                return _Resource(api.fake.retrieve_session(session_id))

            def expire(self, session_id):
                return _Resource(api.fake.expire_session(session_id))

            def list(self, params):
                return _Resource({"data": [dict(s) for s in api.fake.sessions.values() if s.get("payment_intent") == params["payment_intent"]]})

        class Refunds:
            def create(self, params, options):
                return _Resource(api.fake.create_refund(params, options["idempotency_key"]))

            def retrieve(self, refund_id):
                return _Resource(dict(api.fake.refunds[refund_id]))

            def list(self, params):
                return _Resource({"data": [dict(r) for r in api.fake.refunds.values() if r["payment_intent"] == params["payment_intent"]]})

        class Disputes:
            def retrieve(self, dispute_id):
                return _Resource(dict(api.fake.disputes[dispute_id]))

        self.checkout = type("Checkout", (), {"sessions": Sessions()})
        self.refunds = Refunds()
        self.disputes = Disputes()


@override_settings(STRIPE_SECRET_KEY="sk_test_unit", STRIPE_WEBHOOK_SECRET=WEBHOOK_SECRET)
class StripeTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        site = get_site_settings()
        site.card_enabled = True
        site.save()
        cache.clear()

        self.stripe = FakeStripe()
        api = patch.object(StripeAdapter, "_api", _FakeApi(self.stripe))
        api.start()
        self.addCleanup(api.stop)
        announce = patch("checkout.services._after_order_placed")
        self.announced = announce.start()
        self.addCleanup(announce.stop)
        alerts = patch.object(notification_tasks.dispatch_staff_alert, "delay")
        self.alerts = alerts.start()
        self.addCleanup(alerts.stop)

        self.vendor = make_vendor(slug="card-shop")
        self.product = make_product(self.vendor, price="100.00", stock=20)
        self.cart = self.browser_cart([(self.product, 2)])

    # ---- helpers

    def browser_cart(self, items):
        session = self.client.session
        session.save()
        self.client.cookies["sessionid"] = session.session_key
        return make_cart(items, session_key=session.session_key)

    def submit(self, gateway="stripe"):
        self.client.get(reverse("checkout:checkout"))
        key = CheckoutSession.objects.filter(cart=self.cart).latest("pk").idempotency_key
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(reverse("checkout:place-order"), {
                "guest_name": "Test Buyer", "guest_email": "buyer@example.com", "guest_phone": "501112233",
                "guest_address_line1": "Villa 4, Street 2", "guest_city": "Al Barsha", "guest_state": "Dubai",
                "gateway_key": gateway, "idempotency_key": key, "accept_terms": "on",
            }, HTTP_HX_REQUEST="true")

    def start(self):
        response = self.submit()
        self.assertTrue(response.get("HX-Redirect", "").startswith("https://checkout.stripe.com/"), response.content)
        payment = PaymentTransaction.objects.filter(gateway_key="stripe").latest("pk")
        return payment.order, payment

    def event(self, event_type, object_id, event_id=None):
        payload = json.dumps({
            "id": event_id or f"evt_{event_type}_{object_id}", "object": "event", "type": event_type,
            "data": {"object": {"id": object_id}},
        })
        timestamp = int(time.time())
        digest = hmac.new(WEBHOOK_SECRET.encode(), f"{timestamp}.{payload}".encode(), hashlib.sha256).hexdigest()
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(
                reverse("payments:stripe-webhook"), data=payload, content_type="application/json",
                HTTP_STRIPE_SIGNATURE=f"t={timestamp},v1={digest}",
            )

    def pay(self, payment):
        payment.refresh_from_db()
        self.stripe.pay(payment.external_intent_id)
        response = self.event("checkout.session.completed", payment.external_intent_id)
        self.assertEqual(response.status_code, 200)
        payment.refresh_from_db()

    def stock(self):
        self.product.refresh_from_db()
        return self.product.stock_quantity


class AvailabilityTests(StripeTestCase):
    def test_offered_only_when_switched_on_and_fully_configured(self):
        self.assertEqual(set(get_enabled_gateways()), {"cod", "stripe"})
        with override_settings(STRIPE_WEBHOOK_SECRET=""):
            self.assertEqual(set(get_enabled_gateways()), {"cod"})
        with override_settings(STRIPE_SECRET_KEY=""):
            self.assertEqual(set(get_enabled_gateways()), {"cod"})
        site = get_site_settings()
        site.card_enabled = False
        site.save()
        cache.clear()
        self.assertEqual(set(get_enabled_gateways()), {"cod"})

    def test_card_is_the_first_and_preselected_option_with_cod_below_it(self):
        response = self.client.get(reverse("checkout:checkout"))
        self.assertEqual(list(response.context["payment_gateways"]), ["stripe", "cod"])
        self.assertEqual(response.context["selected_gateway_key"], "stripe")
        self.assertContains(response, "Credit / Debit Card")
        self.assertContains(response, ">Pay and Place Order</span>", count=2)

    def test_a_forged_card_choice_is_refused_while_the_switch_is_off(self):
        site = get_site_settings()
        site.card_enabled = False
        site.save()
        cache.clear()
        self.submit()
        self.assertFalse(Order.objects.exists())

    def test_csp_allows_the_redirect_to_stripe(self):
        response = self.client.get(reverse("checkout:checkout"))
        self.assertIn("form-action 'self' https://checkout.stripe.com", response["Content-Security-Policy"])


class StartingAPaymentTests(StripeTestCase):
    def test_nothing_is_sold_before_payment(self):
        order, payment = self.start()
        self.assertEqual(order.order_status, OrderStatus.AWAITING_PAYMENT)
        self.assertIsNone(order.success_at)
        self.assertEqual(payment.status, PaymentStatus.PENDING)
        self.assertTrue(payment.external_intent_id.startswith("cs_test_"))
        self.assertEqual(self.stock(), 20)
        self.assertEqual(CartItem.objects.get(cart=self.cart).quantity, 2)
        self.assertFalse(CommissionEntry.objects.exists())
        self.announced.assert_not_called()

    def test_stripe_is_asked_for_exactly_the_server_side_total(self):
        order, _payment = self.start()
        params = self.stripe.created_with[-1]
        self.assertEqual(sum(i["price_data"]["unit_amount"] for i in params["line_items"]), to_minor(order.total_amount))
        self.assertEqual(params["metadata"]["order_id"], str(order.pk))
        self.assertEqual(params["allowed_payment_method_types"], ["card"])
        self.assertEqual(params["adaptive_pricing"], {"enabled": False})
        self.assertIn("{CHECKOUT_SESSION_ID}", params["success_url"])

    def test_the_full_quantity_is_held_beyond_the_life_of_the_payment_page(self):
        CartItem.objects.filter(cart=self.cart).update(quantity=15)      # above the 10-unit cap of a browsing hold
        self.start()
        hold = StockReservation.objects.get(status="reserved")
        self.assertEqual(hold.quantity, 15)
        self.assertGreater(hold.expires_at, timezone.now() + timedelta(minutes=40))

    def test_stripe_down_leaves_nothing_behind(self):
        self.stripe.fail["create"] = PaymentGatewayError("connection reset")
        response = self.submit()
        self.assertContains(response, "You have not been charged")
        self.assertEqual(Order.objects.get().order_status, OrderStatus.PAYMENT_FAILED)
        self.assertFalse(StockReservation.objects.filter(status="reserved").exists())
        self.assertEqual(CartItem.objects.filter(cart=self.cart).count(), 1)

    def test_submitting_again_closes_the_first_payment_page(self):
        first_order, first = self.start()
        second_order, second = self.start()
        self.assertNotEqual(first_order.pk, second_order.pk)
        self.assertEqual(self.stripe.sessions[first.external_intent_id]["status"], "expired")
        self.assertEqual(self.stripe.sessions[second.external_intent_id]["status"], "open")
        self.assertEqual(Order.objects.filter(order_status=OrderStatus.AWAITING_PAYMENT).count(), 1)

    def test_switching_to_cod_closes_the_payment_page_first(self):
        _order, payment = self.start()
        response = self.submit(gateway="cod")
        self.assertEqual(response["HX-Redirect"], reverse("checkout:confirmation-latest"))
        self.assertEqual(self.stripe.sessions[payment.external_intent_id]["status"], "expired")
        self.assertEqual(Order.objects.placed().count(), 1)
        self.assertEqual(self.stock(), 18)

    def test_total_below_stripes_minimum_is_refused(self):
        with patch("payments.stripe_services.MINIMUM_AMOUNT", Decimal("100000")):
            response = self.submit()
        self.assertContains(response, "Card payments need a total of at least")
        self.assertFalse(Order.objects.exists())

    @override_settings(CHECKOUT_CARD_ATTEMPTS_PER_IP=2)
    def test_attempts_are_throttled(self):
        self.start()
        self.start()
        self.assertContains(self.submit(), "Too many payment attempts")


class UnpaidOrdersAreInvisibleTests(StripeTestCase):
    def setUp(self):
        super().setUp()
        self.order, self.payment = self.start()
        self.vendor_order = self.order.vendor_orders.get()

    def test_vendor_does_not_see_or_act_on_it(self):
        self.client.force_login(self.vendor.user)
        self.assertNotContains(self.client.get(reverse("vendors:portal-orders")), self.vendor_order.reference)
        self.assertEqual(self.client.get(reverse("vendors:portal-order-detail", args=[self.vendor_order.pk])).status_code, 404)
        response = self.client.post(reverse("vendors:portal-order-transition", args=[self.vendor_order.pk]), {"new_status": "cancelled"})
        self.assertEqual(response.status_code, 404)

    def test_public_reference_pages_do_not_see_it(self):
        from orders.selectors import get_order_by_reference

        self.assertIsNone(get_order_by_reference(reference=self.order.public_reference))
        response = self.client.get(reverse("checkout:confirmation", kwargs={"reference": self.order.public_reference}))
        self.assertEqual(response.status_code, 404)

    def test_dashboard_lists_it_only_when_asked(self):
        admin = get_user_model().objects.create_superuser("boss", "boss@example.com", "Pass-12345-xyz")
        self.client.force_login(admin)
        self.assertEqual(list(self.client.get(reverse("dashboard:order-list")).context["objects"]), [])
        filtered = self.client.get(reverse("dashboard:order-list"), {"status": "awaiting_payment"})
        self.assertEqual(list(filtered.context["objects"]), [self.order])

    def test_dashboard_recent_orders_do_not_show_it(self):
        from dashboard.selectors import get_recent_orders

        self.assertEqual(get_recent_orders(), [])

    def test_it_does_not_count_as_work_in_progress_for_the_vendor(self):
        from finance.services import get_vendor_earnings

        self.assertEqual(get_vendor_earnings(vendor=self.vendor)["orders_in_progress_value"], 0)

    def test_customer_history_does_not_show_it(self):
        from accounts.models import CustomerProfile
        from core.models import Currency
        from orders.selectors import get_customer_orders

        user = get_user_model().objects.create_user("c@example.com", "c@example.com", "Pass-12345-xyz")
        profile, _ = CustomerProfile.objects.get_or_create(user=user, defaults={"preferred_currency": Currency.objects.get(code="AED")})
        Order.objects.filter(pk=self.order.pk).update(customer_profile=profile)
        self.assertEqual(get_customer_orders(customer_profile=profile)["results"], [])


class PaidTests(StripeTestCase):
    def setUp(self):
        super().setUp()
        self.order, self.payment = self.start()

    def assert_placed_once(self):
        self.order.refresh_from_db()
        self.payment.refresh_from_db()
        self.assertEqual(self.order.order_status, OrderStatus.PENDING)
        self.assertIsNotNone(self.order.success_at)
        self.assertEqual(self.order.vendor_orders.get().status, OrderStatus.PENDING)
        self.assertEqual(self.payment.status, PaymentStatus.SUCCESS)
        self.assertEqual(self.payment.external_transaction_id, f"pi_{self.payment.external_intent_id}")
        self.assertEqual(self.stock(), 18)
        self.assertEqual(CommissionEntry.objects.count(), 1)
        self.assertFalse(CartItem.objects.filter(cart=self.cart).exists())
        self.announced.assert_called_once_with(self.order.pk)
        self.assertFalse(PaymentRefund.objects.exists())

    def test_webhook_places_the_order(self):
        self.pay(self.payment)
        self.assert_placed_once()

    def test_return_page_places_the_order_without_any_webhook(self):
        self.stripe.pay(self.payment.external_intent_id)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.get(reverse("checkout:payment-return"), {"session_id": self.payment.external_intent_id})
        self.assertRedirects(response, reverse("checkout:confirmation-latest"), fetch_redirect_response=False)
        self.assert_placed_once()
        page = self.client.get(reverse("checkout:confirmation-latest"))
        self.assertContains(page, "Paid online. You have nothing to pay on delivery.")
        self.assertNotContains(page, "cash amount ready")

    def test_webhook_then_return_page(self):
        self.pay(self.payment)
        response = self.client.get(reverse("checkout:payment-return"), {"session_id": self.payment.external_intent_id})
        self.assertRedirects(response, reverse("checkout:confirmation-latest"), fetch_redirect_response=False)
        self.assert_placed_once()

    def test_the_same_event_delivered_twice(self):
        self.pay(self.payment)
        self.assertEqual(self.event("checkout.session.completed", self.payment.external_intent_id).status_code, 200)
        self.assertEqual(WebhookEvent.objects.count(), 1)
        self.assert_placed_once()

    def test_a_different_event_for_the_same_payment(self):
        self.pay(self.payment)
        self.event("checkout.session.async_payment_succeeded", self.payment.external_intent_id)
        self.assert_placed_once()

    def test_a_late_expired_event_cannot_undo_a_paid_order(self):
        self.pay(self.payment)
        self.event("checkout.session.expired", self.payment.external_intent_id)
        self.assert_placed_once()

    def test_completed_event_for_a_session_stripe_says_is_unpaid(self):
        self.assertEqual(self.event("checkout.session.completed", self.payment.external_intent_id).status_code, 200)
        self.order.refresh_from_db()
        self.assertEqual(self.order.order_status, OrderStatus.AWAITING_PAYMENT)

    def test_return_url_alone_proves_nothing(self):
        response = self.client.get(reverse("checkout:payment-return"), {"session_id": self.payment.external_intent_id})
        self.assertRedirects(response, reverse("cart:page"), fetch_redirect_response=False)
        self.order.refresh_from_db()
        self.assertEqual(self.order.order_status, OrderStatus.AWAITING_PAYMENT)

    def test_unknown_session_id_is_404(self):
        self.assertEqual(self.client.get(reverse("checkout:payment-return"), {"session_id": "cs_test_nope"}).status_code, 404)
        self.assertEqual(self.client.get(reverse("checkout:payment-return")).status_code, 404)

    def test_another_browser_gets_the_masked_confirmation(self):
        from django.test import Client

        self.stripe.pay(self.payment.external_intent_id)
        response = Client().get(reverse("checkout:payment-return"), {"session_id": self.payment.external_intent_id})
        self.assertRedirects(
            response, reverse("checkout:confirmation", kwargs={"reference": self.order.public_reference}), fetch_redirect_response=False
        )

    def test_wrong_amount_is_not_accepted(self):
        self.stripe.sessions[self.payment.external_intent_id]["amount_total"] = 200
        self.pay(self.payment)
        self.order.refresh_from_db()
        self.assertEqual(self.order.order_status, OrderStatus.AWAITING_PAYMENT)
        self.assertEqual(self.payment.status, PaymentStatus.PENDING)
        self.assertEqual(self.stock(), 20)
        self.assertIn("needs review", self.alerts.call_args.kwargs["title"])

    def test_wrong_order_id_is_not_accepted(self):
        self.stripe.sessions[self.payment.external_intent_id]["metadata"]["order_id"] = "999999"
        self.pay(self.payment)
        self.assertEqual(self.payment.status, PaymentStatus.PENDING)

    def test_livemode_payment_against_a_test_key_is_not_accepted(self):
        self.stripe.sessions[self.payment.external_intent_id]["livemode"] = True
        self.pay(self.payment)
        self.assertEqual(self.payment.status, PaymentStatus.PENDING)

    def test_what_was_added_to_the_cart_during_payment_stays_in_it(self):
        CartItem.objects.filter(cart=self.cart).update(quantity=5)
        self.pay(self.payment)
        self.assertEqual(CartItem.objects.get(cart=self.cart).quantity, 3)

    def test_paid_but_sold_out_is_refunded_in_full(self):
        StockReservation.objects.update(status="expired")
        adjust_stock(target=self.product, delta=-19, reason="sold elsewhere")
        self.pay(self.payment)
        self.order.refresh_from_db()
        self.assertEqual(self.order.order_status, OrderStatus.PAYMENT_FAILED)
        self.assertEqual(self.stock(), 1)
        self.assertFalse(CommissionEntry.objects.exists())
        self.announced.assert_not_called()
        refund = PaymentRefund.objects.get()
        self.assertEqual((refund.amount, refund.status), (self.payment.amount, RefundStatus.SUCCEEDED))
        self.assertEqual(self.payment.status, PaymentStatus.REFUNDED)

    def test_payment_that_arrives_after_the_checkout_was_closed_is_refunded(self):
        PaymentTransaction.objects.filter(pk=self.payment.pk).update(status=PaymentStatus.FAILED)
        Order.objects.filter(pk=self.order.pk).update(order_status=OrderStatus.PAYMENT_FAILED)
        self.pay(self.payment)
        self.assertEqual(PaymentRefund.objects.get().amount, self.payment.amount)
        self.assertEqual(self.stock(), 20)


class LoggingInDuringPaymentTests(StripeTestCase):
    """Logging in merges the guest cart into the account's cart and deletes it, with its checkout session and stock hold."""

    def test_the_payment_still_places_the_order(self):
        from accounts.models import CustomerProfile
        from cart.services import merge_carts
        from core.models import Currency

        order, payment = self.start()
        user = get_user_model().objects.create_user("m@example.com", "m@example.com", "Pass-12345-xyz")
        profile, _ = CustomerProfile.objects.get_or_create(user=user, defaults={"preferred_currency": Currency.objects.get(code="AED")})
        account_cart = make_cart([], session_key="account-cart")
        account_cart.customer_profile = profile
        account_cart.session_key = None
        account_cart.save()
        merge_carts(guest_cart=self.cart, user_profile=profile)
        self.assertFalse(CheckoutSession.objects.filter(order=order).exists())

        self.pay(payment)
        order.refresh_from_db()
        self.assertEqual(order.order_status, OrderStatus.PENDING)
        self.assertEqual(payment.status, PaymentStatus.SUCCESS)
        self.assertEqual(self.stock(), 18)
        self.assertFalse(PaymentRefund.objects.exists())


class NotPaidTests(StripeTestCase):
    def setUp(self):
        super().setUp()
        coupon = Coupon.objects.create(code="SAVE10", vendor=self.vendor, discount_type="fixed", value=Decimal("10"))
        self.cart.coupon_code = coupon.code
        self.cart.save()
        self.order, self.payment = self.start()
        self.assertEqual(Coupon.objects.get().times_used, 1)

    def assert_released(self):
        self.order.refresh_from_db()
        self.payment.refresh_from_db()
        self.assertEqual(self.order.order_status, OrderStatus.PAYMENT_FAILED)
        self.assertEqual(self.order.vendor_orders.get().status, OrderStatus.PAYMENT_FAILED)
        self.assertEqual(self.payment.status, PaymentStatus.FAILED)
        self.assertFalse(StockReservation.objects.filter(status="reserved").exists())
        self.assertFalse(CouponRedemption.objects.exists())
        self.assertEqual(Coupon.objects.get().times_used, 0)
        self.assertFalse(CheckoutSession.objects.filter(order__isnull=False).exists())
        self.assertEqual(self.stock(), 20)
        self.assertEqual(CartItem.objects.get(cart=self.cart).quantity, 2)
        self.announced.assert_not_called()

    def test_back_link_closes_the_page_and_releases_everything(self):
        response = self.client.get(reverse("checkout:payment-cancel"))
        self.assertRedirects(response, reverse("checkout:checkout"), fetch_redirect_response=False)
        self.assertEqual(self.stripe.sessions[self.payment.external_intent_id]["status"], "expired")
        self.assert_released()

    def test_reopening_checkout_does_the_same(self):
        self.client.get(reverse("checkout:checkout"))
        self.order.refresh_from_db()
        self.assertEqual(self.order.order_status, OrderStatus.PAYMENT_FAILED)
        self.assertEqual(self.stripe.sessions[self.payment.external_intent_id]["status"], "expired")

    def test_expiry_webhook(self):
        self.stripe.sessions[self.payment.external_intent_id]["status"] = "expired"
        self.assertEqual(self.event("checkout.session.expired", self.payment.external_intent_id).status_code, 200)
        self.assert_released()

    def test_expired_event_while_stripe_still_says_open_releases_nothing(self):
        self.event("checkout.session.expired", self.payment.external_intent_id)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, PaymentStatus.PENDING)

    def test_paid_while_the_customer_was_clicking_back(self):
        self.stripe.pay(self.payment.external_intent_id)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.get(reverse("checkout:payment-cancel"))
        self.assertRedirects(response, reverse("checkout:confirmation-latest"), fetch_redirect_response=False)
        self.order.refresh_from_db()
        self.assertEqual(self.order.order_status, OrderStatus.PENDING)

    def test_stripe_unreachable_keeps_the_attempt_open(self):
        self.stripe.fail["retrieve"] = PaymentGatewayError("timeout")
        response = self.client.get(reverse("checkout:checkout"))
        self.assertRedirects(response, reverse("cart:page"), fetch_redirect_response=False)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, PaymentStatus.PENDING)


class WebhookSecurityTests(StripeTestCase):
    def setUp(self):
        super().setUp()
        self.order, self.payment = self.start()
        self.stripe.pay(self.payment.external_intent_id)
        self.url = reverse("payments:stripe-webhook")
        self.payload = json.dumps({
            "id": "evt_1", "object": "event", "type": "checkout.session.completed",
            "data": {"object": {"id": self.payment.external_intent_id}},
        })

    def post(self, signature, payload=None):
        headers = {"HTTP_STRIPE_SIGNATURE": signature} if signature is not None else {}
        return self.client.post(self.url, data=payload or self.payload, content_type="application/json", **headers)

    def sign(self, secret=WEBHOOK_SECRET, timestamp=None):
        timestamp = timestamp or int(time.time())
        digest = hmac.new(secret.encode(), f"{timestamp}.{self.payload}".encode(), hashlib.sha256).hexdigest()
        return f"t={timestamp},v1={digest}"

    def assert_rejected(self, response):
        self.assertEqual(response.status_code, 400)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, PaymentStatus.PENDING)

    def test_no_signature(self):
        self.assert_rejected(self.post(None))

    def test_signature_from_another_secret(self):
        self.assert_rejected(self.post(self.sign(secret="whsec_attacker")))

    def test_body_changed_after_signing(self):
        self.assert_rejected(self.post(self.sign(), payload=self.payload.replace("evt_1", "evt_2")))

    def test_old_signature_replayed(self):
        self.assert_rejected(self.post(self.sign(timestamp=int(time.time()) - 3600)))

    def test_get_is_not_allowed(self):
        self.assertEqual(self.client.get(self.url).status_code, 405)

    def test_processing_failure_answers_500_and_is_not_marked_done(self):
        self.stripe.fail["retrieve"] = PaymentGatewayError("timeout")
        self.assertEqual(self.post(self.sign()).status_code, 500)
        self.assertFalse(WebhookEvent.objects.exists())
        self.stripe.fail.clear()
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.post(self.sign()).status_code, 200)
        self.order.refresh_from_db()
        self.assertEqual(self.order.order_status, OrderStatus.PENDING)

    def test_event_types_we_do_not_handle_are_acknowledged(self):
        self.assertEqual(self.event("customer.created", "cus_1").status_code, 200)

    def test_session_that_is_not_ours_is_acknowledged(self):
        self.stripe.sessions["cs_test_other"] = {"id": "cs_test_other", "status": "complete", "payment_status": "paid", "client_reference_id": None}
        self.assertEqual(self.event("checkout.session.completed", "cs_test_other").status_code, 200)


class RefundTests(StripeTestCase):
    def setUp(self):
        super().setUp()
        self.second_vendor = make_vendor(slug="second-shop", delivery_charge=Decimal("15.00"))
        second_product = make_product(self.second_vendor, price="50.00", stock=5)
        CartItem.objects.create(cart=self.cart, product=second_product, quantity=1, unit_price_at_add=second_product.base_price)
        self.order, self.payment = self.start()
        self.pay(self.payment)
        self.first = self.order.vendor_orders.get(vendor=self.vendor)
        self.second = self.order.vendor_orders.get(vendor=self.second_vendor)

    def cancel(self, vendor_order):
        with self.captureOnCommitCallbacks(execute=True):
            transition_vendor_order(vendor_order=vendor_order, new_status=OrderStatus.CANCELLED, note="out of stock")

    def test_cancelling_one_vendor_refunds_only_its_share(self):
        self.cancel(self.first)
        refund = PaymentRefund.objects.get()
        self.assertEqual((refund.vendor_order, refund.amount, refund.status), (self.first, self.first.amount_due, RefundStatus.SUCCEEDED))
        self.assertEqual(self.stripe.refunds[refund.external_id]["amount"], to_minor(self.first.amount_due))
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, PaymentStatus.SUCCESS)

    def test_cancelling_every_vendor_returns_exactly_what_was_paid(self):
        self.cancel(self.first)
        self.cancel(self.second)
        self.assertEqual(sum(r.amount for r in PaymentRefund.objects.all()), self.payment.amount)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, PaymentStatus.REFUNDED)

    def test_delivering_does_not_touch_cod_collection_or_refunds(self):
        for status in ("confirmed", "processing", "ready_for_dispatch", "dispatched", "delivered"):
            transition_vendor_order(vendor_order=self.first, new_status=status)
        self.assertFalse(PaymentRefund.objects.exists())
        self.assertFalse(PaymentTransaction.objects.filter(gateway_key="cod").exists())

    def test_nothing_is_sent_to_stripe_if_the_cancellation_rolls_back(self):
        from django.db import transaction

        with self.captureOnCommitCallbacks(execute=True):
            try:
                with transaction.atomic():
                    transition_vendor_order(vendor_order=self.first, new_status=OrderStatus.CANCELLED)
                    raise RuntimeError
            except RuntimeError:
                pass
        self.assertEqual(self.stripe.refund_keys, [])

    def test_refund_never_exceeds_what_is_left_on_the_payment(self):
        PaymentRefund.objects.create(payment=self.payment, amount=self.payment.amount - Decimal("5.00"), reason="goodwill", external_id="re_manual", status=RefundStatus.SUCCEEDED)
        self.cancel(self.first)
        self.assertEqual(PaymentRefund.objects.get(vendor_order=self.first).amount, Decimal("5.00"))

    def test_refused_refund_is_flagged_and_retried_with_a_new_key(self):
        self.stripe.fail["refund"] = PaymentGatewayError("charge is disputed", definitive=True)
        self.cancel(self.first)
        refund = PaymentRefund.objects.get()
        self.assertEqual(refund.status, RefundStatus.FAILED)
        self.assertIn("Refund not sent", self.alerts.call_args.kwargs["title"])
        self.first.refresh_from_db()
        self.assertEqual(self.first.status, OrderStatus.CANCELLED)

        self.stripe.fail.clear()
        self.client.force_login(get_user_model().objects.create_superuser("boss", "boss@example.com", "Pass-12345-xyz"))
        response = self.client.post(reverse("dashboard:order-refund-retry", args=[self.order.pk, refund.pk]))
        self.assertRedirects(response, reverse("dashboard:order-detail", args=[self.order.pk]), fetch_redirect_response=False)
        refund.refresh_from_db()
        self.assertEqual((refund.status, refund.attempt), (RefundStatus.SUCCEEDED, 2))
        self.assertTrue(self.stripe.refund_keys[-1].endswith("-2"))

    def test_retry_is_scoped_to_the_order_in_the_url(self):
        self.stripe.fail["refund"] = PaymentGatewayError("no", definitive=True)
        self.cancel(self.first)
        self.client.force_login(get_user_model().objects.create_superuser("boss", "boss@example.com", "Pass-12345-xyz"))
        refund = PaymentRefund.objects.get()
        response = self.client.post(reverse("dashboard:order-refund-retry", args=[self.order.pk + 999, refund.pk]))
        self.assertEqual(response.status_code, 404)

    def test_retry_needs_a_staff_login(self):
        self.stripe.fail["refund"] = PaymentGatewayError("no", definitive=True)
        self.cancel(self.first)
        self.client.force_login(self.vendor.user)
        response = self.client.post(reverse("dashboard:order-refund-retry", args=[self.order.pk, PaymentRefund.objects.get().pk]))
        self.assertEqual(response.status_code, 403)

    def test_unanswered_refund_is_not_sent_twice(self):
        self.stripe.fail["refund"] = PaymentGatewayError("connection reset")
        self.cancel(self.first)
        refund = PaymentRefund.objects.get()
        self.assertEqual(refund.status, RefundStatus.PENDING)
        # ... but the request had in fact reached Stripe
        self.stripe.refunds["re_lost"] = {
            "id": "re_lost", "status": "succeeded", "amount": to_minor(refund.amount),
            "payment_intent": self.payment.external_transaction_id, "metadata": {"refund_id": str(refund.pk)},
        }
        self.stripe.fail.clear()
        PaymentRefund.objects.update(created_at=timezone.now() - timedelta(hours=1))
        with self.captureOnCommitCallbacks(execute=True):
            reconcile()
        refund.refresh_from_db()
        self.assertEqual((refund.external_id, refund.status), ("re_lost", RefundStatus.SUCCEEDED))
        self.assertEqual(self.stripe.refund_keys, [])

    def test_pending_refund_that_later_fails(self):
        self.stripe.refund_status = "pending"
        self.cancel(self.first)
        refund = PaymentRefund.objects.get()
        self.assertEqual(refund.status, RefundStatus.PENDING)
        self.stripe.refunds[refund.external_id].update(status="failed", failure_reason="expired_or_canceled_card")
        self.assertEqual(self.event("refund.failed", refund.external_id).status_code, 200)
        refund.refresh_from_db()
        self.assertEqual(refund.status, RefundStatus.FAILED)
        self.assertIn("Refund failed", self.alerts.call_args.kwargs["title"])

    def test_refund_made_in_the_stripe_dashboard_is_mirrored_once(self):
        self.stripe.refunds["re_dash"] = {
            "id": "re_dash", "status": "succeeded", "amount": to_minor(self.payment.amount),
            "payment_intent": self.payment.external_transaction_id, "metadata": {},
        }
        self.event("refund.created", "re_dash")
        self.event("refund.updated", "re_dash")
        refund = PaymentRefund.objects.get()
        self.assertEqual(refund.amount, self.payment.amount)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, PaymentStatus.REFUNDED)
        # a later cancellation has nothing left to give back
        self.cancel(self.first)
        self.assertEqual(PaymentRefund.objects.count(), 1)

    def test_dispute_is_recorded_and_staff_alerted_once(self):
        self.stripe.disputes["dp_1"] = {"id": "dp_1", "status": "needs_response", "reason": "fraudulent", "amount": 1000, "payment_intent": self.payment.external_transaction_id}
        self.alerts.reset_mock()
        self.event("charge.dispute.created", "dp_1")
        self.stripe.disputes["dp_1"]["status"] = "under_review"
        self.event("charge.dispute.updated", "dp_1")
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.metadata["dispute"]["status"], "under_review")
        self.assertEqual(self.alerts.call_count, 1)

    def test_dashboard_order_page_shows_the_refund(self):
        self.cancel(self.first)
        self.client.force_login(get_user_model().objects.create_superuser("boss", "boss@example.com", "Pass-12345-xyz"))
        response = self.client.get(reverse("dashboard:order-detail", args=[self.order.pk]))
        self.assertContains(response, f"{self.first.reference} was cancelled")


class EventsAheadOfTheConfirmationTests(StripeTestCase):
    """Stripe does not order events: a dispute or refund can be delivered before we know the payment succeeded."""

    def setUp(self):
        super().setUp()
        self.order, self.payment = self.start()
        self.stripe.pay(self.payment.external_intent_id)
        self.intent = f"pi_{self.payment.external_intent_id}"

    def test_dispute_delivered_before_the_completed_event(self):
        self.stripe.disputes["dp_early"] = {"id": "dp_early", "status": "needs_response", "reason": "fraudulent", "amount": 1000, "payment_intent": self.intent}
        self.assertEqual(self.event("charge.dispute.created", "dp_early").status_code, 200)
        self.order.refresh_from_db()
        self.payment.refresh_from_db()
        self.assertEqual(self.order.order_status, OrderStatus.PENDING)
        self.assertEqual(self.payment.metadata["dispute"]["id"], "dp_early")
        self.assertTrue(any("Chargeback" in c.kwargs["title"] for c in self.alerts.call_args_list))

        self.pay(self.payment)
        self.assertEqual(self.stock(), 18)
        self.announced.assert_called_once_with(self.order.pk)

    def test_refund_delivered_before_the_completed_event(self):
        self.stripe.refunds["re_early"] = {"id": "re_early", "status": "succeeded", "amount": 1000, "payment_intent": self.intent, "metadata": {}}
        self.assertEqual(self.event("refund.created", "re_early").status_code, 200)
        refund = PaymentRefund.objects.get()
        self.assertEqual((refund.payment_id, refund.amount), (self.payment.pk, Decimal("10.00")))

    def test_dispute_on_a_charge_that_is_not_from_this_shop_is_acknowledged(self):
        self.stripe.disputes["dp_other"] = {"id": "dp_other", "status": "needs_response", "reason": "general", "amount": 1000, "payment_intent": "pi_elsewhere"}
        self.assertEqual(self.event("charge.dispute.created", "dp_other").status_code, 200)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, PaymentStatus.PENDING)


class MarketplaceCouponRefundTests(StripeTestCase):
    def test_refunds_follow_what_each_vendor_order_was_actually_charged(self):
        second_vendor = make_vendor(slug="coupon-shop-two")
        second_product = make_product(second_vendor, price="33.33", stock=5)
        CartItem.objects.create(cart=self.cart, product=second_product, quantity=1, unit_price_at_add=second_product.base_price)
        Coupon.objects.create(code="ALL25", vendor=None, discount_type="fixed", value=Decimal("25"))
        self.cart.coupon_code = "ALL25"
        self.cart.save()
        order, payment = self.start()
        self.pay(payment)
        for vendor_order in VendorOrder.objects.filter(order=order):
            with self.captureOnCommitCallbacks(execute=True):
                transition_vendor_order(vendor_order=vendor_order, new_status=OrderStatus.CANCELLED)
            self.assertEqual(vendor_order.payment_refund.amount, vendor_order.amount_due)
        self.assertEqual(sum(to_minor(r.amount) for r in PaymentRefund.objects.all()), self.stripe.sessions[payment.external_intent_id]["amount_total"])


class CashOnDeliveryIsUnaffectedTests(StripeTestCase):
    def test_cancelling_a_cod_order_creates_no_refund(self):
        order = place_cod_order(self.cart)
        transition_vendor_order(vendor_order=order.vendor_orders.get(), new_status=OrderStatus.CANCELLED)
        self.assertFalse(PaymentRefund.objects.exists())
        self.assertTrue(order.is_cash_on_delivery)


class EmailTests(StripeTestCase):
    def test_emails_for_a_paid_order_never_ask_for_cash(self):
        order, payment = self.start()
        self.pay(payment)
        with patch.object(notification_tasks, "send_email") as send:
            notification_tasks.dispatch_order_confirmation_notification(order_id=order.pk)
            notification_tasks.dispatch_vendor_new_order_notification(order_id=order.pk)
        customer, vendor = [call.kwargs["message"] for call in send.call_args_list]
        self.assertIn("paid by card", customer)
        self.assertNotIn("Cash on Delivery", customer)
        self.assertIn("do not collect any money", vendor)
        self.assertNotIn("Cash to collect", vendor)

    def test_vendor_portal_says_collect_nothing(self):
        order, payment = self.start()
        self.pay(payment)
        self.client.force_login(self.vendor.user)
        response = self.client.get(reverse("vendors:portal-order-detail", args=[order.vendor_orders.get().pk]))
        self.assertContains(response, "do not collect any money on delivery")
        self.assertNotContains(response, "Cash to collect")


class ReconcileTests(StripeTestCase):
    def setUp(self):
        super().setUp()
        self.order, self.payment = self.start()

    def age(self, minutes):
        PaymentTransaction.objects.update(created_at=timezone.now() - timedelta(minutes=minutes))

    def run_command(self):
        with self.captureOnCommitCallbacks(execute=True):
            call_command("reconcile_payments", stdout=StringIO())
        self.order.refresh_from_db()

    def test_paid_without_webhook_or_return_visit(self):
        self.stripe.pay(self.payment.external_intent_id)
        self.age(5)
        self.run_command()
        self.assertEqual(self.order.order_status, OrderStatus.PENDING)

    def test_a_page_the_customer_may_still_be_on_is_left_alone(self):
        self.age(10)
        self.run_command()
        self.assertEqual(self.order.order_status, OrderStatus.AWAITING_PAYMENT)
        self.assertEqual(self.stripe.sessions[self.payment.external_intent_id]["status"], "open")

    def test_abandoned_is_closed(self):
        self.age(60)
        self.run_command()
        self.assertEqual(self.order.order_status, OrderStatus.PAYMENT_FAILED)
        self.assertEqual(self.stripe.sessions[self.payment.external_intent_id]["status"], "expired")
