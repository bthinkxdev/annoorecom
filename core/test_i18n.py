"""Arabic on the storefront: shop content falls back to English, and no storefront string misses its translation."""

from __future__ import annotations

import ast
import gettext
import os
import re
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.test import Client, SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import translation
from django.utils.translation.template import templatize

from catalog.models import Category
from core import i18n
from core.templatetags import storefront_tags
from vendors.testing import make_category, make_product, make_vendor


def _arabic_client(client):
    client.cookies[settings.LANGUAGE_COOKIE_NAME] = "ar"
    return client


class _Obj:
    def __init__(self, **values):
        self.__dict__.update(values)


class LocalizedTests(SimpleTestCase):
    def test_english_always_shows_the_english_text(self):
        with translation.override("en"):
            self.assertEqual(i18n.localized(_Obj(name="Dates", name_ar="تمور"), "name"), "Dates")

    def test_arabic_shows_the_arabic_text_when_it_is_filled_in(self):
        with translation.override("ar"):
            self.assertEqual(i18n.localized(_Obj(name="Dates", name_ar="تمور"), "name"), "تمور")

    def test_arabic_falls_back_to_english_when_empty_or_missing(self):
        with translation.override("ar"):
            self.assertEqual(i18n.localized(_Obj(name="Dates", name_ar=""), "name"), "Dates")
            self.assertEqual(i18n.localized(_Obj(name="Dates", name_ar="   "), "name"), "Dates")
            self.assertEqual(i18n.localized(_Obj(name="Dates"), "name"), "Dates")

    def test_works_on_dicts_and_none(self):
        with translation.override("ar"):
            self.assertEqual(i18n.localized({"name": "Dates", "name_ar": "تمور"}, "name"), "تمور")
            self.assertEqual(i18n.localized({"name": "Dates"}, "name"), "Dates")
            self.assertEqual(i18n.localized(None, "name"), "")

    def test_dirham_sign_is_arabic_only_in_arabic(self):
        with translation.override("en"):
            self.assertEqual(i18n.currency_symbol("AED"), "AED")
        with translation.override("ar"):
            self.assertEqual(i18n.currency_symbol("AED"), i18n.AED_SYMBOL_AR)
            self.assertEqual(i18n.currency_symbol("USD"), "USD")

    def test_alt_text_falls_back_to_the_product_name(self):
        photo, product = _Obj(alt_text="", alt_text_ar=""), _Obj(name="Dates", name_ar="تمور")
        with translation.override("en"):
            self.assertEqual(storefront_tags.loc_alt(photo, product), "Dates")
        with translation.override("ar"):
            self.assertEqual(storefront_tags.loc_alt(photo, product), "تمور")
            self.assertEqual(storefront_tags.loc_alt(_Obj(alt_text="x", alt_text_ar="ص"), product), "ص")


class ArabicStorefrontTests(TestCase):
    def setUp(self):
        cache.clear()
        self.vendor = make_vendor(slug="ar-store", store_name="Palm Store", store_name_ar="متجر النخيل")
        self.category = make_category("Sweets")
        Category.objects.filter(pk=self.category.pk).update(name_ar="حلويات")
        self.category.refresh_from_db()
        self.product = make_product(self.vendor, name="Khalas Dates", category=self.category, name_ar="تمر خلاص")
        self.plain = make_product(self.vendor, name="Plain Rice", category=self.category)

    def test_product_page_is_arabic_in_arabic_and_english_otherwise(self):
        url = reverse("catalog:pdp", kwargs={"slug": self.product.slug})
        english = Client().get(url, HTTP_ACCEPT_LANGUAGE="en")
        self.assertContains(english, "Khalas Dates")
        self.assertNotContains(english, "تمر خلاص")
        response = _arabic_client(Client()).get(url)
        self.assertContains(response, "تمر خلاص")
        self.assertContains(response, "متجر النخيل")
        self.assertContains(response, "حلويات")
        self.assertNotContains(response, "Khalas Dates")

    def test_a_product_without_an_arabic_name_shows_the_english_one(self):
        response = _arabic_client(self.client).get(reverse("catalog:pdp", kwargs={"slug": self.plain.slug}))
        self.assertContains(response, "Plain Rice")

    def test_listing_shows_arabic_names_and_arabic_search_finds_the_product(self):
        response = _arabic_client(self.client).get(reverse("catalog:plp"), {"q": "خلاص"})
        self.assertContains(response, "تمر خلاص")
        self.assertNotContains(response, "Plain Rice")

    def test_english_search_still_works_in_arabic(self):
        response = _arabic_client(self.client).get(reverse("catalog:plp"), {"q": "Plain"})
        self.assertContains(response, "Plain Rice")

    def test_category_and_store_pages(self):
        client = _arabic_client(self.client)
        self.assertContains(client.get(reverse("catalog:plp-category", kwargs={"category_slug": self.category.slug})), "حلويات")
        self.assertContains(client.get(reverse("vendors:store-home", kwargs={"slug": self.vendor.slug})), "متجر النخيل")
        self.assertContains(client.get(reverse("vendors:stores")), "متجر النخيل")

    def test_amounts_use_the_arabic_dirham_sign(self):
        url = reverse("catalog:pdp", kwargs={"slug": self.product.slug})
        self.assertContains(_arabic_client(Client()).get(url), i18n.AED_SYMBOL_AR)
        english = Client().get(url, HTTP_ACCEPT_LANGUAGE="en")
        self.assertNotContains(english, i18n.AED_SYMBOL_AR)

    def test_search_suggestions_match_the_arabic_name(self):
        response = _arabic_client(self.client).get(reverse("catalog:search-suggest"), {"q": "خلاص"}, HTTP_HX_REQUEST="true")
        self.assertContains(response, "تمر خلاص")


class OrderSnapshotTests(TestCase):
    def test_a_new_order_keeps_the_arabic_names_and_shows_them_in_arabic(self):
        from vendors.testing import make_cart, place_cod_order

        vendor = make_vendor(slug="ar-order")
        product = make_product(vendor, name="Khalas Dates", name_ar="تمر خلاص")
        order = place_cod_order(make_cart([(product, 1)]))
        item = order.items.get()
        self.assertEqual((item.product_name, item.product_name_ar), ("Khalas Dates", "تمر خلاص"))
        with translation.override("ar"):
            self.assertEqual(item.display_name, "تمر خلاص")
        with translation.override("en"):
            self.assertEqual(item.display_name, "Khalas Dates")

    def test_an_order_placed_before_arabic_names_existed_uses_the_products_current_arabic_name(self):
        from orders.models import OrderItem

        product = make_product(make_vendor(slug="ar-old-order"), name="Khalas Dates", name_ar="تمر خلاص")
        item = OrderItem(product_name="Khalas Dates", product=product)
        with translation.override("ar"):
            self.assertEqual(item.display_name, "تمر خلاص")


# --- every storefront string has an Arabic translation ---------------------------------------------------

ROOT = Path(settings.BASE_DIR)
SKIP_DIRS = {".venv", "venv", "node_modules", "staticfiles", "media", ".git", "migrations", "locale", "loadtests", "__pycache__", "docs"}
#Staff-facing screens (admin dashboard, vendor portal, invoices) are English-only by design.
STAFF_ONLY = (
    "dashboard/", "vendors/templates/vendors/portal/", "coupons/templates/coupons/portal/", "templates/shared/",
    "templates/auth/portal_base", "vendors/templates/vendors/_auth_base", "vendors/templates/vendors/login",
    "vendors/templates/vendors/register", "vendors/templates/vendors/password_", "vendors/templates/vendors/accept_invite",
    "vendors/templates/vendors/emails", "vendors/views/portal", "vendors/views/onboarding", "vendors/views/staff",
    "vendors/services", "vendors/forms", "vendors/notifications", "finance/", "reports/", "payments/admin", "marketing/",
    "/tests", "test_", "templates/admin/",
)
_LITERAL = r"u(?P<q>['\"])(?P<s>(?:\\.|(?!(?P=q)).)*)(?P=q)"
_GETTEXT = re.compile(r"(?<![\w.])(?:gettext|_)\(\s*" + _LITERAL + r"\s*\)")
_NGETTEXT = re.compile(r"ngettext\(\s*u(['\"])((?:\\.|(?!\1).)*)\1\s*,\s*u(['\"])((?:\\.|(?!\3).)*)\3")
_PGETTEXT = re.compile(r"pgettext\(\s*u(['\"])((?:\\.|(?!\1).)*)\1\s*,\s*u(['\"])((?:\\.|(?!\3).)*)\3\s*\)")


def _unquote(raw: str, quote: str) -> str:
    return ast.literal_eval("u" + quote + raw + quote)


def _storefront_strings() -> dict[tuple[str | None, str], str]:
    """(context, msgid) -> a file that uses it, for every translatable string outside the staff-only screens."""
    found: dict[tuple[str | None, str], str] = {}
    for directory, subdirs, files in os.walk(ROOT):
        subdirs[:] = [d for d in subdirs if d not in SKIP_DIRS]
        for name in files:
            path = Path(directory, name)
            relative = path.relative_to(ROOT).as_posix()
            if any(marker in relative for marker in STAFF_ONLY):
                continue
            if name.endswith(".html") or (name.endswith(".txt") and "/emails/" in relative):
                compiled = templatize(path.read_text(encoding="utf-8", errors="ignore"), origin=str(path))
                for m in _GETTEXT.finditer(compiled):
                    found.setdefault((None, _unquote(m.group("s"), m.group("q"))), relative)
                for m in _NGETTEXT.finditer(compiled):
                    found.setdefault((None, _unquote(m.group(2), m.group(1))), relative)
                for m in _PGETTEXT.finditer(compiled):
                    found.setdefault((_unquote(m.group(2), m.group(1)), _unquote(m.group(4), m.group(3))), relative)
            elif name.endswith(".py"):
                try:
                    tree = ast.parse(path.read_text(encoding="utf-8"))
                except SyntaxError:
                    continue
                for node in ast.walk(tree):
                    if not isinstance(node, ast.Call):
                        continue
                    func = getattr(node.func, "id", getattr(node.func, "attr", ""))
                    args = [a.value if isinstance(a, ast.Constant) and isinstance(a.value, str) else None for a in node.args[:2]]
                    if func in ("_", "gettext", "gettext_lazy", "ngettext", "ngettext_lazy") and args and args[0]:
                        found.setdefault((None, args[0]), relative)
                    elif func in ("pgettext", "pgettext_lazy") and len(args) > 1 and args[0] and args[1]:
                        found.setdefault((args[0], args[1]), relative)
    return found


class ArabicStringCoverageTests(SimpleTestCase):
    def test_every_storefront_string_has_an_arabic_translation(self):
        with open(ROOT / "locale" / "ar" / "LC_MESSAGES" / "django.mo", "rb") as handle:
            catalog = gettext.GNUTranslations(handle)._catalog
        missing = []
        for (context, msgid), relative in sorted(_storefront_strings().items(), key=lambda kv: kv[0][1]):
            key = msgid if context is None else f"{context}\x04{msgid}"
            if not (catalog.get(key) or catalog.get((key, 0))):
                missing.append(f"{relative}: {msgid!r}")
        self.assertEqual(
            missing, [],
            "Add these to locale/ar/LC_MESSAGES/django.po and recompile django.mo:\n" + "\n".join(missing),
        )


class CmsArabicTests(TestCase):
    def test_homepage_snapshot_and_hero_slides_carry_the_arabic_text(self):
        from cms.models import HeroSlide, HomepageSection
        from cms.selectors import get_hero_slides
        from cms.services import build_homepage_sections_snapshot

        cache.clear()
        HomepageSection.objects.all().delete()
        HomepageSection.objects.create(section_type="best_sellers", title="Hot", title_ar="الأكثر رواجًا", subtitle="Now", subtitle_ar="الآن")
        (section,) = build_homepage_sections_snapshot()
        with translation.override("ar"):
            self.assertEqual((i18n.localized(section, "title"), i18n.localized(section, "subtitle")), ("الأكثر رواجًا", "الآن"))
        with translation.override("en"):
            self.assertEqual(i18n.localized(section, "title"), "Hot")
        slide = HeroSlide.objects.create(title="Big sale", title_ar="تخفيضات كبرى", image="hero/x.jpg")
        (entry,) = [s for s in get_hero_slides() if s["title"] == "Big sale"]
        self.assertEqual(entry["title_ar"], "تخفيضات كبرى")
        slide.delete()

    def test_policy_page_and_faq_show_arabic(self):
        from cms.models import FAQItem, PolicyDocument

        PolicyDocument.objects.create(title="Privacy", title_ar="الخصوصية", slug="privacy-ar", body="<h2>One</h2><p>English body</p>",
                                      body_ar="<h2>أولًا</h2><p>نص عربي</p>", is_published=True)
        FAQItem.objects.create(question="Where?", question_ar="أين؟", answer="Here", answer_ar="هنا", is_published=True)
        client = _arabic_client(Client())
        policy = client.get(reverse("core:policy", args=["privacy-ar"]))
        self.assertContains(policy, "نص عربي")
        self.assertNotContains(policy, "English body")
        self.assertContains(client.get(reverse("core:faq")), "أين؟")
        self.assertContains(Client().get(reverse("core:faq"), HTTP_ACCEPT_LANGUAGE="en"), "Where?")


class InvoiceStaysEnglishTests(TestCase):
    def test_the_invoice_is_english_even_when_the_viewer_browses_in_arabic(self):
        from django.template.loader import render_to_string

        from vendors.testing import make_cart, place_cod_order

        vendor = make_vendor(slug="ar-invoice")
        product = make_product(vendor, name="Khalas Dates", name_ar="تمر خلاص")
        order = place_cod_order(make_cart([(product, 1)]))
        with translation.override("ar"):
            html = render_to_string("shared/_invoice_body.html", {"order": order, "site_settings": None})
        self.assertIn("Khalas Dates", html)
        self.assertNotIn("تمر خلاص", html)


class StaffScreensStayEnglishTests(TestCase):
    ARABIC_LETTERS = re.compile(r"[\u0600-\u06FF]")

    def setUp(self):
        from vendors.testing import make_cart, place_cod_order

        self.vendor = make_vendor(slug="ar-staff")
        order = place_cod_order(make_cart([(make_product(self.vendor), 1)]))
        self.vendor_order = order.vendor_orders.get(vendor=self.vendor)
        self.client = _arabic_client(Client())
        self.client.force_login(self.vendor.user)

    def test_vendor_portal_is_english_for_a_visitor_who_chose_arabic(self):
        response = self.client.get(reverse("vendors:portal-orders"))
        self.assertEqual(response["Content-Language"], "en")
        self.assertContains(response, self.vendor_order.reference)
        self.assertIsNone(self.ARABIC_LETTERS.search(response.content.decode()), "Arabic text leaked into the vendor portal")

    def test_vendor_login_and_django_admin_are_english_too(self):
        self.client.logout()
        for url in (reverse("vendors:login"), reverse("admin:login")):
            self.assertEqual(self.client.get(url)["Content-Language"], "en", url)

    def test_the_storefront_is_still_arabic_for_the_same_visitor(self):
        self.client.get(reverse("vendors:portal-orders"))
        response = self.client.get(reverse("core:faq"))
        self.assertEqual(response["Content-Language"], "ar")
        self.assertEqual(self.client.cookies[settings.LANGUAGE_COOKIE_NAME].value, "ar")
