"""Regression tests for the security hardening pass (privilege escalation, forgery, XSS, CSV injection...)."""

from __future__ import annotations

from django.contrib.auth.models import Group, Permission, User
from django.core.exceptions import PermissionDenied
from django.test import RequestFactory, TestCase
from django.urls import reverse

PW = "Pass-12345-xyz"


def make_staff(perms=(), role=None, n=[0]):
    n[0] += 1
    user = User.objects.create_user(f"sec{n[0]}", f"sec{n[0]}@example.com", PW)
    if role:
        user.groups.add(Group.objects.get(name=role))
    for code in perms:
        user.user_permissions.add(Permission.objects.get(codename=code, content_type__app_label="core"))
    return user


class ShellRerenderEscalationTests(TestCase):
    """H1: HX-Current-URL must never re-dispatch a dashboard view without its permission gate."""

    TARGETS = (
        "/dashboard/audit-log/?export=csv",
        "/dashboard/settings/",
        "/dashboard/staff/",
        "/dashboard/reports/export/",
        "/accounts/wishlist/", "/cart/", "/checkout/",
    )

    def test_low_privilege_staff_cannot_reach_dashboard_views_through_preferences(self):
        self.client.force_login(make_staff(perms=("manage_content",)))
        for target in self.TARGETS:
            for url in (reverse("core:set-currency"), reverse("core:set-country")):
                response = self.client.post(url, {"currency": "AED", "country": "AE"}, HTTP_HX_REQUEST="true", HTTP_HX_CURRENT_URL=f"http://testserver{target}")
                body = response.content.decode()
                self.assertNotIn("Audit", body, target)
                self.assertNotIn("csv", response.get("Content-Type", ""), target)
                self.assertEqual(response.status_code, 204, (target, response.status_code))
                self.assertEqual(response["HX-Refresh"], "true")

    def test_storefront_page_is_still_rerendered(self):
        response = self.client.post(reverse("core:set-currency"), {"currency": "AED"}, HTTP_HX_REQUEST="true", HTTP_HX_CURRENT_URL="http://testserver/faq/")
        self.assertEqual(response.status_code, 200)


class DashboardFailClosedTests(TestCase):
    """H1: dashboard gates deny when no resolved route is available."""

    def test_user_may_open_request_without_resolver_match(self):
        from dashboard.access import user_may_open_request

        request = RequestFactory().get("/dashboard/settings/")
        request.user = make_staff(perms=("manage_content",))
        self.assertFalse(user_may_open_request(request))
        request.user = make_staff(role="SuperAdmin")
        self.assertTrue(user_may_open_request(request))

    def test_dashboard_required_denies_staff_without_resolver_match(self):
        from dashboard.access import dashboard_required

        @dashboard_required
        def view(request):
            raise AssertionError("must not run")

        request = RequestFactory().get("/dashboard/settings/")
        request.user = make_staff(perms=("manage_content",))
        with self.assertRaises(PermissionDenied):
            view(request)

    def test_mixin_denies_staff_without_resolver_match(self):
        from django.views import View

        from dashboard.access import DashboardAccessMixin

        class V(DashboardAccessMixin, View):
            def get(self, request):
                raise AssertionError("must not run")

        request = RequestFactory().get("/dashboard/settings/")
        request.user = make_staff(perms=("manage_content",))
        with self.assertRaises(PermissionDenied):
            V.as_view()(request)
