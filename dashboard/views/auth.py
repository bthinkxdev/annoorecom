"""Authentication views for the admin dashboard (staff login/logout)."""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth import login as auth_login
from django.contrib.auth import logout as auth_logout
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from accounts import login_guard
from dashboard.access import user_can_access_dashboard

User = get_user_model()


def _resolve_username(identifier: str) -> str | None:
    """Accept either a username or an email address at the login form."""
    if "@" in identifier:
        user = User.objects.filter(email__iexact=identifier).order_by("id").first()
        return user.get_username() if user else None
    return identifier


@never_cache
def login_view(request: HttpRequest) -> HttpResponse:
    """Render and process the dashboard staff login form (failed attempts are throttled per account and per IP)."""
    if user_can_access_dashboard(request.user):
        return redirect("dashboard:home")

    next_url = request.GET.get("next") or request.POST.get("next") or reverse("dashboard:home")
    if not url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        next_url = reverse("dashboard:home")

    if request.method == "POST":
        identifier = request.POST.get("email", "").strip()
        password = request.POST.get("password", "")

        if login_guard.is_locked(request, "dashboard", identifier):
            messages.error(request, _("Too many failed sign-in attempts. Please try again in a few minutes."))
            return render(request, "dashboard/login.html", {"next": next_url}, status=429)

        # authenticate even for an unknown address so the response time does not reveal whether it exists
        username = _resolve_username(identifier) or identifier
        user = authenticate(request, username=username, password=password)

        if user is None or not user_can_access_dashboard(user):
            # one message for "no such account", "wrong password" and "no dashboard access"
            login_guard.record_failure(request, "dashboard", identifier)
            messages.error(request, _("Invalid credentials. Please try again."))
        else:
            login_guard.record_success(request, "dashboard", identifier)
            auth_login(request, user)
            return redirect(next_url)

    return render(request, "dashboard/login.html", {"next": next_url})


@never_cache
@require_POST
def logout_view(request: HttpRequest) -> HttpResponse:
    """Log the user out (POST + CSRF only) and return to the dashboard login page."""
    auth_logout(request)
    return redirect("dashboard:login")
