"""Homepage Builder (dashboard): picker, create/edit form, ordering, toggle, delete, validation, permissions, audit."""

from __future__ import annotations

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape

from cms.homepage_registry import GROUPS, PRODUCT_RULES, REGISTRY
from cms.models import HomepageSection, HomepageSectionType as T
from cms.selectors import HOMEPAGE_SECTIONS_CACHE_KEY
from core.models import AuditLog
from core.roles import ensure_role_groups
from vendors.testing import make_category, make_product, make_vendor

User = get_user_model()
PW = "Str0ng-Passw0rd-2026"


def dt(delta_hours: int) -> str:
    return (timezone.localtime() + timedelta(hours=delta_hours)).strftime("%Y-%m-%dT%H:%M")


def tiny_png() -> bytes:
    import io

    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), "red").save(buffer, "PNG")
    return buffer.getvalue()


class BuilderBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        ensure_role_groups()
        cls.admin = User.objects.create_superuser("hb-admin", "hb-admin@example.com", PW)

    def setUp(self):
        HomepageSection.objects.all().delete()  # the default layout is seeded after migrate; start from an empty page
        cache.clear()
        self.client.force_login(self.admin)

    def make(self, section_type=T.NEW_ARRIVALS, order=10, **kw) -> HomepageSection:
        return HomepageSection.objects.create(section_type=section_type, display_order=order, **kw)

    def create_url(self, section_type) -> str:
        return f"{reverse('dashboard:homepagesection-create')}?type={section_type}"

    def audit_actions(self) -> list[str]:
        return list(AuditLog.objects.filter(category="cms").values_list("action", flat=True))


class PickerAndListTests(BuilderBase):
    def test_picker_lists_every_registry_type_grouped(self):
        response = self.client.get(reverse("dashboard:homepagesection-list"))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        for _key, label in GROUPS:
            self.assertIn(escape(label), html)
        for spec in REGISTRY.values():
            self.assertIn(f"?type={spec.type}", html)
            self.assertIn(escape(spec.label), html)
        self.assertIn("/?preview=1", html)

    def test_list_shows_status_and_order(self):
        self.make(T.NEW_ARRIVALS, 10, title="First")
        self.make(T.BEST_SELLERS, 20, title="Off", is_active=False)
        self.make(T.REVIEWS, 30, title="Soon", starts_at=timezone.now() + timedelta(days=1))
        self.make(T.FEATURED_PRODUCTS, 40, title="Gone", ends_at=timezone.now() - timedelta(days=1))
        response = self.client.get(reverse("dashboard:homepagesection-list"))
        statuses = [row["status"] for row in response.context["rows"]]
        self.assertEqual(statuses, ["live", "disabled", "scheduled", "ended"])
        self.assertEqual([r["section"].title for r in response.context["rows"]], ["First", "Off", "Soon", "Gone"])

    def test_unsupported_legacy_type_is_listed_and_deletable_not_editable(self):
        legacy = self.make("instagram_gallery", 10)
        response = self.client.get(reverse("dashboard:homepagesection-list"))
        self.assertContains(response, "Unsupported type")
        edit = self.client.get(reverse("dashboard:homepagesection-update", args=[legacy.pk]))
        self.assertRedirects(edit, reverse("dashboard:homepagesection-list"))
        self.client.post(reverse("dashboard:homepagesection-delete", args=[legacy.pk]))
        self.assertFalse(HomepageSection.objects.exists())


class FormTests(BuilderBase):
    def test_create_products_section_with_categories_and_manual_products(self):
        vendor = make_vendor(slug="hb-shop")
        category = make_category("Gadgets")
        p1 = make_product(vendor, name="Alpha Phone", category=category)
        p2 = make_product(vendor, name="Beta Phone", category=category)
        response = self.client.post(self.create_url(T.NEW_ARRIVALS), {
            "title": "Fresh drops", "subtitle": "Just in", "is_active": "on", "dedupe": "on",
            "layout": "carousel", "item_limit": "8", "rule": "new_arrivals", "view_all_url": "/shop/?new_arrival=1",
            "categories": [category.pk], "products": [p1.pk, p2.pk],
        })
        self.assertRedirects(response, reverse("dashboard:homepagesection-list"))
        section = HomepageSection.objects.get()
        self.assertEqual(section.section_type, T.NEW_ARRIVALS)
        self.assertEqual((section.title, section.layout, section.item_limit, section.rule), ("Fresh drops", "carousel", 8, "new_arrivals"))
        self.assertEqual(set(section.categories.values_list("pk", flat=True)), {category.pk})
        self.assertEqual(set(section.products.values_list("pk", flat=True)), {p1.pk, p2.pk})
        snapshot = cache.get(HOMEPAGE_SECTIONS_CACHE_KEY)
        self.assertIsNotNone(snapshot)
        entry = next(s for s in snapshot if s["id"] == section.pk)
        self.assertEqual(entry["product_ids"], sorted([p1.pk, p2.pk]))
        self.assertEqual(entry["category_ids"], [category.pk])
        self.assertEqual(entry["layout"], "carousel")
        self.assertIn("homepage_section.created", self.audit_actions())

    def test_new_sections_are_appended_after_the_last_one(self):
        self.make(T.NEW_ARRIVALS, 40)
        self.client.post(self.create_url(T.REVIEWS), {"layout": "grid", "dedupe": "on"})
        self.assertEqual(HomepageSection.objects.get(section_type=T.REVIEWS).display_order, 50)

    def test_form_hides_unsupported_controls(self):
        response = self.client.get(self.create_url(T.REVIEWS))  # supports only the item limit
        html = response.content.decode()
        fields = response.context["form"].fields
        self.assertEqual(set(fields), {"title", "title_ar", "subtitle", "subtitle_ar", "is_active", "starts_at", "ends_at", "view_all_url", "dedupe", "item_limit"})
        for name in ("desktop_banner", "categories", "vendors", "products", "rule", "layout", "cards_text"):
            self.assertNotIn(f'name="{name}"', html)
        self.assertIn('name="item_limit"', html)
        products_form = self.client.get(self.create_url(T.BEST_SELLERS)).content.decode()
        for name in ("desktop_banner", "mobile_banner", "categories", "vendors", "rule", "layout", "item_limit", "hp-product-q"):
            self.assertIn(name, products_form)
        self.assertNotIn("cards_text", products_form)

    def test_rule_choices_are_limited_to_the_type(self):
        form = self.client.get(self.create_url(T.CATEGORY_PRODUCTS)).context["form"]
        self.assertEqual([v for v, _ in form.fields["rule"].choices][1:], list(PRODUCT_RULES))
        self.assertIn("rule", self.client.get(self.create_url(T.BEST_SELLERS)).context["form"].fields)
        self.assertNotIn("rule", self.client.get(self.create_url(T.RECENTLY_VIEWED)).context["form"].fields)

    def test_placeholders_use_registry_defaults(self):
        html = self.client.get(self.create_url(T.TODAYS_DEALS)).content.decode()
        self.assertIn('placeholder="Today&#x27;s Deals"', html)
        self.assertIn('placeholder="/shop/?deals=1"', html)

    def test_edit_updates_and_audits_changes(self):
        section = self.make(T.BEST_SELLERS, 10, title="Old")
        response = self.client.post(reverse("dashboard:homepagesection-update", args=[section.pk]), {
            "title": "New", "layout": "grid", "dedupe": "on", "is_active": "on", "rule": "featured",
        })
        self.assertRedirects(response, reverse("dashboard:homepagesection-list"))
        section.refresh_from_db()
        self.assertEqual((section.title, section.rule), ("New", "featured"))
        entry = AuditLog.objects.get(action="homepage_section.updated")
        self.assertEqual(entry.changes["title"], {"from": "Old", "to": "New"})
        self.assertEqual(entry.actor, self.admin)

    def test_marketing_cards_are_stored_in_config(self):
        response = self.client.post(self.create_url(T.MARKETING_FEATURES), {
            "layout": "grid", "dedupe": "on",
            "cards_text": "Free delivery | Over AED 100 | /shop/\nSell with us\n\n",
        })
        self.assertEqual(response.status_code, 302)
        cards = HomepageSection.objects.get().config["cards"]
        self.assertEqual(cards, [
            {"title": "Free delivery", "text": "Over AED 100", "url": "/shop/"},
            {"title": "Sell with us", "text": "", "url": ""},
        ])
        edit = self.client.get(reverse("dashboard:homepagesection-update", args=[HomepageSection.objects.get().pk]))
        self.assertContains(edit, "Free delivery | Over AED 100 | /shop/")

    def test_marketing_card_with_javascript_link_is_rejected(self):
        response = self.client.post(self.create_url(T.MARKETING_FEATURES), {
            "layout": "grid", "cards_text": "Bad | x | javascript:alert(1)",
        })
        self.assertEqual(response.status_code, 200)
        self.assertIn("cards_text", response.context["form"].errors)
        self.assertFalse(HomepageSection.objects.exists())

    def test_unknown_section_type_is_rejected(self):
        for url in (self.create_url("not_a_type"), reverse("dashboard:homepagesection-create")):
            self.assertRedirects(self.client.get(url), reverse("dashboard:homepagesection-list"))
            self.client.post(url, {"title": "x", "layout": "grid"})
        self.assertFalse(HomepageSection.objects.exists())


class ValidationTests(BuilderBase):
    def post(self, section_type=T.NEW_ARRIVALS, **data):
        payload = {"layout": "grid", "dedupe": "on", **data}
        return self.client.post(self.create_url(section_type), payload)

    def assertRejected(self, response, field):
        self.assertEqual(response.status_code, 200)
        self.assertIn(field, response.context["form"].errors)
        self.assertFalse(HomepageSection.objects.exists())

    def test_end_must_be_after_start(self):
        self.assertRejected(self.post(starts_at=dt(48), ends_at=dt(24)), "ends_at")

    def test_valid_schedule_is_saved(self):
        self.assertEqual(self.post(starts_at=dt(1), ends_at=dt(48)).status_code, 302)
        section = HomepageSection.objects.get()
        self.assertLess(section.starts_at, section.ends_at)

    def test_rule_must_be_allowed_for_the_type(self):
        self.assertRejected(self.post(rule="nonsense"), "rule")
        # a type without a rule control ignores a posted rule instead of storing it
        self.assertEqual(self.post(T.RECENTLY_VIEWED, rule="best_sellers").status_code, 302)
        self.assertEqual(HomepageSection.objects.get().rule, "")

    def test_item_limit_range(self):
        self.assertRejected(self.post(item_limit="0"), "item_limit")
        self.assertRejected(self.post(item_limit="25"), "item_limit")

    def test_view_all_url_must_be_a_safe_link(self):
        for bad in ("javascript:alert(1)", "http://evil.example", "//evil.example", "data:text/html,x", "/has space", "shop"):
            with self.subTest(bad=bad):
                self.assertRejected(self.post(view_all_url=bad), "view_all_url")
        for good in ("/shop/?deals=1", "https://example.com/offers"):
            with self.subTest(good=good):
                self.assertEqual(self.post(view_all_url=good).status_code, 302)
                HomepageSection.objects.all().delete()

    def test_manual_products_must_be_marketplace_visible(self):
        hidden = make_product(make_vendor(slug="hb-hidden"), is_marketplace_visible=False)
        self.assertRejected(self.post(products=[hidden.pk]), "products")

    def test_banner_validation(self):
        png = tiny_png()
        self.assertRejected(self.post(T.SHOP_BY_CATEGORY, desktop_banner=SimpleUploadedFile("x.png", b"not an image", "image/png")), "desktop_banner")
        big = SimpleUploadedFile("big.png", png + b"\x00" * (3 * 1024 * 1024 + 1), "image/png")
        self.assertRejected(self.post(T.SHOP_BY_CATEGORY, desktop_banner=big), "desktop_banner")
        gif = SimpleUploadedFile("a.gif", b"GIF89a\x01\x00\x01\x00\x00\x00\x00;", "image/gif")
        self.assertRejected(self.post(T.SHOP_BY_CATEGORY, desktop_banner=gif), "desktop_banner")

    def test_banner_upload_is_stored(self):
        png = tiny_png()
        import tempfile

        with override_settings(MEDIA_ROOT=tempfile.mkdtemp()):
            response = self.post(T.SHOP_BY_CATEGORY, desktop_banner=SimpleUploadedFile("ok.png", png, "image/png"))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(HomepageSection.objects.get().desktop_banner.name.startswith("cms/sections/"))


class OrderToggleDeleteTests(BuilderBase):
    def setUp(self):
        super().setUp()
        self.a = self.make(T.NEW_ARRIVALS, 7)
        self.b = self.make(T.BEST_SELLERS, 7)   # duplicate orders must still renumber cleanly
        self.c = self.make(T.REVIEWS, 30)

    def order(self):
        return list(HomepageSection.objects.order_by("display_order", "id").values_list("pk", flat=True))

    def move(self, section, direction):
        return self.client.post(reverse("dashboard:homepagesection-move", args=[section.pk]), {"direction": direction})

    def test_move_down_and_up_renumber_in_steps_of_ten(self):
        self.assertEqual(self.move(self.a, "down").status_code, 302)
        self.assertEqual(self.order(), [self.b.pk, self.a.pk, self.c.pk])
        self.assertEqual(list(HomepageSection.objects.order_by("display_order").values_list("display_order", flat=True)), [10, 20, 30])
        self.move(self.c, "up")
        self.assertEqual(self.order(), [self.b.pk, self.c.pk, self.a.pk])
        self.assertEqual(self.audit_actions().count("homepage_section.moved"), 2)

    def test_move_at_the_edge_is_a_noop(self):
        self.move(self.a, "up")
        self.assertEqual(self.order(), [self.a.pk, self.b.pk, self.c.pk])
        self.assertNotIn("homepage_section.moved", self.audit_actions())

    def test_move_refreshes_the_homepage_cache(self):
        self.move(self.a, "down")
        snapshot = cache.get(HOMEPAGE_SECTIONS_CACHE_KEY)
        self.assertEqual([s["id"] for s in snapshot], [self.b.pk, self.a.pk, self.c.pk])

    def test_bad_direction_is_400(self):
        self.assertEqual(self.move(self.a, "sideways").status_code, 400)

    def test_toggle(self):
        url = reverse("dashboard:homepagesection-toggle", args=[self.a.pk])
        self.client.post(url)
        self.a.refresh_from_db()
        self.assertFalse(self.a.is_active)
        self.client.post(url)
        self.a.refresh_from_db()
        self.assertTrue(self.a.is_active)
        self.assertEqual(self.audit_actions().count("homepage_section.toggled"), 2)

    def test_delete(self):
        response = self.client.post(reverse("dashboard:homepagesection-delete", args=[self.b.pk]))
        self.assertRedirects(response, reverse("dashboard:homepagesection-list"))
        self.assertFalse(HomepageSection.objects.filter(pk=self.b.pk).exists())
        self.assertIn("homepage_section.deleted", self.audit_actions())
        self.assertNotIn(self.b.pk, [s["id"] for s in cache.get(HOMEPAGE_SECTIONS_CACHE_KEY)])

    def test_state_changes_are_post_only(self):
        for name, args in (("toggle", [self.a.pk]), ("move", [self.a.pk]), ("delete", [self.a.pk])):
            self.assertEqual(self.client.get(reverse(f"dashboard:homepagesection-{name}", args=args)).status_code, 405)
        self.assertTrue(HomepageSection.objects.filter(pk=self.a.pk).exists())


class ProductSearchTests(BuilderBase):
    def test_search_returns_marketplace_products_only_limited_to_twenty(self):
        vendor = make_vendor(slug="hb-search")
        for i in range(22):
            make_product(vendor, name=f"Widget {i:02d}")
        make_product(vendor, name="Widget hidden", is_marketplace_visible=False)
        make_product(vendor, name="Other", sku="ZED-77")
        url = reverse("dashboard:homepagesection-product-search")
        html = self.client.get(url, {"q": "widget"}).content.decode()
        self.assertEqual(html.count('class="form-check-input mt-0 hp-product-option"'), 20)
        self.assertNotIn("Widget hidden", html)
        self.assertIn("Other", self.client.get(url, {"q": "zed-77"}).content.decode())
        self.assertIn("Type a product name", self.client.get(url).content.decode())


class PermissionTests(BuilderBase):
    def staff(self, role=None, perms=()):
        n = User.objects.count()
        user = User.objects.create_user(f"hb{n}", f"hb{n}@example.com", PW)
        if role:
            user.groups.add(Group.objects.get(name=role))
        for code in perms:
            user.user_permissions.add(Permission.objects.get(codename=code, content_type__app_label="core"))
        return user

    def urls(self, section):
        return [
            ("get", reverse("dashboard:homepagesection-list")),
            ("get", reverse("dashboard:homepagesection-create") + f"?type={T.REVIEWS}"),
            ("get", reverse("dashboard:homepagesection-update", args=[section.pk])),
            ("get", reverse("dashboard:homepagesection-product-search")),
            ("post", reverse("dashboard:homepagesection-toggle", args=[section.pk])),
            ("post", reverse("dashboard:homepagesection-move", args=[section.pk])),
            ("post", reverse("dashboard:homepagesection-delete", args=[section.pk])),
        ]

    def test_anonymous_is_redirected_to_dashboard_login(self):
        section = self.make()
        self.client.logout()
        for method, url in self.urls(section):
            response = getattr(self.client, method)(url)
            self.assertEqual(response.status_code, 302, url)
            self.assertTrue(response["Location"].startswith(reverse("dashboard:login")), url)
        self.assertTrue(HomepageSection.objects.filter(pk=section.pk, is_active=True).exists())

    def test_staff_without_manage_content_gets_403(self):
        section = self.make()
        self.client.force_login(self.staff(perms=("manage_orders",)))
        for method, url in self.urls(section):
            self.assertEqual(getattr(self.client, method)(url).status_code, 403, url)
        self.assertTrue(HomepageSection.objects.filter(pk=section.pk, is_active=True).exists())

    def test_staff_with_manage_content_can_use_the_builder(self):
        self.client.force_login(self.staff(perms=("manage_content",)))
        self.assertEqual(self.client.get(reverse("dashboard:homepagesection-list")).status_code, 200)
        self.assertEqual(self.client.get(self.create_url(T.REVIEWS)).status_code, 200)

    def test_csrf_is_enforced_on_state_changes(self):
        from django.test import Client

        section = self.make()
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.admin)
        self.assertEqual(strict.post(reverse("dashboard:homepagesection-toggle", args=[section.pk])).status_code, 403)
        self.assertEqual(strict.post(reverse("dashboard:homepagesection-delete", args=[section.pk])).status_code, 403)
        self.assertTrue(HomepageSection.objects.filter(pk=section.pk, is_active=True).exists())
