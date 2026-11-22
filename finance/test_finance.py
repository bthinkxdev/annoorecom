"""Commission rules (dynamic, overridable), settlements, and audit of configuration / financial changes."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from core.models import AuditLog
from finance.models import CommissionEntry, CommissionRule, LedgerEntry, Settlement
from finance.services import (
    FinanceError,
    calculate_commission,
    get_outstanding_balance,
    get_vendor_earnings,
    post_adjustment,
    record_settlement,
    resolve_commission_rule,
)
from orders.models import OrderStatus
from orders.services import transition_vendor_order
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


class RulePrecedenceTests(TestCase):
    def setUp(self):
        self.v1 = make_vendor(slug="rule-v1")
        self.v2 = make_vendor(slug="rule-v2")
        self.cat_a = make_category("Cat A")
        self.cat_b = make_category("Cat B")
        self.global_rule = CommissionRule.objects.get(scope="global")  # seeded 10%

    def mk(self, scope, rate, **kw):
        rule = CommissionRule(scope=scope, commission_type=kw.pop("commission_type", "percent"), rate=Decimal(rate), **kw)
        rule.full_clean()
        rule.save()
        return rule

    def test_global_default_applies_when_nothing_else_matches(self):
        self.assertEqual(resolve_commission_rule(vendor=self.v1, category=self.cat_a), self.global_rule)

    def test_category_beats_global(self):
        cat_rule = self.mk("category", "15", category=self.cat_a)
        self.assertEqual(resolve_commission_rule(vendor=self.v1, category=self.cat_a), cat_rule)
        self.assertEqual(resolve_commission_rule(vendor=self.v1, category=self.cat_b), self.global_rule)

    def test_vendor_beats_category(self):
        self.mk("category", "15", category=self.cat_a)
        vendor_rule = self.mk("vendor", "8", vendor=self.v1)
        self.assertEqual(resolve_commission_rule(vendor=self.v1, category=self.cat_a), vendor_rule)
        self.assertEqual(resolve_commission_rule(vendor=self.v2, category=self.cat_a).scope, "category")

    def test_vendor_and_category_is_most_specific(self):
        self.mk("vendor", "8", vendor=self.v1)
        both = self.mk("vendor_category", "5", vendor=self.v1, category=self.cat_a)
        self.assertEqual(resolve_commission_rule(vendor=self.v1, category=self.cat_a), both)
        self.assertEqual(resolve_commission_rule(vendor=self.v1, category=self.cat_b).scope, "vendor")

    def test_child_category_inherits_parent_category_rule(self):
        from catalog.models import Category

        child = Category.objects.create(name="Child", slug="child", parent=self.cat_a)
        rule = self.mk("category", "12", category=self.cat_a)
        self.assertEqual(resolve_commission_rule(vendor=self.v1, category=child), rule)

    def test_inactive_rules_are_ignored(self):
        self.mk("vendor", "8", vendor=self.v1, is_active=False)
        self.assertEqual(resolve_commission_rule(vendor=self.v1, category=self.cat_a), self.global_rule)

    def test_validation_scope_target_and_duplicates(self):
        with self.assertRaises(ValidationError):
            CommissionRule(scope="vendor", commission_type="percent", rate=Decimal("5")).full_clean()
        with self.assertRaises(ValidationError):
            CommissionRule(scope="global", commission_type="percent", rate=Decimal("101")).full_clean()
        with self.assertRaises(ValidationError):
            CommissionRule(scope="global", commission_type="percent", rate=Decimal("5")).full_clean()  # one active global already


class CalculationTests(TestCase):
    def test_percent_applies_to_net_amount(self):
        rule = CommissionRule(commission_type="percent", rate=Decimal("12.5"))
        self.assertEqual(calculate_commission(rule=rule, net_amount=Decimal("200.00"), quantity=3), Decimal("25.00"))

    def test_fixed_per_unit_multiplies_by_quantity(self):
        rule = CommissionRule(commission_type="fixed_per_unit", rate=Decimal("2.50"))
        self.assertEqual(calculate_commission(rule=rule, net_amount=Decimal("999.00"), quantity=4), Decimal("10.00"))

    def test_no_rule_means_no_commission(self):
        self.assertEqual(calculate_commission(rule=None, net_amount=Decimal("100"), quantity=1), Decimal("0.00"))

    def test_rounding_is_half_up_to_the_fils(self):
        rule = CommissionRule(commission_type="percent", rate=Decimal("7.5"))
        self.assertEqual(calculate_commission(rule=rule, net_amount=Decimal("0.07"), quantity=1), Decimal("0.01"))


class HistoryIsNeverRewrittenTests(TestCase):
    def test_changing_the_rate_affects_new_orders_only(self):
        vendor = make_vendor(slug="hist-v", prices_include_vat=False)
        product = make_product(vendor, price="100.00", stock=20)
        old = place_cod_order(make_cart([(product, 1)]))
        old_entry = CommissionEntry.objects.get(vendor_order__order=old)
        self.assertEqual(old_entry.amount, Decimal("10.00"))

        rule = CommissionRule.objects.get(scope="global")
        rule.rate = Decimal("20.0000")
        rule.save()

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

    def test_category_override_changes_what_a_vendor_pays(self):
        vendor = make_vendor(slug="ovr-v", prices_include_vat=False)
        cat = make_category("Premium")
        product = make_product(vendor, price="100.00", stock=5, category=cat)
        rule = CommissionRule(scope="category", category=cat, commission_type="fixed_per_unit", rate=Decimal("3.00"))
        rule.full_clean()
        rule.save()
        order = place_cod_order(make_cart([(product, 2)]))
        self.assertEqual(CommissionEntry.objects.get(vendor_order__order=order).amount, Decimal("6.00"))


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
    def test_commission_rule_changes_are_logged_with_before_and_after(self):
        rule = CommissionRule.objects.get(scope="global")
        rule.rate = Decimal("12.0000")
        rule.save()
        entry = AuditLog.objects.filter(category="config", action="commission_rule.updated").latest("id")
        self.assertEqual(entry.changes["rate"], {"from": "10.0000", "to": "12.0000"})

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
