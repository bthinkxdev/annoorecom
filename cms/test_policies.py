"""Policy documents, About / Help pages, retired gifting leftovers and the branded error pages."""

from __future__ import annotations

import datetime

from django.core.cache import cache
from django.template.loader import render_to_string
from django.test import TestCase
from django.urls import NoReverseMatch, reverse

from cms.default_policies import POLICY_SLUG_ORDER
from cms.models import HomepageSection, HomepageSectionType, PolicyDocument
from core.models import SiteSettings
from vendors.testing import make_product, make_vendor


class SeededPoliciesTests(TestCase):
    def test_all_default_policies_are_seeded_and_published(self):
        slugs = set(PolicyDocument.objects.filter(is_published=True).values_list("slug", flat=True))
        self.assertTrue(set(POLICY_SLUG_ORDER) <= slugs)
        self.assertEqual(len(POLICY_SLUG_ORDER), 7)

    def test_seeding_never_overwrites_admin_edits(self):
        from cms.apps import _seed_policies

        PolicyDocument.objects.filter(slug="cookie-policy").update(body="<h2>Mine</h2>", version="9.9")
        _seed_policies(sender=None)
        doc = PolicyDocument.objects.get(slug="cookie-policy")
        self.assertEqual((doc.body, doc.version), ("<h2>Mine</h2>", "9.9"))

    def test_seeded_text_has_no_gateway_or_refund_promises(self):
        for doc in PolicyDocument.objects.all():
            body = doc.body.lower()
            self.assertNotIn("payment gateway", body, doc.slug)
            self.assertNotIn("replacement or a full refund", body, doc.slug)
            self.assertIn("legal review", body, doc.slug)


class PolicyPageTests(TestCase):
    def setUp(self):
        cache.clear()  # the policy list is cached for 5 minutes; bulk .update() calls bypass the invalidating signal

    def test_page_shows_version_dates_numbered_sections_and_sidebar(self):
        PolicyDocument.objects.filter(slug="payment-policy-cod").update(
            version="2.3", effective_date=datetime.date(2026, 3, 1)
        )
        html = self.client.get(reverse("core:policy", args=["payment-policy-cod"])).content.decode()
        self.assertIn("Version 2.3", html)
        self.assertIn("Effective 1 March 2026", html)
        self.assertIn("Last updated", html)
        self.assertIn("<h2>Cash on Delivery only</h2>", html)
        self.assertIn("an-policy__body", html)  # CSS counters number each <h2>
        self.assertIn('data-bs-toggle="collapse"', html)  # mobile accordion
        self.assertEqual(html.count("an-policy-nav__link is-active"), 1)
        self.assertIn(reverse("core:policy", args=["vendor-policy"]), html)

    def test_legacy_url_names_serve_the_seeded_documents(self):
        for name, title in (
            ("core:privacy-policy", "Privacy Policy"),
            ("core:terms-of-service", "Terms &amp; Conditions"),
            ("core:shipping-policy", "Shipping &amp; Delivery Policy"),
        ):
            response = self.client.get(reverse(name))
            self.assertEqual(response.status_code, 200, name)
            self.assertContains(response, title)

    def test_refund_policy_is_gone(self):
        with self.assertRaises(NoReverseMatch):
            reverse("core:refund-policy")
        self.assertEqual(self.client.get("/refund-policy/").status_code, 404)
        footer = self.client.get(reverse("core:help")).content.decode().lower()
        self.assertNotIn("refund-policy", footer)

    def test_unpublished_or_unknown_policy_is_404_and_hidden_from_footer(self):
        PolicyDocument.objects.filter(slug="vendor-policy").update(is_published=False)
        url = reverse("core:policy", args=["vendor-policy"])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.get(reverse("core:policy", args=["nope"])).status_code, 404)
        self.assertNotIn(url, self.client.get(reverse("core:help")).content.decode())

    def test_footer_lists_published_policies(self):
        html = self.client.get(reverse("core:help")).content.decode()
        for slug in POLICY_SLUG_ORDER:
            self.assertIn(reverse("core:policy", args=[slug]), html)


class AboutPageTests(TestCase):
    def test_zero_stats_are_hidden(self):
        html = self.client.get(reverse("core:about-us")).content.decode()
        self.assertNotIn("Verified stores", html)
        self.assertNotIn("Products live", html)
        self.assertIn("Emirates covered by delivery", html)

    def test_stats_show_live_counts(self):
        vendor = make_vendor(slug="about-v")
        make_product(vendor)
        make_product(vendor)
        make_vendor(slug="pending-v", status="pending")  # not counted
        html = self.client.get(reverse("core:about-us")).content.decode()
        self.assertIn("<strong>1</strong><span>Verified stores</span>", html)
        self.assertIn("<strong>2</strong><span>Products live</span>", html)
        self.assertIn("<strong>7</strong><span>Emirates covered by delivery</span>", html)
        self.assertIn(reverse("vendors:register"), html)


class HelpPageTests(TestCase):
    def test_hub_links_and_contact_details(self):
        settings_obj = SiteSettings.objects.get_or_create(pk=1)[0]
        settings_obj.contact_phone = "+971501112233"
        settings_obj.whatsapp_number = "+971504445566"
        settings_obj.contact_email = "help@example.com"
        settings_obj.save()
        html = self.client.get(reverse("core:help")).content.decode()
        for target in (
            reverse("core:faq"),
            reverse("core:contact-us"),
            reverse("orders:track"),
            reverse("core:policy", args=["shipping-and-delivery-policy"]),
            reverse("core:policy", args=["cancellation-policy"]),
            reverse("core:policy", args=["payment-policy-cod"]),
            "https://wa.me/971504445566",
            "mailto:help@example.com",
        ):
            self.assertIn(target, html)

    def test_contact_and_faq_pages_render(self):
        for name in ("core:contact-us", "core:faq"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)


class RetiredSectionTests(TestCase):
    def test_gifting_section_types_are_gone(self):
        for value in ("shop_by_occasion", "shop_by_recipient", "corporate_gifts_banner", "instagram_gallery"):
            self.assertNotIn(value, HomepageSectionType.values)

    def test_homepage_ignores_stored_rows_of_a_retired_type(self):
        HomepageSection.objects.create(section_type="instagram_gallery", title="Old", display_order=1)
        self.assertEqual(self.client.get(reverse("cms:homepage")).status_code, 200)


class ErrorPageTests(TestCase):
    def test_missing_url_returns_the_branded_404(self):
        response = self.client.get("/definitely/not/a/page/")
        self.assertEqual(response.status_code, 404)
        self.assertContains(response, "We could not find that page", status_code=404)
        self.assertContains(response, "an-footer", status_code=404)

    def test_500_template_is_static_and_context_free(self):
        html = render_to_string("500.html")
        self.assertIn("Something went wrong", html)
        self.assertNotIn("{%", html)


class PolicyDashboardFormTests(TestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model

        admin = get_user_model().objects.create_superuser(username="pol-admin", email="pol@example.com", password="testpass12345")
        self.client.force_login(admin)
        self.doc = PolicyDocument.objects.get(slug="cookie-policy")

    def test_super_admin_edits_version_effective_date_and_body(self):
        url = reverse("dashboard:policy-update", args=[self.doc.pk])
        page = self.client.get(url)
        self.assertEqual(page.status_code, 200)
        for name in ("version", "effective_date", "body", "is_published", "meta_title"):
            self.assertContains(page, f'name="{name}"')
        response = self.client.post(
            url,
            {
                "title": "Cookie Policy",
                "slug": "cookie-policy",
                "policy_type": "cookies",
                "version": "1.1",
                "effective_date": "2026-05-01",
                "body": "<h2>One</h2><p>Text</p>",
                "is_published": "on",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.doc.refresh_from_db()
        self.assertEqual((self.doc.version, self.doc.effective_date), ("1.1", datetime.date(2026, 5, 1)))
