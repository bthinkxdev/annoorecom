"""Shared access control for the staff / Super Admin dashboard.

Roles (PRD §8.5) are Django groups that bundle marketplace permissions; the Super Admin can
also grant or revoke individual permissions per staff account. Staff never receive financial
or Super-Admin rights implicitly: finance, vendor commission terms, settings, staff management
and the audit log each require their own permission (or Super Admin).
"""

from __future__ import annotations

import functools

from django.contrib.auth.mixins import AccessMixin
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.urls import reverse_lazy

SUPER_ADMIN_GROUP = "SuperAdmin"
#legacy group from the single-vendor store: treated as a full operations role
LEGACY_STORE_GROUP = "StoreAdmin"
DASHBOARD_GROUPS = (SUPER_ADMIN_GROUP, LEGACY_STORE_GROUP)

#dashboard url-name prefix -> required permission codename ("super" = Super Admin only).
#First match wins, so list the more specific prefixes first.
PERMISSION_BY_URL_PREFIX: tuple[tuple[str, str], ...] = (
    ("settings", "super"),
    ("staff", "super"),
    ("audit", "super"),
    ("vendor-order", "manage_orders"),
    ("vendor", "manage_vendors"),
    ("pending-product", "manage_products"),
    ("product", "manage_products"),
    ("review", "manage_products"),
    ("brand", "manage_products"),
    ("sizechart", "manage_products"),
    ("category", "manage_categories"),
    ("order", "manage_orders"),
    ("payment", "manage_settlements"),
    ("finance", "manage_settlements"),
    ("settlement", "manage_settlements"),
    ("commission", "view_commission"),
    ("customer", "manage_customers"),
    ("inquiry", "manage_customers"),
    ("reports", "view_reports"),
    ("homepagesection", "manage_content"),
    ("heroslide", "manage_content"),
    ("blogpost", "manage_content"),
    ("page", "manage_content"),
    ("faq", "manage_content"),
    ("coupon", "manage_content"),
    ("newsletter", "manage_content"),
    ("policy", "manage_content"),
)


def is_super_admin(user) -> bool:
    if not user.is_authenticated:
        return False
    return user.is_superuser or user.groups.filter(name=SUPER_ADMIN_GROUP).exists()


def has_platform_permission(user, codename: str) -> bool:
    if not user.is_authenticated or not user.is_active:
        return False
    if is_super_admin(user):
        return True
    return user.has_perm(f"core.{codename}")


def user_can_access_dashboard(user) -> bool:
    """True for Super Admins and for staff holding at least one marketplace permission."""
    if not user.is_authenticated or not user.is_active:
        return False
    if is_super_admin(user) or user.groups.filter(name__in=DASHBOARD_GROUPS).exists():
        return True
    return any(p.startswith("core.") and p.split(".", 1)[1] in _CODENAMES() for p in user.get_all_permissions())


def _CODENAMES() -> set[str]:
    from core.models import PlatformPermission

    return {code for code, _label in PlatformPermission._meta.permissions}


def required_permission_for(url_name: str | None) -> str | None:
    """Permission needed for a dashboard url name, or None when any staff member may open it."""
    if not url_name:
        return None
    for prefix, perm in PERMISSION_BY_URL_PREFIX:
        if url_name == prefix or url_name.startswith(prefix + "-") or url_name.startswith(prefix + "s"):
            return perm
    return None


def user_may_open_request(request) -> bool:
    """Fail closed: a request without a resolved dashboard route (re-dispatched or synthetic) is Super Admin only."""
    match = getattr(request, "resolver_match", None)
    if match is None or not match.url_name:
        return is_super_admin(request.user)
    return user_may_open(request.user, match.url_name)


def user_may_open(user, url_name: str | None) -> bool:
    perm = required_permission_for(url_name)
    if perm is None:
        return True
    if perm == "super":
        return is_super_admin(user)
    return has_platform_permission(user, perm)


class DashboardAccessMixin(AccessMixin):
    """Gate class-based dashboard views: staff role required, then the per-section permission."""

    login_url = reverse_lazy("dashboard:login")

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        if not user_can_access_dashboard(request.user):
            self.raise_exception = True
            return self.handle_no_permission()
        if not user_may_open_request(request):
            raise PermissionDenied("You do not have permission for this section.")
        return super().dispatch(request, *args, **kwargs)


def dashboard_required(view_func):
    """Decorator gating function-based dashboard views behind staff roles and section permissions."""

    @functools.wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path(), login_url=str(reverse_lazy("dashboard:login")))
        if not user_can_access_dashboard(request.user):
            raise PermissionDenied("Insufficient permissions for the dashboard.")
        if not user_may_open_request(request):
            raise PermissionDenied("You do not have permission for this section.")
        return view_func(request, *args, **kwargs)

    return wrapper


def platform_permission_required(codename: str):
    """Gate a JSON endpoint behind one platform permission (Super Admin always passes): 401 anonymous, 403 otherwise."""
    from django.http import JsonResponse

    def decorator(view_func):
        @functools.wraps(view_func)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return JsonResponse({"success": False, "code": "auth_required", "message": "Login required."}, status=401)
            if not has_platform_permission(request.user, codename):
                return JsonResponse({"success": False, "code": "forbidden", "message": "Insufficient permissions."}, status=403)
            return view_func(request, *args, **kwargs)

        return wrapper

    return decorator
