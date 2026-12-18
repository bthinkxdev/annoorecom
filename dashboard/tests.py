"""Tests for the dashboard app.

Access control, CRUD flows, and report views are exercised here. Add cases
under a tests/ package as coverage grows (see scripts/scaffold_apps.py).
"""

from __future__ import annotations

from vendors.testing import house_vendor

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from accounts.services import register_customer_email
from cart.models import Cart, CartItem
from catalog.models import Category, Product
from checkout.services import create_checkout_session, place_order
from core.models import Currency
from dashboard.forms import ProductVariantForm, ProductVariantFormSet
from orders.models import Order, OrderStatus
from payments.models import PaymentStatus, PaymentTransaction
from payments.services import confirm_payment_success


class OrderAddressUpdateViewTests(TestCase):
    """dashboard:order-address-update — the previously-missing address edit."""

    def setUp(self) -> None:
        self.staff_user = User.objects.create_superuser(
            username="dash-admin-addr", email="dash-admin-addr@example.com", password="testpass12345"
        )
        self.client.force_login(self.staff_user)

        self.currency, _ = Currency.objects.get_or_create(
            code="INR",
            defaults={"symbol": "₹", "exchange_rate_to_base": "1.00000000", "is_default": True},
        )
        self.profile = register_customer_email(
            email="dash-addr-test@example.com", password="testpass12345", name="Dash Addr Test"
        )
        self.editable_order = Order.objects.create(
            customer_profile=self.profile,
            order_number="#ADDR-EDITABLE",
            idempotency_key="addr-editable",
            order_status=OrderStatus.PENDING,
            subtotal="500.00",
            total_amount="500.00",
            currency=self.currency,
            delivery_address_snapshot={
                "name": "Original Name", "line1": "Old Line 1", "city": "Old City",
                "state": "Old State", "pincode": "111111",
            },
        )
        self.delivered_order = Order.objects.create(
            customer_profile=self.profile,
            order_number="#ADDR-DELIVERED",
            idempotency_key="addr-delivered",
            order_status=OrderStatus.DELIVERED,
            subtotal="500.00",
            total_amount="500.00",
            currency=self.currency,
            delivery_address_snapshot={"name": "Frozen Name", "line1": "Frozen Line 1", "city": "Frozen City"},
        )
        from orders.models import VendorOrder

        for order, status in ((self.editable_order, OrderStatus.PENDING), (self.delivered_order, OrderStatus.DELIVERED)):
            VendorOrder.objects.create(order=order, vendor=house_vendor(), reference=f"{order.order_number}-A", status=status)

    def test_editable_status_updates_snapshot(self) -> None:
        response = self.client.post(
            reverse("dashboard:order-address-update", args=[self.editable_order.pk]),
            data={"name": "New Name", "line1": "New Line 1", "city": "New City", "state": "New State", "pincode": "222222"},
        )
        self.assertRedirects(response, reverse("dashboard:order-detail", args=[self.editable_order.pk]))
        self.editable_order.refresh_from_db()
        self.assertEqual(self.editable_order.delivery_address_snapshot["line1"], "New Line 1")
        self.assertEqual(self.editable_order.delivery_address_snapshot["city"], "New City")

    def test_blocked_status_rejects_update(self) -> None:
        response = self.client.post(
            reverse("dashboard:order-address-update", args=[self.delivered_order.pk]),
            data={"name": "New Name", "line1": "New Line 1", "city": "New City"},
        )
        self.assertRedirects(response, reverse("dashboard:order-detail", args=[self.delivered_order.pk]))
        self.delivered_order.refresh_from_db()
        self.assertEqual(self.delivered_order.delivery_address_snapshot["line1"], "Frozen Line 1")


class ProductVariantHasChangedTests(TestCase):
    """
    A variant row an admin explicitly filled with legitimate-but-default-
    looking values (stock 0, threshold 5) must not be silently dropped as an
    "untouched extra" row.
    """

    def test_explicit_zero_values_count_as_changed(self) -> None:
        data = {
            "variants-0-variant_type": "",
            "variants-0-name": "",
            "variants-0-base_price": "0",
            "variants-0-mrp": "0",
            "variants-0-purchase_price": "0",
            "variants-0-sku_suffix": "",
            "variants-0-stock_quantity": "0",
            "variants-0-low_stock_threshold": "5",
        }
        form = ProductVariantForm(data, prefix="variants-0")
        self.assertTrue(form.has_changed())

    def test_fully_blank_row_is_unchanged(self) -> None:
        data = {
            "variants-0-variant_type": "",
            "variants-0-name": "",
            "variants-0-base_price": "",
            "variants-0-mrp": "",
            "variants-0-purchase_price": "",
            "variants-0-sku_suffix": "",
            "variants-0-stock_quantity": "",
            "variants-0-low_stock_threshold": "",
        }
        form = ProductVariantForm(data, prefix="variants-0")
        self.assertFalse(form.has_changed())


class ProductVariantFormSetValidationTests(TestCase):
    """Cross-row validation added to ProductVariantInlineFormSet."""

    def setUp(self) -> None:
        category = Category.objects.create(name="Formset Category", slug="formset-category")
        self.product = Product.objects.create(vendor=house_vendor(), 
            name="Formset Item",
            slug="formset-item",
            sku="SKU-FORMSET-1",
            category=category,
            base_price="100.00",
            mrp="100.00",
            purchase_price="60.00",
        )

    def _management_form(self, total: int) -> dict:
        return {
            "variants-TOTAL_FORMS": str(total),
            "variants-INITIAL_FORMS": "0",
            "variants-MIN_NUM_FORMS": "0",
            "variants-MAX_NUM_FORMS": "1000",
        }

    def _row(self, index: int, **overrides) -> dict:
        row = {
            f"variants-{index}-variant_type": "Size",
            f"variants-{index}-name": f"Variant {index}",
            f"variants-{index}-base_price": "90.00",
            f"variants-{index}-mrp": "90.00",
            f"variants-{index}-purchase_price": "50.00",
            f"variants-{index}-sku_suffix": f"SKU{index}",
            f"variants-{index}-stock_quantity": "5",
            f"variants-{index}-low_stock_threshold": "5",
        }
        for key, value in overrides.items():
            row[f"variants-{index}-{key}"] = value
        return row

    def test_duplicate_sku_suffix_rejected(self) -> None:
        data = self._management_form(2)
        data.update(self._row(0, sku_suffix="Small"))
        data.update(self._row(1, sku_suffix="small"))  # case-insensitive collision
        formset = ProductVariantFormSet(data, instance=self.product, prefix="variants")
        self.assertFalse(formset.is_valid())

    def test_variant_type_casing_normalized_to_first_seen(self) -> None:
        data = self._management_form(2)
        data.update(self._row(0, variant_type="Size"))
        data.update(self._row(1, variant_type="size", sku_suffix="SKU1"))
        formset = ProductVariantFormSet(data, instance=self.product, prefix="variants")
        self.assertTrue(formset.is_valid())
        self.assertEqual(formset.forms[1].cleaned_data["variant_type"], "Size")

    def test_only_one_default_variant_allowed(self) -> None:
        data = self._management_form(2)
        data.update(self._row(0, is_default="on"))
        data.update(self._row(1, is_default="on"))
        formset = ProductVariantFormSet(data, instance=self.product, prefix="variants")
        self.assertFalse(formset.is_valid())


class ProductFormRequiredPriceGateTests(TestCase):
    """
    ProductForm.clean() silently defaults blank base_price/mrp/purchase_price/
    stock_quantity to 0 — fine when a variant will drive those fields, but a
    variant-less product must actually require them, matching the form's own
    (previously dead) error_messages.
    """

    def setUp(self) -> None:
        self.staff_user = User.objects.create_superuser(
            username="dash-admin-price", email="dash-admin-price@example.com", password="testpass12345"
        )
        self.client.force_login(self.staff_user)
        self.category = Category.objects.create(name="Price Category", slug="price-category")

    def _base_post(self, **overrides) -> dict:
        data = {
            "name": "Priced Item",
            "sku": "SKU-PRICE-1",
            "category": str(self.category.pk),
            "vendor": str(house_vendor().pk),
            "is_store_visible": "on",
            "is_marketplace_visible": "on",
            "variants-TOTAL_FORMS": "0",
            "variants-INITIAL_FORMS": "0",
            "variants-MIN_NUM_FORMS": "0",
            "variants-MAX_NUM_FORMS": "1000",
            "images-TOTAL_FORMS": "0",
            "images-INITIAL_FORMS": "0",
            "images-MIN_NUM_FORMS": "0",
            "images-MAX_NUM_FORMS": "1000",
            "specifications-TOTAL_FORMS": "0",
            "specifications-INITIAL_FORMS": "0",
            "specifications-MIN_NUM_FORMS": "0",
            "specifications-MAX_NUM_FORMS": "1000",
        }
        data.update(overrides)
        return data

    def test_no_variants_and_blank_prices_is_rejected(self) -> None:
        response = self.client.post(reverse("dashboard:product-create-advanced"), data=self._base_post())
        self.assertEqual(response.status_code, 200)  # re-renders the form with errors
        self.assertFalse(Product.objects.filter(sku="SKU-PRICE-1").exists())

    def test_no_variants_with_prices_is_accepted(self) -> None:
        response = self.client.post(reverse("dashboard:product-create-advanced"), data=self._base_post(
            base_price="100.00", mrp="120.00", purchase_price="60.00", stock_quantity="10",
        ))
        self.assertRedirects(response, reverse("dashboard:product-list"))
        self.assertTrue(Product.objects.filter(sku="SKU-PRICE-1").exists())


class CustomerOverviewTests(TestCase):
    """Customer donut + qualifying-order count share one definition (dashboard.selectors).

    Qualifying = success_at set (online paid, or COD placed) and not cancelled/refunded.
    """

    def setUp(self) -> None:
        from django.utils import timezone

        self.now = timezone.now()
        self.currency, _ = Currency.objects.get_or_create(
            code="INR",
            defaults={"symbol": "₹", "exchange_rate_to_base": "1.00000000", "is_default": True},
        )
        self._seq = 0

    def _customer(self):
        self._seq += 1
        return register_customer_email(
            email=f"overview-{self._seq}@example.com", password="testpass12345", name=f"Overview {self._seq}"
        )

    def _order(self, profile, *, status=OrderStatus.CONFIRMED, days_ago=1, succeeded=True, at=None):
        from datetime import timedelta

        self._seq += 1
        success_at = None
        if succeeded:
            success_at = at or (self.now - timedelta(days=days_ago))
        return Order.objects.create(
            customer_profile=profile,
            order_number=f"#T{self._seq}",
            order_status=status,
            success_at=success_at,
            subtotal="100.00",
            total_amount="100.00",
            currency=self.currency,
        )

    def split(self, period="30"):
        from dashboard import selectors

        return selectors.get_customer_split(period)

    def test_single_recent_order_is_new_and_old_history_makes_returning(self):
        self._order(self._customer())
        returning = self._customer()
        self._order(returning, days_ago=100)
        self._order(returning, days_ago=2)
        result = self.split()
        self.assertEqual((result["new_count"], result["returning_count"]), (1, 1))
        self.assertEqual(result["series"], [50, 50])

    def test_two_orders_inside_period_is_returning(self):
        profile = self._customer()
        self._order(profile, days_ago=3)
        self._order(profile, days_ago=1)
        result = self.split()
        self.assertEqual((result["new_count"], result["returning_count"]), (0, 1))
        self.assertEqual(result["series"], [0, 100])

    def test_cod_placed_order_counts_immediately(self):
        self._order(self._customer(), status=OrderStatus.PENDING)
        result = self.split()
        self.assertEqual((result["new_count"], result["returning_count"]), (1, 0))

    def test_unpaid_abandoned_cancelled_and_refunded_are_excluded(self):
        self._order(self._customer(), status=OrderStatus.PENDING, succeeded=False)
        self._order(self._customer(), status=OrderStatus.CANCELLED)
        self._order(self._customer(), status=OrderStatus.CANCELLED)
        result = self.split()
        self.assertEqual((result["new_count"], result["returning_count"]), (0, 0))
        self.assertEqual(result["series"], [0, 0])

    def test_cancelled_order_does_not_make_customer_returning(self):
        profile = self._customer()
        self._order(profile, days_ago=5)
        self._order(profile, status=OrderStatus.CANCELLED, days_ago=2)
        result = self.split()
        self.assertEqual((result["new_count"], result["returning_count"]), (1, 0))

    def test_customer_with_no_orders_or_only_old_orders_is_excluded_from_period(self):
        self._customer()
        self._order(self._customer(), days_ago=100)
        self._order(self._customer(), days_ago=1)
        result = self.split("30")
        self.assertEqual((result["new_count"], result["returning_count"]), (1, 0))
        self.assertEqual(result["series"], [100, 0])

    def test_all_time_period_uses_lifetime_order_count(self):
        self._order(self._customer(), days_ago=400)
        repeat = self._customer()
        self._order(repeat, days_ago=500)
        self._order(repeat, days_ago=300)
        result = self.split("all")
        self.assertEqual((result["new_count"], result["returning_count"]), (1, 1))

    def test_percentages_always_total_100(self):
        self._order(self._customer())
        for _ in range(2):
            profile = self._customer()
            self._order(profile, days_ago=100)
            self._order(profile, days_ago=1)
        result = self.split()
        self.assertEqual(result["series"], [33, 67])
        self.assertEqual(sum(result["series"]), 100)

    def test_period_start_boundary_uses_local_midnight(self):
        from datetime import timedelta

        from dashboard import selectors

        start = selectors.customer_period_start("30")
        self.assertEqual(timezone_local_time(start), (0, 0, 0))
        self._order(self._customer(), at=start)  # exactly at the boundary: inside
        before = self._customer()
        self._order(before, at=start - timedelta(seconds=1))  # one second earlier: outside
        result = self.split("30")
        self.assertEqual((result["new_count"], result["returning_count"]), (1, 0))

    def test_invalid_period_falls_back_to_30_days(self):
        from dashboard import selectors

        self.assertEqual(selectors.resolve_customer_period("bogus"), "30")
        self.assertEqual(selectors.resolve_customer_period(None), "30")
        self.assertEqual(selectors.resolve_customer_period("all"), "all")

    def test_counts_use_the_same_qualifying_definition(self):
        from dashboard import selectors

        buyer = self._customer()
        self._order(buyer, days_ago=2)
        self._order(buyer, days_ago=100)
        self._order(buyer, status=OrderStatus.PENDING, days_ago=1)
        self._order(buyer, status=OrderStatus.PENDING, succeeded=False)
        self._order(buyer, status=OrderStatus.CANCELLED, days_ago=1)
        self._customer()  # registered, never bought

        counts = selectors.get_dashboard_counts("30")
        self.assertEqual(counts["qualifying_order_count"], 2)
        self.assertEqual(counts["qualifying_order_count_all_time"], 3)
        self.assertEqual(counts["registered_customer_count"], 2)

    def test_home_view_renders_each_period_with_new_labels(self):
        staff = User.objects.create_superuser(username="ov-admin", email="ov@example.com", password="testpass12345")
        self.client.force_login(staff)
        for period in ("7", "30", "90", "all", "bogus"):
            response = self.client.get(reverse("dashboard:home"), {"period": period})
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, "Registered customers")
            self.assertContains(response, "Qualifying orders")
        default = self.client.get(reverse("dashboard:home"))
        self.assertEqual(default.context["customer_period"], "30")


def timezone_local_time(value):
    from django.utils import timezone

    local = timezone.localtime(value)
    return (local.hour, local.minute, local.second)


class DynamicContactPhoneTests(TestCase):
    """The phone entered in dashboard Settings is the only one the storefront shows."""

    PAGES = (
        "cms:homepage",
        "core:contact-us",
        "core:about-us",
        "core:privacy-policy",
        "core:shipping-policy",
        "core:terms-of-service",
    )

    def _save_settings(self, **overrides):
        from core.services import get_site_settings
        from dashboard.forms import SiteSettingsForm

        data = {
            "site_name": "Annoor",
            "primary_color": "#0369A1",
            "secondary_color": "#0B1220",
            "font_family": "Inter, sans-serif",
            "legal_name": "ANNOOR E-COM CREATIONS TRADING LLC", "vat_rate_percent": "5",
            "reservation_minutes": "15",
            "cod_enabled": "on",
            **overrides,
        }
        form = SiteSettingsForm(data, instance=get_site_settings())
        self.assertTrue(form.is_valid(), form.errors)
        form.save()

    def test_every_page_shows_the_saved_number_and_no_hardcoded_one(self):
        self._save_settings(contact_phone="+91 90000 11111", whatsapp_number="+919000022222")
        for name in self.PAGES:
            html = self.client.get(reverse(name)).content.decode()
            self.assertIn('href="tel:+919000011111"', html, name)
            self.assertIn("+91 90000 11111", html, name)
            self.assertNotIn("9961170396", html, name)
            self.assertNotIn("503131065", html, name)
        # WhatsApp float uses the WhatsApp number, not the contact phone
        self.assertIn("https://wa.me/919000022222", self.client.get(reverse("cms:homepage")).content.decode())

    def test_changing_the_number_updates_all_pages(self):
        self._save_settings(contact_phone="+919000011111")
        self._save_settings(contact_phone="+919333344444")
        for name in self.PAGES:
            html = self.client.get(reverse(name)).content.decode()
            self.assertIn("tel:+919333344444", html, name)
            self.assertNotIn("9000011111", html, name)

    def test_falls_back_to_whatsapp_number_when_phone_blank(self):
        self._save_settings(contact_phone="", whatsapp_number="+919777788888")
        html = self.client.get(reverse("core:contact-us")).content.decode()
        self.assertIn("tel:+919777788888", html)

    def test_no_numbers_configured_renders_no_phone_links(self):
        self._save_settings(contact_phone="", whatsapp_number="")
        for name in self.PAGES:
            html = self.client.get(reverse(name)).content.decode()
            self.assertNotIn("tel:", html, name)
            self.assertNotIn("wa.me", html, name)

    def test_invalid_phone_is_rejected(self):
        from dashboard.forms import SiteSettingsForm

        for bad in ("abc", "12", "+91 98-76x", "9+8765432101"):
            form = SiteSettingsForm(
                {
                    "site_name": "Annoor", "primary_color": "#0369A1", "secondary_color": "#0B1220",
                    "font_family": "Inter", "legal_name": "ANNOOR E-COM CREATIONS TRADING LLC", "vat_rate_percent": "5", "reservation_minutes": "15", "cod_enabled": "on",
                    "contact_phone": bad,
                }
            )
            self.assertFalse(form.is_valid(), bad)
            self.assertIn("contact_phone", form.errors)


class OrderListRowLinkTests(TestCase):
    """The admin orders list opens an order by tapping its row; the checkbox and the invoice button still work on their own."""

    def test_each_row_is_one_link_to_the_order_with_controls_lifted_above_it(self):
        from vendors.testing import make_cart, make_product, make_vendor, place_cod_order

        order = place_cod_order(make_cart([(make_product(make_vendor(slug="row-link-v")), 1)]))
        self.client.force_login(User.objects.create_superuser("row-link-admin", "row-link-admin@example.com", "testpass12345"))
        html = self.client.get(reverse("dashboard:order-list")).content.decode()
        detail = reverse("dashboard:order-detail", args=[order.pk])
        self.assertIn('<tr class="row-link position-relative">', html)
        self.assertEqual(html.count(f'href="{detail}"'), 1)
        self.assertIn(f'class="stretched-link" href="{detail}"', html)
        self.assertNotIn("ti-eye", html)
        self.assertIn(reverse("dashboard:order-invoice", args=[order.pk]), html)
        self.assertRegex(html, r'class="[^"]*order-checkbox position-relative z-2[^"]*"')
        self.assertRegex(html, r'class="btn btn-sm btn-light position-relative z-2"[^>]*title="Invoice"')


class RowLinkListTests(TestCase):
    """Admin lists open a record by tapping its row; the buttons and switches inside a row keep working on their own."""

    ROW = '<tr class="row-link position-relative">'

    def setUp(self):
        from catalog.models import Brand
        from vendors.testing import make_cart, make_product, make_vendor, place_cod_order

        self.vendor = make_vendor(slug="rl-list-v")
        self.product = make_product(self.vendor)
        self.brand = Brand.objects.create(name="RL Brand", slug="rl-brand")
        self.order = place_cod_order(make_cart([(self.product, 1)]))
        self.admin = User.objects.create_superuser("rl-list-admin", "rl-list-admin@example.com", "testpass12345")
        self.client.force_login(self.admin)

    def _html(self, name, *args):
        return self.client.get(reverse(name, args=args)).content.decode()

    def test_vendors_list_opens_the_vendor_and_keeps_the_edit_button(self):
        html = self._html("dashboard:vendor-list")
        detail = reverse("dashboard:vendor-detail", args=[self.vendor.pk])
        self.assertIn(self.ROW, html)
        self.assertEqual(html.count(f'href="{detail}"'), 1)
        self.assertIn(f'href="{detail}" class="fw-semibold stretched-link"', html)
        self.assertNotIn("ti-eye", html)
        self.assertRegex(html, r'class="btn btn-sm btn-light position-relative z-2" title="Edit" href="[^"]+/edit/"')

    def test_generic_lists_open_the_edit_page_and_keep_edit_and_delete(self):
        html = self._html("dashboard:brand-list")
        edit = reverse("dashboard:brand-update", args=[self.brand.pk])
        self.assertIn(self.ROW, html)
        self.assertIn(f'<a class="stretched-link text-reset" href="{edit}">', html)
        self.assertNotIn("ti-eye", html)
        self.assertRegex(html, r'title="Edit"')
        self.assertRegex(html, r'text-danger position-relative z-2" title="Delete"')

    def test_product_list_opens_the_product_and_lifts_the_switch_and_buttons(self):
        html = self._html("dashboard:product-list")
        edit = reverse("dashboard:product-update", args=[self.product.pk])
        self.assertIn(self.ROW, html)
        self.assertIn(f'<a class="stretched-link text-reset" href="{edit}">', html)
        self.assertIn("d-inline-flex align-items-center position-relative z-2", html)
        self.assertRegex(html, r'btn-light position-relative z-2" title="Edit"')

    def test_staff_list_opens_the_staff_member_and_lifts_deactivate(self):
        html = self._html("dashboard:staff-list")
        edit = reverse("dashboard:staff-update", args=[self.admin.pk])
        self.assertIn(self.ROW, html)
        self.assertIn(f'<a class="stretched-link text-reset" href="{edit}">', html)
        self.assertIn('class="d-inline position-relative z-2"', html)

    def test_order_tables_elsewhere_open_the_order(self):
        order_url = reverse("dashboard:order-detail", args=[self.order.pk])
        vo = self.order.vendor_orders.get(vendor=self.vendor)
        html = self._html("dashboard:vendor-detail", self.vendor.pk)
        self.assertIn(self.ROW, html)
        self.assertIn(f'<a class="stretched-link" href="{order_url}">', html)
        # the admin home is a stack of cards, not a table: recent orders, top sellers and low stock open their record
        home = self._html("dashboard:home")
        self.assertIn(f'href="{order_url}" class="list-title link stretched-link"', home)
        self.assertIn('class="list-row position-relative"', home)
        self.assertNotIn(">Open</a>", self._html("dashboard:vendor-detail", self.vendor.pk))
        self.assertIn(f'<a class="stretched-link text-reset" href="{reverse("dashboard:finance-vendor", args=[self.vendor.pk])}">', self._html("dashboard:finance-list"))
        self.assertIn(vo.reference, self._html("dashboard:vendor-detail", self.vendor.pk))

    def test_settlement_and_commission_rows_open_the_vendor_ledger_and_the_order(self):
        import datetime

        from finance.models import CommissionEntry, Settlement, SettlementMethod

        Settlement.objects.create(vendor=self.vendor, amount="10.00", payment_method=SettlementMethod.choices[0][0], payment_date=datetime.date.today())
        ledger = reverse("dashboard:finance-vendor", args=[self.vendor.pk])
        html = self._html("dashboard:settlement-list")
        self.assertIn(self.ROW, html)
        self.assertIn(f'<a class="stretched-link text-reset" href="{ledger}">', html)
        self.assertTrue(CommissionEntry.objects.filter(vendor_order__vendor=self.vendor).exists())
        html = self._html("dashboard:commission-list")
        self.assertIn(self.ROW, html)
        self.assertIn(f'<a class="stretched-link" href="{reverse("dashboard:order-detail", args=[self.order.pk])}">', html)

    def test_finance_staff_see_no_order_links_they_are_not_allowed_to_open(self):
        from django.contrib.auth.models import Group

        from core.roles import ensure_role_groups

        ensure_role_groups()
        finance = User.objects.create_user("rl-finance", "rl-finance@example.com", "testpass12345")
        finance.groups.add(Group.objects.get(name="Finance Staff"))
        self.client.force_login(finance)
        order_url = reverse("dashboard:order-detail", args=[self.order.pk])
        for name in ("dashboard:commission-list", "dashboard:home"):
            response = self.client.get(reverse(name))
            self.assertEqual(response.status_code, 200, name)
            html = response.content.decode()
            self.assertNotIn(order_url, html, name)
            self.assertNotIn("row-link", html, name)
        # but the pages they are allowed to open stay tap-to-open
        self.assertIn(self.ROW, self.client.get(reverse("dashboard:finance-list")).content.decode())

    def test_home_cards_link_products_by_id(self):
        from dashboard import selectors

        self.product.stock_quantity = 1
        self.product.low_stock_threshold = 5
        self.product.save()
        (low,) = [p for p in selectors.get_low_stock_products() if p["id"] == self.product.pk]
        self.assertEqual(low["name"], self.product.name)
        self.assertIn(f'href="{reverse("dashboard:product-update", args=[self.product.pk])}"', self._html("dashboard:home"))
