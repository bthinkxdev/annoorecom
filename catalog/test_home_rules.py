"""Homepage Builder product rules: what each automatic selection picks, with its fallbacks."""

from __future__ import annotations

from decimal import Decimal

from django.core.cache import cache
from django.test import TestCase

from accounts.models import Wishlist, WishlistItem
from accounts.services import login_or_create_customer_by_email
from catalog.home_selectors import get_products_by_rule
from catalog.models import ModerationStatus, Review
from vendors.testing import make_cart, make_category, make_product, make_vendor, place_cod_order

D = Decimal
_n = [0]


def names(products):
    return [p.name for p in products]


def review(product, rating, status=ModerationStatus.APPROVED):
    _n[0] += 1
    customer = login_or_create_customer_by_email(email=f"homerater{_n[0]}@example.com", name="Rater")
    return Review.objects.create(product=product, customer=customer, rating=rating, title="t", body="b", moderation_status=status)


class RuleTestBase(TestCase):
    def setUp(self):
        cache.clear()        # rankings are cached for a couple of minutes; every test starts cold
        self.vendor = make_vendor(slug="rules-v")
        self.cat = make_category("Rules Cat")


class DealRuleTests(RuleTestBase):
    def test_deals_sorted_by_discount_and_biggest_needs_ten_percent(self):
        small = make_product(self.vendor, name="Small", price="95.00", mrp=D("100.00"), category=self.cat)   # 5% off
        big = make_product(self.vendor, name="Big", price="50.00", mrp=D("100.00"), category=self.cat)       # 50% off
        mid = make_product(self.vendor, name="Mid", price="80.00", mrp=D("100.00"), category=self.cat)       # 20% off
        make_product(self.vendor, name="NoDeal", price="40.00", category=self.cat)
        self.assertEqual(names(get_products_by_rule(rule="deals", limit=10)), ["Big", "Mid", "Small"])
        self.assertEqual(names(get_products_by_rule(rule="biggest_discounts", limit=10)), ["Big", "Mid"])
        self.assertEqual({big.pk, mid.pk, small.pk}, {p.pk for p in get_products_by_rule(rule="deals", limit=10)})

    def test_under_fifty_and_hundred(self):
        make_product(self.vendor, name="Cheap", price="30.00", category=self.cat)
        make_product(self.vendor, name="Mid", price="75.00", category=self.cat)
        make_product(self.vendor, name="Pricey", price="150.00", category=self.cat)
        self.assertEqual(names(get_products_by_rule(rule="under_50", limit=10)), ["Cheap"])
        self.assertEqual(set(names(get_products_by_rule(rule="under_100", limit=10))), {"Cheap", "Mid"})


class DemandRuleTests(RuleTestBase):
    def test_best_sellers_rank_by_units_ordered_then_fall_back_to_the_flag(self):
        top = make_product(self.vendor, name="Top", category=self.cat, stock=50)
        second = make_product(self.vendor, name="Second", category=self.cat, stock=50)
        flagged = make_product(self.vendor, name="Flagged", category=self.cat, is_bestseller=True)
        make_product(self.vendor, name="Plain", category=self.cat)
        place_cod_order(make_cart([(top, 3)]))
        place_cod_order(make_cart([(second, 1)]))
        self.assertEqual(names(get_products_by_rule(rule="best_sellers", limit=10)), ["Top", "Second", "Flagged"])

    def test_cancelled_orders_do_not_count(self):
        sold = make_product(self.vendor, name="Sold", category=self.cat, stock=50)
        order = place_cod_order(make_cart([(sold, 5)]))
        order.vendor_orders.update(status="cancelled")
        self.assertEqual(get_products_by_rule(rule="best_sellers", limit=10), [])

    def test_favourites_ranked_by_wishlist_count(self):
        liked = make_product(self.vendor, name="Liked", category=self.cat)
        loved = make_product(self.vendor, name="Loved", category=self.cat)
        for i, product in enumerate([loved, loved, liked]):
            profile = login_or_create_customer_by_email(email=f"wisher{i}@example.com", name="W")
            wishlist, _ = Wishlist.objects.get_or_create(customer_profile=profile)
            WishlistItem.objects.create(wishlist=wishlist, product=product)
        self.assertEqual(names(get_products_by_rule(rule="favourites", limit=10)), ["Loved", "Liked"])

    def test_top_rated_needs_reviews_and_relaxes_the_threshold_on_a_young_catalogue(self):
        fine = make_product(self.vendor, name="Fine", category=self.cat)
        meh = make_product(self.vendor, name="Meh", category=self.cat)
        review(fine, 5)
        review(meh, 2)
        review(fine, 5, ModerationStatus.PENDING)        # unmoderated reviews never count
        self.assertEqual(names(get_products_by_rule(rule="top_rated", limit=10)), ["Fine"])   # strict threshold unmet: relaxed to 1 review

    def test_top_rated_prefers_the_strict_threshold_when_enough_products_qualify(self):
        products = [make_product(self.vendor, name=f"R{i}", category=self.cat) for i in range(4)]
        for product in products:
            for _ in range(3):
                review(product, 5)
        lonely = make_product(self.vendor, name="Lonely", category=self.cat)
        review(lonely, 5)                                  # only one review: below the strict minimum
        self.assertNotIn("Lonely", names(get_products_by_rule(rule="top_rated", limit=10)))


class ScopeTests(RuleTestBase):
    def test_hand_picked_products_beat_the_rule_and_keep_their_order(self):
        a = make_product(self.vendor, name="A", category=self.cat)
        b = make_product(self.vendor, name="B", category=self.cat)
        make_product(self.vendor, name="C", category=self.cat)
        picked = get_products_by_rule(rule="new_arrivals", limit=10, product_ids=[b.pk, a.pk])
        self.assertEqual(names(picked), ["B", "A"])

    def test_category_and_vendor_scoping_and_exclusions(self):
        other_vendor = make_vendor(slug="rules-other")
        other_cat = make_category("Other Rules Cat")
        mine = make_product(self.vendor, name="Mine", category=self.cat)
        make_product(other_vendor, name="TheirVendor", category=self.cat)
        make_product(self.vendor, name="TheirCat", category=other_cat)
        self.assertEqual(names(get_products_by_rule(rule="new_arrivals", limit=10, category_ids=[self.cat.pk], vendor_ids=[self.vendor.pk])), ["Mine"])
        self.assertEqual(get_products_by_rule(rule="new_arrivals", limit=10, category_ids=[self.cat.pk], vendor_ids=[self.vendor.pk], exclude_ids=[mine.pk]), [])

    def test_parent_category_includes_its_children(self):
        from catalog.models import Category

        child = Category.objects.create(name="Rules Child", slug="rules-child", parent=self.cat)
        make_product(self.vendor, name="InChild", category=child)
        self.assertEqual(names(get_products_by_rule(rule="new_arrivals", limit=10, category_ids=[self.cat.pk])), ["InChild"])

    def test_products_of_unlisted_vendors_never_appear(self):
        hidden = make_vendor(slug="rules-hidden", marketplace_enabled=False)
        make_product(hidden, name="Hidden", category=self.cat)
        self.assertEqual(get_products_by_rule(rule="new_arrivals", limit=10), [])

    def test_recently_viewed_is_the_visitors_own_history(self):
        from catalog.selectors import record_product_view

        seen = make_product(self.vendor, name="Seen", category=self.cat)
        make_product(self.vendor, name="Unseen", category=self.cat)
        record_product_view(viewer_key="session-abc", product_id=seen.pk)
        self.assertEqual(names(get_products_by_rule(rule="recently_viewed", limit=10, viewer_key="session-abc")), ["Seen"])
        self.assertEqual(get_products_by_rule(rule="recently_viewed", limit=10, viewer_key=""), [])

    def test_unknown_rule_returns_nothing(self):
        make_product(self.vendor, category=self.cat)
        self.assertEqual(get_products_by_rule(rule="nonsense", limit=10), [])
