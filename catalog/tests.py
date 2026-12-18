"""Tests for the catalog app."""

from __future__ import annotations

from decimal import Decimal

from django.core.cache import cache
from django.db.models import ProtectedError
from django.test import Client, TestCase
from django.urls import reverse

from vendors.testing import house_vendor, make_category, make_product, make_vendor

from django.conf import settings
from accounts.services import register_customer_email
from catalog.models import Brand, Category, ModerationStatus, Product, ProductVariant, ProductVideo, Review
from catalog.selectors import get_plp_facets, get_plp_products
from core.models import Currency
from orders.models import Order, OrderItem, OrderStatus


class ProductDisplayVariantTests(TestCase):
    """Product.display_variant drives storefront price/stock display and (via
    dashboard.views.catalog._render_product_form) the admin's product-level
    price/stock sync — both must agree on which variant is authoritative."""

    def setUp(self) -> None:
        category = Category.objects.create(name="Variant Category", slug="variant-category")
        self.product = Product.objects.create(vendor=house_vendor(), 
            name="Variant Item",
            slug="variant-item",
            sku="SKU-VARIANT-1",
            category=category,
            base_price="100.00",
            mrp="100.00",
            purchase_price="60.00",
        )

    def test_display_variant_prefers_is_default_over_first_in_stock(self) -> None:
        default_but_out_of_stock = ProductVariant.objects.create(
            product=self.product, variant_type="Size", name="S",
            base_price="90.00", mrp="90.00", purchase_price="50.00",
            stock_quantity=0, is_default=True,
        )
        ProductVariant.objects.create(
            product=self.product, variant_type="Size", name="M",
            base_price="110.00", mrp="110.00", purchase_price="70.00",
            stock_quantity=5, is_default=False,
        )
        self.assertEqual(self.product.display_variant.pk, default_but_out_of_stock.pk)

    def test_display_variant_falls_back_to_first_in_stock_when_no_default(self) -> None:
        ProductVariant.objects.create(
            product=self.product, variant_type="Size", name="S",
            base_price="90.00", mrp="90.00", purchase_price="50.00",
            stock_quantity=0,
        )
        in_stock = ProductVariant.objects.create(
            product=self.product, variant_type="Size", name="M",
            base_price="110.00", mrp="110.00", purchase_price="70.00",
            stock_quantity=5,
        )
        self.assertEqual(self.product.display_variant.pk, in_stock.pk)


class ProductVariantDeleteProtectionTests(TestCase):
    """A variant referenced by an existing OrderItem must not be deletable —
    OrderItem.variant is PROTECT (not SET_NULL) precisely so historical order
    data can't silently go missing."""

    def setUp(self) -> None:
        category = Category.objects.create(name="Protect Category", slug="protect-category")
        self.product = Product.objects.create(vendor=house_vendor(), 
            name="Protect Item",
            slug="protect-item",
            sku="SKU-PROTECT-1",
            category=category,
            base_price="100.00",
            mrp="100.00",
            purchase_price="60.00",
        )
        self.variant = ProductVariant.objects.create(
            product=self.product, variant_type="Size", name="S",
            base_price="90.00", mrp="90.00", purchase_price="50.00",
            stock_quantity=5,
        )
        self.currency, _ = Currency.objects.get_or_create(
            code="INR",
            defaults={"symbol": "₹", "exchange_rate_to_base": "1.00000000", "is_default": True},
        )
        self.profile = register_customer_email(
            email="protect-test@example.com", password="testpass12345", name="Protect Test"
        )
        order = Order.objects.create(
            customer_profile=self.profile,
            order_number="#PROTECT-1",
            idempotency_key="protect-1",
            order_status=OrderStatus.PENDING,
            subtotal="90.00",
            total_amount="90.00",
            currency=self.currency,
        )
        from orders.models import VendorOrder

        vendor_order = VendorOrder.objects.create(
            order=order, vendor=self.product.vendor, reference="#PROTECT-1-A",
            items_net="90.00", total="90.00",
        )
        OrderItem.objects.create(
            order=order, vendor_order=vendor_order, product=self.product, variant=self.variant,
            variant_name=self.variant.name, variant_sku="SKU-PROTECT-1",
            quantity=1, unit_price="90.00", line_net="90.00", line_total="90.00",
        )

    def test_deleting_variant_referenced_by_order_raises_protected_error(self) -> None:
        with self.assertRaises(ProtectedError):
            self.variant.delete()


# ---------------------------------------------------------------------------
# PLP / PDP / stores directory
# ---------------------------------------------------------------------------


_REVIEWER_SEQ = [0]


def _review(product, profile, rating, *, status=ModerationStatus.APPROVED, verified=False):
    """One live review per customer and product is enforced, so repeat reviews get a fresh reviewer."""
    if Review.objects.filter(product=product, customer=profile).exclude(moderation_status=ModerationStatus.REJECTED).exists():
        _REVIEWER_SEQ[0] += 1
        profile = register_customer_email(email=f"extra-reviewer-{_REVIEWER_SEQ[0]}@example.com", password="testpass12345", name="Extra")
    return Review.objects.create(
        product=product, customer=profile, rating=rating, title=f"{rating} stars", body="Body text",
        moderation_status=status, is_verified_purchase=verified,
    )


class PlpBase(TestCase):
    def setUp(self) -> None:
        cache.clear()
        self.vendor = make_vendor(slug="plp-vendor")
        self.category = make_category("Plp Category")
        self.profile = register_customer_email(email="plp-reviewer@example.com", password="testpass12345", name="Rev")

    def names(self, **kwargs) -> list[str]:
        return [p.name for p in get_plp_products(**kwargs)["results"]]


class PlpSortAndFilterTests(PlpBase):
    def test_popular_sort_is_bestseller_then_approved_reviews_then_newest(self) -> None:
        older = make_product(self.vendor, name="Older no reviews", category=self.category)
        two = make_product(self.vendor, name="Two reviews", category=self.category)
        one = make_product(self.vendor, name="One review", category=self.category)
        best = make_product(self.vendor, name="Bestseller", category=self.category, is_bestseller=True)
        newest = make_product(self.vendor, name="Newest pending only", category=self.category)
        _review(two, self.profile, 5)
        _review(two, self.profile, 4)
        _review(one, self.profile, 5)
        _review(newest, self.profile, 5, status=ModerationStatus.PENDING)  # unapproved reviews never count
        self.assertEqual(
            self.names(sort="popular"),
            [best.name, two.name, one.name, newest.name, older.name],
        )

    def test_rating_filter_uses_approved_average(self) -> None:
        high = make_product(self.vendor, name="High", category=self.category)
        mid = make_product(self.vendor, name="Mid", category=self.category)
        unrated = make_product(self.vendor, name="Unrated", category=self.category)
        _review(high, self.profile, 5)
        _review(high, self.profile, 4)
        _review(mid, self.profile, 3)
        _review(unrated, self.profile, 5, status=ModerationStatus.REJECTED)
        self.assertEqual(self.names(filters={"min_rating": 4}), ["High"])
        self.assertCountEqual(self.names(filters={"min_rating": 3}), ["High", "Mid"])
        self.assertEqual(get_plp_products(filters={"min_rating": 3})["total_count"], 2)

    def test_rating_sort_puts_unrated_last(self) -> None:
        make_product(self.vendor, name="Unrated", category=self.category)
        rated = make_product(self.vendor, name="Rated", category=self.category)
        _review(rated, self.profile, 2)
        self.assertEqual(self.names(sort="rating"), ["Rated", "Unrated"])

    def test_multi_brand_filter_and_facet_counts(self) -> None:
        nike, adidas, puma = (Brand.objects.create(name=n, slug=n.lower()) for n in ("Nike", "Adidas", "Puma"))
        make_product(self.vendor, name="N1", category=self.category, brand=nike)
        make_product(self.vendor, name="N2", category=self.category, brand=nike, color="Red")
        make_product(self.vendor, name="A1", category=self.category, brand=adidas)
        make_product(self.vendor, name="P1", category=self.category, brand=puma)
        make_product(self.vendor, name="NoBrand", category=self.category)

        self.assertCountEqual(self.names(filters={"brand_ids": [nike.pk, adidas.pk]}), ["N1", "N2", "A1"])

        # counts ignore the brand selection itself but respect the other filters
        facets = get_plp_facets(filters={"brand_ids": [nike.pk]})
        self.assertEqual({b["name"]: b["count"] for b in facets["brands"]}, {"Adidas": 1, "Nike": 2, "Puma": 1})
        facets = get_plp_facets(filters={"color": "red"})
        self.assertEqual({b["name"]: b["count"] for b in facets["brands"]}, {"Nike": 1})

    def test_ticked_brand_without_matches_stays_listed(self) -> None:
        nike = Brand.objects.create(name="Nike", slug="nike")
        facets = get_plp_facets(filters={"brand_ids": [nike.pk]})
        self.assertEqual(facets["brands"], [{"pk": nike.pk, "name": "Nike", "name_ar": "", "count": 0}])

    def test_price_filter_uses_effective_variant_price(self) -> None:
        variant_priced = make_product(self.vendor, name="Variant priced", category=self.category, price="0.00")
        ProductVariant.objects.create(
            product=variant_priced, variant_type="Size", name="M", base_price="50.00", mrp="50.00",
            stock_quantity=3, is_default=True,
        )
        ProductVariant.objects.create(
            product=variant_priced, variant_type="Size", name="L", base_price="500.00", mrp="500.00", stock_quantity=3,
        )
        plain = make_product(self.vendor, name="Plain", category=self.category, price="200.00")
        self.assertEqual(variant_priced.effective_base_price, Decimal("50.00"))
        self.assertEqual(self.names(filters={"min_price": Decimal("40"), "max_price": Decimal("60")}), ["Variant priced"])
        self.assertEqual(self.names(filters={"min_price": Decimal("100")}), [plain.name])
        self.assertEqual(self.names(sort="price_asc"), ["Variant priced", "Plain"])
        self.assertEqual(self.names(sort="price_desc"), ["Plain", "Variant priced"])

    def test_price_filter_falls_back_to_in_stock_variant_when_no_default(self) -> None:
        product = make_product(self.vendor, name="No default", category=self.category, price="0.00")
        ProductVariant.objects.create(product=product, variant_type="Size", name="S", base_price="10.00", mrp="10.00", stock_quantity=0)
        ProductVariant.objects.create(product=product, variant_type="Size", name="M", base_price="70.00", mrp="70.00", stock_quantity=4)
        self.assertEqual(product.effective_base_price, Decimal("70.00"))
        self.assertEqual(self.names(filters={"min_price": Decimal("60"), "max_price": Decimal("80")}), ["No default"])
        self.assertEqual(self.names(filters={"max_price": Decimal("20")}), [])

    def test_colour_filter_and_facets_are_data_driven_and_case_insensitive(self) -> None:
        make_product(self.vendor, name="R1", category=self.category, color="Red")
        make_product(self.vendor, name="R2", category=self.category, color="red")
        make_product(self.vendor, name="B1", category=self.category, color="Blue")
        make_product(self.vendor, name="None", category=self.category)
        self.assertCountEqual(self.names(filters={"color": "RED"}), ["R1", "R2"])
        colors = get_plp_facets()["colors"]
        self.assertEqual([(c["key"], c["count"]) for c in colors], [("blue", 1), ("red", 2)])

    def test_deals_filter_covers_variant_discounts(self) -> None:
        discounted = make_product(self.vendor, name="Discounted", category=self.category, price="80.00", mrp="100.00")
        make_product(self.vendor, name="Full price", category=self.category, price="80.00")
        variant_deal = make_product(self.vendor, name="Variant deal", category=self.category, price="0.00", mrp="0.00")
        ProductVariant.objects.create(
            product=variant_deal, variant_type="Size", name="M", base_price="40.00", mrp="60.00", stock_quantity=2, is_default=True,
        )
        self.assertCountEqual(self.names(filters={"deals": True}), [discounted.name, variant_deal.name])

    def test_plp_query_budget_is_four_with_every_filter_active(self) -> None:
        brand = Brand.objects.create(name="Nike", slug="nike")
        product = make_product(
            self.vendor, name="Match", category=self.category, brand=brand, color="Red", price="80.00", mrp="100.00"
        )
        _review(product, self.profile, 4)
        filters = {
            "category_id": self.category.pk, "brand_ids": [brand.pk], "min_price": Decimal("1"),
            "max_price": Decimal("999"), "min_rating": 3, "deals": True, "in_stock": True, "color": "red",
        }
        with self.assertNumQueries(4):  # count + page + images + variants
            results = get_plp_products(filters=filters, sort="price_asc")["results"]
        self.assertEqual([p.name for p in results], ["Match"])
        with self.assertNumQueries(2):  # brands + colours
            get_plp_facets(filters={**filters, "brand_ids": []})


class PlpViewTests(PlpBase):
    def test_category_page_defaults_to_popular_and_shows_description_and_banner(self) -> None:
        self.category.description = "Everything for the gym floor."
        self.category.banner_image = "categories/banners/promo.jpg"
        self.category.save()
        make_product(self.vendor, name="Gym thing", category=self.category)
        response = self.client.get(reverse("catalog:plp-category", kwargs={"category_slug": self.category.slug}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Everything for the gym floor.")
        self.assertContains(response, "categories/banners/promo.jpg")
        self.assertContains(response, 'class="an-plp-head__banner"')
        self.assertEqual(response.context["sort"], "popular")
        self.assertEqual(response.context["plp"]["total_count"], 1)

    def test_category_without_banner_renders_solid_header_only(self) -> None:
        response = self.client.get(reverse("catalog:plp-category", kwargs={"category_slug": self.category.slug}))
        self.assertNotContains(response, 'class="an-plp-head__banner"')
        self.assertContains(response, "an-plp-head__title")

    def test_shop_all_defaults_to_newest_and_bad_params_do_not_crash(self) -> None:
        response = self.client.get(
            reverse("catalog:plp"),
            {"brand": "abc", "page": "x", "min_price": "zzz", "sort": "bogus", "min_rating": "9"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["sort"], "newest")
        self.assertEqual(response.context["filters"], {})

    def test_brand_param_is_multi_select_and_chips_show(self) -> None:
        nike, adidas = Brand.objects.create(name="Nike", slug="nike"), Brand.objects.create(name="Adidas", slug="adidas")
        make_product(self.vendor, name="N", category=self.category, brand=nike)
        make_product(self.vendor, name="A", category=self.category, brand=adidas)
        make_product(self.vendor, name="Other", category=self.category)
        response = self.client.get(reverse("catalog:plp"), {"brand": [nike.pk, adidas.pk]})
        self.assertEqual(response.context["plp"]["total_count"], 2)
        self.assertCountEqual([c["label"] for c in response.context["active_filters"]], ["Nike", "Adidas"])
        self.assertContains(response, 'name="brand" value="%d" checked' % nike.pk)

    def test_htmx_partial_pushes_clean_url_and_refreshes_facets(self) -> None:
        make_product(self.vendor, name="R", category=self.category, color="Red")
        response = self.client.get(reverse("catalog:plp"), {"min_price": "", "color": "Red"}, HTTP_HX_REQUEST="true")
        self.assertEqual(response["HX-Push-Url"], reverse("catalog:plp") + "?color=Red")
        self.assertContains(response, 'id="plp-brand-list"')
        self.assertContains(response, 'hx-swap-oob="innerHTML"')
        self.assertNotContains(response, "<html")

    def test_list_view_class_and_empty_state(self) -> None:
        make_product(self.vendor, name="Listed", category=self.category)
        listed = self.client.get(reverse("catalog:plp"), {"view": "list"})
        self.assertContains(listed, "an-plp-grid--list")
        response = self.client.get(reverse("catalog:plp"), {"view": "list", "min_price": "5000"})
        self.assertContains(response, "No products match your filters.")

    def test_store_mode_only_lists_that_vendors_store_products(self) -> None:
        other = make_vendor(slug="other-vendor")
        mine = make_product(self.vendor, name="Mine", category=self.category)
        make_product(other, name="Theirs", category=self.category)
        make_product(self.vendor, name="Mine marketplace only", category=self.category, is_store_visible=False)
        url = reverse("vendors:store-home", kwargs={"slug": self.vendor.slug})
        response = self.client.get(url, {"category": self.category.pk, "brand": 1})
        self.assertEqual([p.name for p in response.context["plp"]["results"]], [mine.name])
        self.assertNotContains(response, 'name="brand"')  # no marketplace brand facet in a storefront
        self.assertNotContains(response, "Theirs")
        marketplace = self.client.get(reverse("catalog:plp"))
        self.assertCountEqual(
            [p.name for p in marketplace.context["plp"]["results"]],
            ["Mine", "Theirs", "Mine marketplace only"],
        )


class PdpTests(PlpBase):
    def test_vendor_card_delivery_and_verified_badge(self) -> None:
        vendor = make_vendor(slug="card-vendor", delivery_charge=Decimal("0.00"), prices_include_vat=True)
        product = make_product(vendor, name="Card product", category=self.category)
        response = self.client.get(reverse("catalog:pdp", kwargs={"slug": product.slug}))
        self.assertContains(response, "an-vendor-card")
        self.assertContains(response, vendor.store_name)
        self.assertContains(response, "Verified store")
        self.assertContains(response, "Free delivery")
        self.assertContains(response, "Cash on delivery")
        self.assertContains(response, "Inclusive of 5% VAT")
        self.assertContains(response, "Ships from")

    def test_delivery_charge_and_vat_exclusive_text(self) -> None:
        vendor = make_vendor(slug="paid-vendor", delivery_charge=Decimal("12.00"), prices_include_vat=False)
        product = make_product(vendor, category=self.category)
        response = self.client.get(reverse("catalog:pdp", kwargs={"slug": product.slug}))
        self.assertNotContains(response, "Free delivery")
        self.assertContains(response, "Exclusive of 5% VAT")
        self.assertContains(response, "per order")

    def test_suspended_vendor_product_page_is_not_public(self) -> None:
        vendor = make_vendor(slug="susp", status="suspended")
        product = make_product(vendor, category=self.category)
        response = self.client.get(reverse("catalog:pdp", kwargs={"slug": product.slug}))
        self.assertEqual(response.status_code, 404)

    def test_reviews_show_verified_purchase_and_breakdown(self) -> None:
        product = make_product(self.vendor, category=self.category)
        _review(product, self.profile, 5, verified=True)
        _review(product, self.profile, 3, verified=False)
        response = self.client.get(reverse("catalog:pdp", kwargs={"slug": product.slug}))
        self.assertEqual(response.content.decode().count("Verified purchase"), 1)
        breakdown = response.context["rating_breakdown"]
        self.assertEqual(breakdown["count"], 2)
        self.assertEqual(breakdown["average"], 4)
        self.assertEqual({r["stars"]: r["count"] for r in breakdown["rows"]}, {5: 1, 4: 0, 3: 1, 2: 0, 1: 0})
        self.assertContains(response, "an-pdp-reviews__bars")

    def test_recently_viewed_records_and_shows_other_products_only(self) -> None:
        first = make_product(self.vendor, name="First viewed", category=self.category)
        second = make_product(self.vendor, name="Second viewed", category=self.category)
        client = Client()
        session = client.session            #browsing alone never creates a session: this visitor already has one (cart, language...)
        session["seen"] = True
        session.save()
        client.cookies[settings.SESSION_COOKIE_NAME] = session.session_key
        page = client.get(reverse("catalog:pdp", kwargs={"slug": first.slug}))
        self.assertEqual(page.context["recently_viewed"], [])  # the page never lists itself
        page = client.get(reverse("catalog:pdp", kwargs={"slug": second.slug}))
        self.assertEqual([p.name for p in page.context["recently_viewed"]], ["First viewed"])
        self.assertContains(page, 'id="recently-viewed"')
        other = Client().get(reverse("catalog:pdp", kwargs={"slug": second.slug}))
        self.assertEqual(other.context["recently_viewed"], [])  # another visitor has their own list

    def test_store_pdp_only_recommends_that_stores_products(self) -> None:
        other = make_vendor(slug="elsewhere")
        mine = make_product(self.vendor, name="Mine", category=self.category)
        theirs = make_product(other, name="Theirs", category=self.category)
        client = Client()
        client.get(reverse("catalog:pdp", kwargs={"slug": theirs.slug}))
        page = client.get(reverse("vendors:store-pdp", kwargs={"slug": self.vendor.slug, "product_slug": mine.slug}))
        self.assertEqual(page.context["recently_viewed"], [])
        self.assertTrue(all(p.vendor_id == self.vendor.pk for p in page.context["related_products"]))

    def test_video_is_rendered_in_gallery_with_poster_thumbnail(self) -> None:
        product = make_product(self.vendor, category=self.category)
        ProductVideo.objects.create(
            product=product, video_url="https://www.youtube.com/watch?v=abc123XYZ", thumbnail="products/video_thumbs/p.jpg"
        )
        ProductVideo.objects.create(product=product, video_url="https://cdn.example.com/clip.mp4")
        response = self.client.get(reverse("catalog:pdp", kwargs={"slug": product.slug}))
        self.assertContains(response, 'data-video-src="https://www.youtube-nocookie.com/embed/abc123XYZ"')
        self.assertContains(response, 'data-video-poster="/media/products/video_thumbs/p.jpg"')
        self.assertContains(response, 'data-video-kind="file"')

    def test_variant_buttons_preselect_the_display_variant(self) -> None:
        product = make_product(self.vendor, category=self.category, price="0.00")
        ProductVariant.objects.create(product=product, variant_type="Size", name="S", base_price="30.00", mrp="30.00", stock_quantity=2)
        default = ProductVariant.objects.create(
            product=product, variant_type="Size", name="M", base_price="40.00", mrp="50.00", stock_quantity=2, is_default=True
        )
        response = self.client.get(reverse("catalog:pdp", kwargs={"slug": product.slug}))
        self.assertContains(response, 'id="variant_%d"' % default.pk)
        self.assertRegex(response.content.decode(), r'id="variant_%d"[^>]*checked' % default.pk)
        self.assertContains(response, "-20%")

    def test_variant_price_endpoint_reports_discount_percent(self) -> None:
        product = make_product(self.vendor, category=self.category, price="75.00", mrp="100.00")
        data = self.client.get(reverse("catalog:variant-price", kwargs={"product_id": product.pk})).json()
        self.assertEqual(data["discount_percent"], 25)


class CategoryFieldTests(TestCase):
    def test_dashboard_category_form_exposes_description_and_banner(self) -> None:
        from dashboard.forms import CategoryForm

        self.assertIn("description", CategoryForm().fields)
        self.assertIn("banner_image", CategoryForm().fields)


class StoresDirectoryTests(TestCase):
    def test_sort_search_and_bad_params(self) -> None:
        make_vendor(slug="zeta-store", store_name="Zeta Store")
        make_vendor(slug="alpha-store", store_name="Alpha Store")
        featured = make_vendor(slug="mid-store", store_name="Mid Store", is_featured=True)
        make_vendor(slug="hidden-store", store_name="Pending Store", status="pending")
        url = reverse("vendors:stores")
        response = self.client.get(url)
        self.assertEqual([s.store_name for s in response.context["stores"]], [featured.store_name, "Alpha Store", "Zeta Store"])
        self.assertContains(response, "Verified")
        response = self.client.get(url, {"sort": "name"})
        self.assertEqual([s.store_name for s in response.context["stores"]], ["Alpha Store", "Mid Store", "Zeta Store"])
        response = self.client.get(url, {"q": "zeta"})
        self.assertEqual([s.store_name for s in response.context["stores"]], ["Zeta Store"])
        self.assertEqual(self.client.get(url, {"page": "garbage", "sort": "nope"}).status_code, 200)

    def test_pagination_splits_large_directories(self) -> None:
        from vendors.views.public import STORES_PAGE_SIZE

        for i in range(STORES_PAGE_SIZE + 1):
            make_vendor(slug=f"bulk-{i:03d}", store_name=f"Bulk {i:03d}")
        url = reverse("vendors:stores")
        self.assertEqual(len(self.client.get(url).context["stores"]), STORES_PAGE_SIZE)
        self.assertEqual(len(self.client.get(url, {"page": 2}).context["stores"]), 1)
