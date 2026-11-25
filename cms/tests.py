"""Marketplace home page, deals, delivery-emirate and language preferences."""

from __future__ import annotations

from decimal import Decimal
from html import unescape

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from cms.models import HomepageSection
from vendors.testing import make_category, make_product, make_vendor


class MarketplaceHomeTests(TestCase):
    def setUp(self):
        cache.clear()
        for order, section_type in enumerate(("quick_navigation", "benefits", "shop_by_category", "todays_deals",
                                              "deals_featured_row", "discover_tabs")):
            HomepageSection.objects.create(section_type=section_type, display_order=order)
        self.vendor = make_vendor(slug="home-v", is_featured=True)
        self.cat = make_category()
        self.deal = make_product(self.vendor, name="DealItem", price="80.00", mrp=Decimal("100.00"), category=self.cat)
        self.plain = make_product(self.vendor, name="PlainItem", price="50.00", category=self.cat)

    def test_home_has_the_marketplace_sections_and_brand_chrome(self):
        html = unescape(self.client.get(reverse("cms:homepage")).content.decode())
        for text in ("Browse Categories", "All Stores", "Best Sellers", "Today's Deals", "Featured Stores",
                     "Discover Products", "Shop by Category", "Cash on Delivery"):
            self.assertIn(text, html)
        self.assertIn("annoor.css", html)
        self.assertIn("an-mnav", html)  # app-style bottom navigation

    def test_deals_rail_and_filter_only_include_discounted_products(self):
        html = self.client.get(reverse("cms:homepage")).content.decode()
        self.assertIn("-20%", html)
        listing = self.client.get(reverse("catalog:plp"), {"deals": "1"}).content.decode()
        self.assertIn("DealItem", listing)
        self.assertNotIn("PlainItem", listing)

    def test_card_for_a_product_without_variants_is_purchasable(self):
        """Regression: a product with no variants must use its own stock, not render as 'Unavailable'."""
        html = self.client.get(reverse("catalog:plp")).content.decode()
        self.assertIn("Add to Cart", html)
        self.assertNotIn("Unavailable", html)
        self.assertIn('data-stock-quantity="10"', html)

    def test_discover_tab_returns_only_that_category(self):
        other = make_product(make_vendor(slug="other-v"), name="OtherCatItem", category=make_category("Other Category"))
        html = self.client.get(reverse("cms:discover"), {"category": self.cat.slug}).content.decode()
        self.assertIn("DealItem", html)
        self.assertNotIn(other.name, html)


class PreferenceTests(TestCase):
    def test_emirate_is_remembered_and_prefills_checkout_form(self):
        self.client.post(reverse("core:set-emirate"), {"emirate": "Sharjah"})
        self.assertEqual(self.client.session["delivery_emirate"], "Sharjah")
        html = self.client.get(reverse("cms:homepage")).content.decode()
        self.assertIn('<option value="Sharjah" selected>', html)

    def test_unknown_emirate_is_ignored_and_redirect_stays_on_site(self):
        r = self.client.post(reverse("core:set-emirate"), {"emirate": "Atlantis", "next": "https://evil.example/"})
        self.assertNotIn("delivery_emirate", self.client.session)
        self.assertEqual(r["Location"], "/")

    def test_arabic_switches_direction_and_translates_the_chrome(self):
        self.client.post("/i18n/setlang/", {"language": "ar", "next": "/"})
        html = self.client.get(reverse("cms:homepage")).content.decode()
        self.assertIn('lang="ar" dir="rtl"', html)
        self.assertIn("تسوّق", html)
        self.assertIn("bootstrap.rtl.min.css", html)
