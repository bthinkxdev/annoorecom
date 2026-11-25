"""Homepage Builder engine: hiding empty sections, de-duplication, scheduling, lazy loading, snapshot."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from itertools import count

from django.contrib.auth.models import AnonymousUser
from django.contrib.sessions.backends.db import SessionStore
from django.core.cache import cache
from django.test import RequestFactory, TestCase
from django.utils import timezone

from cms.homepage_engine import EAGER_SECTIONS, build_page, resolve_lazy, resolve_section
from cms.homepage_registry import REGISTRY
from cms.models import HomepageSection
from cms.selectors import get_active_homepage_sections
from cms.services import build_homepage_sections_snapshot
from vendors.testing import make_category, make_product, make_vendor

_ids = count(1000)


def request():
    r = RequestFactory().get("/")
    r.session = SessionStore()
    r.user = AnonymousUser()
    return r


def section(kind, **kw):
    """A snapshot-shaped section dict (what the engine consumes)."""
    base = dict(
        id=next(_ids), section_type=kind, title="", subtitle="", display_order=10, is_active=True, layout="grid", item_limit=None,
        view_all_url="", rule="", dedupe=True, starts_at=None, ends_at=None, desktop_banner="", mobile_banner="",
        category_ids=[], vendor_ids=[], product_ids=[], config={},
    )
    base.update(kw)
    return base


class EngineTests(TestCase):
    def setUp(self):
        cache.clear()
        self.vendor = make_vendor(slug="engine-v", is_featured=True)
        self.cat = make_category("Engine Cat")
        self.products = [make_product(self.vendor, name=f"P{i}", category=self.cat) for i in range(4)]

    def test_a_section_with_nothing_to_show_is_not_rendered(self):
        blocks = build_page(request(), [section("deals_under_50", rule="under_50"), section("customer_favourites")])
        self.assertEqual(blocks, [])             # nothing costs AED 50 or less and nothing is wishlisted: both hide themselves

    def test_titles_and_links_fall_back_to_the_types_defaults(self):
        blocks = build_page(request(), [section("new_arrivals")])
        self.assertEqual(blocks[0]["title"], "New Arrivals")
        self.assertEqual(blocks[0]["view_all_url"], "/shop/?new_arrival=1")
        custom = build_page(request(), [section("new_arrivals", title="Just in", view_all_url="/shop/?x=1", subtitle="Fresh")])
        self.assertEqual((custom[0]["title"], custom[0]["subtitle"], custom[0]["view_all_url"]), ("Just in", "Fresh", "/shop/?x=1"))

    def test_products_are_not_repeated_across_sections_unless_dedupe_is_off(self):
        first = section("new_arrivals", item_limit=3)
        second = section("featured_products", rule="new_arrivals", item_limit=10)        # same pool
        blocks = build_page(request(), [first, second])
        shown_first = {p.name for p in blocks[0]["products"]}
        shown_second = {p.name for p in blocks[1]["products"]}
        self.assertEqual(len(shown_first), 3)
        self.assertTrue(shown_first.isdisjoint(shown_second))
        again = build_page(request(), [first, section("featured_products", rule="new_arrivals", item_limit=10, dedupe=False)])
        self.assertEqual(len(again[1]["products"]), 4)

    def test_scheduling_hides_future_and_expired_sections_but_preview_shows_them(self):
        now = timezone.now()
        future = section("new_arrivals", dedupe=False, starts_at=(now + timedelta(days=1)).isoformat())
        expired = section("new_arrivals", dedupe=False, ends_at=(now - timedelta(days=1)).isoformat())
        live = section("new_arrivals", dedupe=False, starts_at=(now - timedelta(days=1)).isoformat(), ends_at=(now + timedelta(days=1)).isoformat())
        self.assertEqual(len(build_page(request(), [future, expired, live])), 1)
        self.assertEqual(len(build_page(request(), [future, expired, live], preview=True)), 3)

    def test_preview_flags_disabled_sections(self):
        blocks = build_page(request(), [section("new_arrivals", is_active=False)], preview=True)
        self.assertTrue(blocks[0]["inactive_preview"])
        self.assertFalse(build_page(request(), [section("new_arrivals")])[0]["inactive_preview"])

    def test_sections_after_the_first_few_load_lazily_but_hero_and_navigation_never_do(self):
        sections = [section("hero_slider"), section("benefits")] + [section("new_arrivals", dedupe=False) for _ in range(EAGER_SECTIONS + 3)]
        blocks = build_page(request(), sections)
        lazy = [b for b in blocks if b.get("lazy")]
        self.assertEqual(len(lazy), 5)       # 2 static + 4 product sections fill the eager budget of 6; the rest wait
        self.assertFalse(any(b["spec"].type in ("hero_slider",) for b in lazy))

    def test_a_lazy_section_excludes_what_the_inline_sections_showed(self):
        req = request()
        sections = [section("new_arrivals", item_limit=2)] + [section("benefits") for _ in range(EAGER_SECTIONS)]
        sections.append(section("featured_products", rule="new_arrivals", item_limit=10))
        blocks = build_page(req, sections)
        shown = {p.pk for p in blocks[0]["products"]}
        lazy = next(b for b in blocks if b.get("lazy"))
        self.assertEqual({int(i) for i in lazy["seen_param"].split(",")}, shown)      #stateless: the ids ride the placeholder URL
        lazy_request = request()
        lazy_request.GET = {"seen": lazy["seen_param"]}
        resolved = resolve_lazy(lazy_request, lazy["section"])
        self.assertTrue(shown.isdisjoint({p.pk for p in resolved["products"]}))

    def test_unknown_section_types_are_skipped(self):
        self.assertEqual(build_page(request(), [section("retired_type")]), [])

    def test_manual_products_override_the_rule(self):
        pick = self.products[2]
        blocks = build_page(request(), [section("best_sellers", product_ids=[pick.pk])])
        self.assertEqual([p.pk for p in blocks[0]["products"]], [pick.pk])

    def test_category_blocks_use_chosen_categories_else_those_with_products(self):
        empty = make_category("Empty Cat")
        auto = build_page(request(), [section("category_products")])
        self.assertEqual([b["category"].pk for b in auto[0]["blocks"]], [self.cat.pk])
        chosen = build_page(request(), [section("category_products", category_ids=[empty.pk])])
        self.assertEqual(chosen, [])        # chosen but empty: the section hides itself

    def test_local_stores_follow_the_visitors_emirate(self):
        make_vendor(slug="engine-sharjah", emirate="Sharjah")
        req = request()
        everyone = resolve_section(section("local_stores"), req, set())
        self.assertGreaterEqual(len(everyone["stores"]), 2)
        req.session["delivery_emirate"] = "Sharjah"
        only = resolve_section(section("local_stores"), req, set())
        self.assertEqual([s.slug for s in only["stores"]], ["engine-sharjah"])

    def test_every_registry_type_has_an_enum_value_and_a_template_file(self):
        from pathlib import Path

        from django.conf import settings

        from cms.models import HomepageSectionType

        self.assertEqual(set(REGISTRY), set(HomepageSectionType.values))
        for spec in REGISTRY.values():
            self.assertTrue((Path(settings.BASE_DIR) / "templates" / spec.template).exists(), spec.template)


class SnapshotTests(TestCase):
    def setUp(self):
        cache.clear()
        HomepageSection.objects.all().delete()

    def test_snapshot_carries_the_builder_fields_and_m2m_ids(self):
        vendor = make_vendor(slug="snap-v")
        cat = make_category("Snap Cat")
        product = make_product(vendor, category=cat)
        sec = HomepageSection.objects.create(section_type="best_sellers", title="Hot", item_limit=6, layout="carousel", display_order=5)
        sec.categories.add(cat)
        sec.vendors.add(vendor)
        sec.products.add(product)
        snap = build_homepage_sections_snapshot()[0]
        self.assertEqual((snap["title"], snap["item_limit"], snap["layout"]), ("Hot", 6, "carousel"))
        self.assertEqual((snap["category_ids"], snap["vendor_ids"], snap["product_ids"]), ([cat.pk], [vendor.pk], [product.pk]))

    def test_inactive_sections_are_left_out_unless_asked_for(self):
        HomepageSection.objects.create(section_type="benefits", is_active=False)
        self.assertEqual(build_homepage_sections_snapshot(), [])
        self.assertEqual(len(build_homepage_sections_snapshot(include_inactive=True)), 1)

    def test_editing_links_refreshes_the_cached_snapshot(self):
        sec = HomepageSection.objects.create(section_type="best_sellers")
        self.assertEqual(get_active_homepage_sections()[0]["category_ids"], [])
        cat = make_category("Cached Cat")
        sec.categories.add(cat)
        self.assertEqual(get_active_homepage_sections()[0]["category_ids"], [cat.pk])

    def test_fresh_install_is_seeded_with_every_section_type_once(self):
        from cms.apps import DEFAULT_HOMEPAGE_SECTIONS, _seed_homepage

        HomepageSection.objects.all().delete()
        _seed_homepage(sender=None)
        self.assertEqual(HomepageSection.objects.count(), len(DEFAULT_HOMEPAGE_SECTIONS))
        self.assertEqual({d[0] for d in DEFAULT_HOMEPAGE_SECTIONS}, set(REGISTRY))
        HomepageSection.objects.filter(section_type="benefits").update(is_active=False)
        _seed_homepage(sender=None)          # an admin's layout is never touched again
        self.assertFalse(HomepageSection.objects.get(section_type="benefits").is_active)

    def test_the_old_pre_builder_layout_is_replaced_once(self):
        from cms.apps import _seed_homepage

        HomepageSection.objects.all().delete()
        for kind in ("shop_by_category", "new_arrivals", "reviews"):
            HomepageSection.objects.create(section_type=kind)
        _seed_homepage(sender=None)
        self.assertTrue(HomepageSection.objects.filter(section_type="hero_slider").exists())
