"""Vendor-based commission, settlements, and audit of configuration / financial changes."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.test import TestCase

from core.models import AuditLog
from finance.models import CommissionEntry, LedgerEntry, Settlement
from finance.services import (
    FinanceError,
    calculate_commission,
    get_outstanding_balance,
    get_vendor_earnings,
    post_adjustment,
    record_settlement,
)
from orders.models import OrderStatus
from orders.services import transition_vendor_order
from vendors.models import Vendor
from vendors.services import set_commission
from vendors.testing import make_cart, make_category, make_product, make_vendor, place_cod_order

FULL = (
    OrderStatus.CONFIRMED,
    OrderStatus.PROCESSING,
    OrderStatus.READY_FOR_DISPATCH,
    OrderStatus.DISPATCHED,
    OrderStatus.DELIVERED,
)


def deliver(vendor_order):
    for status in FULL:
        transition_vendor_order(vendor_order=vendor_order, new_status=status)


class CalculationTests(TestCase):
    def test_percent_applies_to_net_amount(self):
        vendor = make_vendor(slug="calc-pct", commission_type="percent", commission_rate=Decimal("12.5"))
        self.assertEqual(calculate_commission(vendor=vendor, net_amount=Decimal("200.00"), quantity=3), Decimal("25.00"))

    def test_fixed_per_unit_multiplies_by_quantity(self):
        vendor = make_vendor(slug="calc-fix", commission_type="fixed_per_unit", commission_rate=Decimal("2.50"))
        self.assertEqual(calculate_commission(vendor=vendor, net_amount=Decimal("999.00"), quantity=4), Decimal("10.00"))

    def test_vendor_without_a_rate_owes_nothing(self):
        vendor = make_vendor(slug="calc-none", status="pending", commission_rate=None)
        self.assertEqual(calculate_commission(vendor=vendor, net_amount=Decimal("100"), quantity=1), Decimal("0.00"))

    def test_rounding_is_half_up_to_the_fils(self):
        vendor = make_vendor(slug="calc-round", commission_rate=Decimal("7.5"))
        self.assertEqual(calculate_commission(vendor=vendor, net_amount=Decimal("0.07"), quantity=1), Decimal("0.01"))


class VendorCommissionDatabaseRulesTests(TestCase):
    def test_database_rejects_negative_and_over_100_percent_rates(self):
        vendor = make_vendor(slug="db-rules")
        for kind, rate in (("percent", "101"), ("percent", "-1"), ("fixed_per_unit", "-0.5")):
            with self.subTest(kind=kind, rate=rate), self.assertRaises(IntegrityError), transaction.atomic():
                Vendor.objects.filter(pk=vendor.pk).update(commission_type=kind, commission_rate=Decimal(rate))

    def test_an_approved_vendor_must_have_a_commission(self):
        vendor = make_vendor(slug="db-active", status="pending", commission_rate=None)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Vendor.objects.filter(pk=vendor.pk).update(status="active")


class HistoryIsNeverRewrittenTests(TestCase):
    def test_changing_the_rate_affects_new_orders_only(self):
        vendor = make_vendor(slug="hist-v", prices_include_vat=False)
        product = make_product(vendor, price="100.00", stock=20)
        old = place_cod_order(make_cart([(product, 1)]))
        old_entry = CommissionEntry.objects.get(vendor_order__order=old)
        self.assertEqual(old_entry.amount, Decimal("10.00"))

        vendor.commission_rate = Decimal("20.0000")
        vendor.save()

        new = place_cod_order(make_cart([(product, 1)]))
        new_entry = CommissionEntry.objects.get(vendor_order__order=new)
        old_entry.refresh_from_db()
        self.assertEqual(new_entry.amount, Decimal("20.00"))
        self.assertEqual(old_entry.amount, Decimal("10.00"))        # untouched
        self.assertEqual(old_entry.rate, Decimal("10.0000"))
        # and delivering the old order still earns the old amount
        deliver(old.vendor_orders.get())
        old_entry.refresh_from_db()
        self.assertEqual((old_entry.status, old_entry.amount), ("earned", Decimal("10.00")))

    def test_fixed_per_unit_vendor_pays_per_item_regardless_of_price(self):
        vendor = make_vendor(slug="ovr-v", prices_include_vat=False, commission_type="fixed_per_unit", commission_rate=Decimal("3.00"))
        product = make_product(vendor, price="100.00", stock=5)
        order = place_cod_order(make_cart([(product, 2)]))
        self.assertEqual(CommissionEntry.objects.get(vendor_order__order=order).amount, Decimal("6.00"))

    def test_each_vendor_pays_its_own_rate_whatever_the_category(self):
        cheap = make_vendor(slug="rate-5", prices_include_vat=False, commission_rate=Decimal("5"))
        dear = make_vendor(slug="rate-15", prices_include_vat=False, commission_rate=Decimal("15"))
        cat = make_category("Same Category")
        a = place_cod_order(make_cart([(make_product(cheap, price="100.00", stock=5, category=cat), 1)]))
        b = place_cod_order(make_cart([(make_product(dear, price="100.00", stock=5, category=cat), 1)]))
        self.assertEqual(CommissionEntry.objects.get(vendor_order__order=a).amount, Decimal("5.00"))
        self.assertEqual(CommissionEntry.objects.get(vendor_order__order=b).amount, Decimal("15.00"))


class SettlementTests(TestCase):
    def setUp(self):
        self.vendor = make_vendor(slug="settle-v", prices_include_vat=False, delivery_charge=Decimal("0.00"))
        self.product = make_product(self.vendor, price="100.00", stock=50)
        order = place_cod_order(make_cart([(self.product, 10)]))   # net 1000 + VAT 50 = 1050 ; commission 100
        deliver(order.vendor_orders.get())
        self.staff = None

    def test_outstanding_balance_is_sales_minus_commission(self):
        self.assertEqual(get_outstanding_balance(vendor=self.vendor), Decimal("950.00"))

    def test_settlement_reduces_balance_and_records_everything(self):
        s = record_settlement(vendor=self.vendor, amount="400.00", payment_method="bank_transfer",
                              payment_date=date(2026, 11, 20), transaction_reference="TRX-9", notes="Nov batch")
        self.assertEqual(get_outstanding_balance(vendor=self.vendor), Decimal("550.00"))
        self.assertEqual((s.transaction_reference, s.notes), ("TRX-9", "Nov batch"))
        summary = get_vendor_earnings(vendor=self.vendor)
        self.assertEqual((summary["settled"], summary["outstanding"]), (Decimal("400.00"), Decimal("550.00")))

    def test_cannot_settle_more_than_outstanding(self):
        with self.assertRaises(FinanceError):
            record_settlement(vendor=self.vendor, amount="950.01", payment_method="cash", payment_date=date.today())
        self.assertEqual(Settlement.objects.count(), 0)

    def test_cannot_settle_zero_or_negative(self):
        for amount in ("0", "-5"):
            with self.assertRaises(FinanceError):
                record_settlement(vendor=self.vendor, amount=amount, payment_method="cash", payment_date=date.today())

    def test_full_settlement_brings_balance_to_zero(self):
        record_settlement(vendor=self.vendor, amount="950.00", payment_method="cash", payment_date=date.today())
        self.assertEqual(get_outstanding_balance(vendor=self.vendor), Decimal("0.00"))

    def test_settlements_are_immutable(self):
        s = record_settlement(vendor=self.vendor, amount="10.00", payment_method="cash", payment_date=date.today())
        s.amount = Decimal("1.00")
        with self.assertRaises(RuntimeError):
            s.save()
        with self.assertRaises(RuntimeError):
            s.delete()

    def test_settlement_and_adjustment_are_audited(self):
        record_settlement(vendor=self.vendor, amount="10.00", payment_method="cash", payment_date=date.today())
        post_adjustment(vendor=self.vendor, amount="-5.00", note="Damaged goods")
        self.assertTrue(AuditLog.objects.filter(category="financial", action="settlement.recorded").exists())
        entry = AuditLog.objects.get(action="ledger.adjustment")
        self.assertEqual(entry.changes["note"], "Damaged goods")
        self.assertEqual(get_outstanding_balance(vendor=self.vendor), Decimal("935.00"))

    def test_adjustment_requires_a_reason_and_amount(self):
        with self.assertRaises(FinanceError):
            post_adjustment(vendor=self.vendor, amount="5.00", note=" ")
        with self.assertRaises(FinanceError):
            post_adjustment(vendor=self.vendor, amount="0", note="x")


class ConfigurationAuditTests(TestCase):
    def test_vendor_commission_changes_are_logged_with_before_and_after(self):
        vendor = make_vendor(slug="audit-comm", commission_rate=Decimal("10"))
        set_commission(vendor=vendor, commission_type="percent", commission_rate="12", actor=None)
        entry = AuditLog.objects.filter(action="vendor.updated", object_id=str(vendor.pk)).latest("id")
        self.assertEqual(entry.changes["commission_rate"], {"from": "10.0000", "to": "12.0000"})

    def test_site_setting_changes_are_logged(self):
        from core.services import get_site_settings

        site = get_site_settings()
        site.vat_rate_percent = Decimal("7.00")
        site.reservation_minutes = 20
        site.save()
        entry = AuditLog.objects.filter(action="site_settings.updated").latest("id")
        self.assertIn("vat_rate_percent", entry.changes)
        self.assertEqual(entry.changes["reservation_minutes"]["to"], 20)

    def test_vendor_policy_changes_are_logged(self):
        vendor = make_vendor(slug="audit-v", approval_mode="manual")
        from vendors.services import set_approval_mode

        set_approval_mode(vendor=vendor, mode="auto", actor=None)
        entry = AuditLog.objects.filter(action="vendor.updated", object_id=str(vendor.pk)).latest("id")
        self.assertEqual(entry.changes["approval_mode"], {"from": "manual", "to": "auto"})

    def test_audit_rows_cannot_be_edited_or_deleted(self):
        entry = AuditLog.objects.create(category="config", action="x.y")
        entry.action = "tampered"
        with self.assertRaises(RuntimeError):
            entry.save()
        with self.assertRaises(RuntimeError):
            entry.delete()

    def test_actor_and_ip_come_from_the_request(self):
        from django.contrib.auth import get_user_model
        from django.urls import reverse

        admin = get_user_model().objects.create_superuser("root", "root@example.com", "Pass-12345-xyz")
        self.client.force_login(admin)
        from core.services import get_site_settings

        data = {
            "site_name": "Annoor", "primary_color": "#0369A1", "secondary_color": "#0B1220", "font_family": "Inter",
            "legal_name": "ANNOOR E-COM CREATIONS TRADING LLC", "vat_rate_percent": "6", "reservation_minutes": "15", "cod_enabled": "on",
        }
        self.client.post(reverse("dashboard:settings"), data, REMOTE_ADDR="10.1.2.3")
        entry = AuditLog.objects.filter(action="site_settings.updated").latest("id")
        self.assertEqual(entry.actor, admin)
        self.assertEqual(entry.ip_address, "10.1.2.3")
        self.assertEqual(get_site_settings().vat_rate_percent, Decimal("6.00"))
