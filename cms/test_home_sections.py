"""Homepage Builder templates: every section type renders, empty ones disappear, layouts and lazy loading work."""

from __future__ import annotations

from html import unescape

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from catalog.models import Collection
from cms.homepage_engine import EAGER_SECTIONS
from cms.homepage_registry import REGISTRY
from cms.models import FAQItem, HomepageSection
from vendors.testing import make_category, make_product, make_vendor


def add_section(section_type, **kw):
    kw.setdefault("display_order", 10)
    return HomepageSection.objects.create(section_type=section_type, **kw)


class SectionTemplateTests(TestCase):
    def setUp(self):
        cache.clear()
        self.vendor = make_vendor(slug="tpl-v", is_featured=True)
        self.cat = make_category("Tpl Cat")
        self.sub = make_category("Tpl Sub")
        self.sub.parent = self.cat
        self.sub.save()
        self.product = make_product(self.vendor, name="TplProduct", category=self.cat)

    @staticmethod
    def make_admin():
        from django.contrib.auth import get_user_model

        return get_user_model().objects.create_superuser(username="root@example.com", email="root@example.com", password="Pass-12345-xyz")

    def home(self, **params):
        cache.clear()
        return unescape(self.client.get(reverse("cms:homepage"), params).content.decode())

    def test_product_sections_show_their_heading_and_a_grid(self):
        add_section("new_arrivals", title="Fresh Drops", subtitle="Just landed", view_all_url="/shop/?x=1")
        html = self.home()
        self.assertIn("Fresh Drops", html)
        self.assertIn("Just landed", html)
        self.assertIn("TplProduct", html)
        self.assertIn('class="an-grid"', html)
        self.assertNotIn("an-rail", html.split('id="an-sec-')[1])   # grid layout: no rail inside the section

    def test_carousel_layout_renders_a_rail(self):
        add_section("new_arrivals", layout="carousel")
        html = self.home()
        self.assertIn("an-rail", html)
        self.assertIn("data-rail-track", html)

    def test_banner_is_rendered_as_a_picture_with_the_mobile_image(self):
        section = add_section("new_arrivals", desktop_banner="cms/sections/d.jpg", mobile_banner="cms/sections/m.jpg")
        html = self.home()
        self.assertIn("<picture>", html)
        self.assertIn('media="(max-width: 991.98px)"', html)
        self.assertIn("cms/sections/m.jpg", html)
        self.assertIn(f'id="an-sec-{section.pk}"', html)

    def test_every_section_type_renders_without_error(self):
        make_product(self.vendor, name="Discounted", category=self.cat, mrp="150.00", price="100.00")
        Collection.objects.create(vendor=self.vendor, name="Summer Edit", slug="summer-edit").products.add(self.product)
        FAQItem.objects.create(question="How do refunds work?", answer="Within 7 days.", is_published=True)
        for order, section_type in enumerate(REGISTRY):
            add_section(section_type, display_order=order, dedupe=False)
        self.assertEqual(self.client.get(reverse("cms:homepage")).status_code, 200)    # visitors: first sections inline, the rest lazy
        self.client.force_login(self.make_admin())
        html = self.home(preview="1")                                                  # preview renders every section inline
        for text in ("Shop by Category", "Popular Subcategories", "Featured Stores", "Summer Edit", "Stay in the loop",
                     "How do refunds work?", "Get AnNoor App", "Cash on Delivery", "Discover Products", "Today's Deals"):
            self.assertIn(text, html, text)
        self.assertIn("data-pwa-install", html)

    def test_sections_with_nothing_to_show_are_not_rendered(self):
        add_section("customer_favourites", title="Nobody Wishlisted")
        add_section("popular_collections", title="No Collections")
        add_section("reviews", title="No Reviews")
        html = self.home()
        for title in ("Nobody Wishlisted", "No Collections", "No Reviews"):
            self.assertNotIn(title, html)

    def test_deals_row_hides_the_half_without_data(self):
        add_section("deals_featured_row")
        self.vendor.is_featured = False
        self.vendor.save()
        html = self.home()
        self.assertNotIn("an-deals__badge", html)      # no discounted product: no banner
        self.vendor.is_featured = True
        self.vendor.save()
        html = self.home()
        self.assertIn("an-stores-block", html)
        self.assertIn("an-deals-row--solo", html)

    def test_collection_card_links_to_the_store_collection(self):
        Collection.objects.create(vendor=self.vendor, name="Summer Edit", slug="summer-edit").products.add(self.product)
        add_section("popular_collections")
        html = self.home()
        self.assertIn(reverse("vendors:store-collection", kwargs={"slug": "tpl-v", "collection_slug": "summer-edit"}), html)
        self.assertIn("1 product", html)

    def test_newsletter_posts_the_email_field_with_csrf(self):
        add_section("newsletter")
        html = self.home()
        self.assertIn(reverse("marketing:newsletter-subscribe"), html)
        self.assertIn('name="email"', html)
        self.assertIn("csrfmiddlewaretoken", html)

    def test_category_blocks_have_one_row_per_category(self):
        other = make_category("Tpl Other")
        make_product(self.vendor, name="OtherProduct", category=other)
        add_section("category_products")
        html = self.home()
        self.assertIn("Tpl Cat", html)
        self.assertIn("Tpl Other", html)
        self.assertIn(reverse("catalog:plp-category", kwargs={"category_slug": other.slug}), html)

    def test_preview_flags_inactive_sections_for_super_admins_only(self):
        add_section("new_arrivals", title="Hidden Row", is_active=False)
        self.assertNotIn("Hidden Row", self.home(preview="1"))
        self.client.force_login(self.make_admin())
        html = self.home(preview="1")
        self.assertIn("Hidden Row", html)
        self.assertIn("Hidden on the live site", html)
        self.assertIn("Preview mode", html)


class LazySectionTests(TestCase):
    def setUp(self):
        cache.clear()
        vendor = make_vendor(slug="lazy-v")
        self.cat = make_category("Lazy Cat")
        for i in range(2):
            make_product(vendor, name=f"LazyItem{i}", category=self.cat)
        self.sections = [add_section("new_arrivals", display_order=i, dedupe=False, title=f"Row {i}") for i in range(EAGER_SECTIONS + 1)]

    def test_sections_past_the_fold_are_placeholders_with_the_right_url(self):
        html = self.client.get(reverse("cms:homepage")).content.decode()
        last = self.sections[-1]
        self.assertIn(f'hx-get="{reverse("cms:homepage-section", args=[last.pk])}', html)    #the URL carries the already-shown ids (?seen=...)
        self.assertIn('hx-trigger="revealed"', html)
        self.assertIn("an-lazy", html)
        self.assertIn("Row 0", html)
        self.assertNotIn(f"Row {EAGER_SECTIONS}", html)

    def test_lazy_endpoint_returns_the_section_html(self):
        last = self.sections[-1]
        response = self.client.get(reverse("cms:homepage-section", args=[last.pk]))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn(f"Row {EAGER_SECTIONS}", html)
        self.assertIn("LazyItem", html)
        self.assertNotIn("<html", html)

    def test_lazy_endpoint_is_empty_when_nothing_qualifies(self):
        empty = add_section("customer_favourites", display_order=99)
        response = self.client.get(reverse("cms:homepage-section", args=[empty.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"")

    def test_unknown_section_is_a_404(self):
        self.assertEqual(self.client.get(reverse("cms:homepage-section", args=[999999])).status_code, 404)
