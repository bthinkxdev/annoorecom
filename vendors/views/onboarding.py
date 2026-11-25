"""Vendor self-registration, email verification, staff invitations, login and password reset."""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth import views as auth_views
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.utils.decorators import method_decorator
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from accounts import login_guard
from core.throttle import throttle
from vendors import services
from vendors.forms import SetPasswordForm, VendorLoginForm, VendorRegistrationForm
from vendors.services import VendorError


@never_cache
@require_http_methods(["GET", "POST"])
@throttle("vendor_register", limit=20, window=3600, subject=lambda r: r.POST.get("email", ""))
def register(request: HttpRequest) -> HttpResponse:
    """Three-step vendor registration (details → account → store) validated server-side in one POST."""
    from core.services import get_site_settings

    if not get_site_settings().vendor_registration_open:
        return render(request, "vendors/register_closed.html")
    if request.method == "POST":
        form = VendorRegistrationForm(request.POST, request.FILES)
        if form.is_valid():
            d = form.cleaned_data
            try:
                vendor = services.register_vendor(
                    business_name=d["business_name"],
                    contact_name=d["contact_name"],
                    email=d["email"],
                    phone=d["phone"],
                    password=d["password1"],
                    store_name=d["store_name"],
                    emirate=d["emirate"],
                    city=d.get("city", ""),
                    description=d.get("description", ""),
                    logo=d.get("logo"),
                    banner=d.get("banner"),
                )
            except VendorError as exc:
                form.add_error(None, str(exc))
            else:
                request.session["vendor_registered_email"] = vendor.email
                return redirect("vendors:register-done")
        step = form.first_error_step() if form.errors else 1
    else:
        form, step = VendorRegistrationForm(), 1
    return render(request, "vendors/register.html", {"form": form, "start_step": step})


@require_http_methods(["GET"])
def register_done(request: HttpRequest) -> HttpResponse:
    return render(request, "vendors/register_done.html", {"email": request.session.get("vendor_registered_email", "")})


@require_http_methods(["GET", "POST"])
@throttle("vendor_resend_verification", limit=5, window=3600, subject=lambda r: r.POST.get("email", ""))
def resend_verification(request: HttpRequest) -> HttpResponse:
    if request.method == "POST":
        # same response whether or not the address exists — no account enumeration
        services.resend_verification(email=request.POST.get("email", ""))
        messages.success(request, "If that address needs verification, a new link is on its way.")
    return redirect("vendors:login")


@require_http_methods(["GET"])
def verify_email(request: HttpRequest, token: str) -> HttpResponse:
    try:
        vendor = services.verify_email(token=token)
    except VendorError as exc:
        return render(request, "vendors/link_result.html", {"ok": False, "message": str(exc)})
    return render(request, "vendors/link_result.html", {"ok": True, "vendor": vendor, "verified": True})


@never_cache
@require_http_methods(["GET", "POST"])
def accept_invite(request: HttpRequest, token: str) -> HttpResponse:
    """Staff-created vendor sets its own password from the emailed secure link."""
    try:
        vendor = services.read_token(token, services._INVITE_SALT, 60 * 60 * 24 * 7)
    except VendorError as exc:
        return render(request, "vendors/link_result.html", {"ok": False, "message": str(exc)})
    if not vendor.invitation_pending:
        return render(request, "vendors/link_result.html", {"ok": False, "message": "This invitation has already been used."})
    if request.method == "POST":
        form = SetPasswordForm(request.POST)
        if form.is_valid():
            try:
                services.accept_invitation(token=token, password=form.cleaned_data["password1"])
            except VendorError as exc:
                form.add_error(None, str(exc))
            else:
                messages.success(request, "Your password is set. You can sign in now.")
                return redirect("vendors:login")
    else:
        form = SetPasswordForm()
    return render(request, "vendors/accept_invite.html", {"form": form, "vendor": vendor})


@never_cache
@require_http_methods(["GET", "POST"])
def vendor_login(request: HttpRequest) -> HttpResponse:
    """Email or mobile + password, then straight to the dashboard."""
    from core.audit import record

    if request.user.is_authenticated and hasattr(request.user, "vendor"):
        return redirect("vendors:portal-home")
    form = VendorLoginForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        identifier = form.cleaned_data["identifier"]
        if login_guard.is_locked(request, "vendor", identifier):
            form.add_error(None, "Too many failed sign-in attempts. Please try again in a few minutes.")
            return render(request, "vendors/login.html", {"form": form, "pending_email": ""}, status=429)
        vendor = services.find_vendor_for_login(identifier)
        # authenticate even for an unknown identifier so the response time does not reveal whether it exists
        user = authenticate(request, username=vendor.user.username if vendor else identifier, password=form.cleaned_data["password"])
        if user is None or vendor is None or user.pk != vendor.user_id:
            login_guard.record_failure(request, "vendor", identifier)
            record(category="security", action="vendor.login_failed", object_type="vendors.Vendor",
                   object_repr=identifier[:100])
            form.add_error(None, "Incorrect email/mobile or password.")
        elif not vendor.email_verified:
            form.add_error(None, "Please verify your email first — check your inbox for the verification link.")
            request.session["pending_verification_email"] = vendor.email
        else:
            login_guard.record_success(request, "vendor", identifier)
            login(request, user)
            request.session.set_expiry(60 * 60 * 24 * 30 if form.cleaned_data["remember_me"] else 0)
            target = request.GET.get("next", "")
            if not target or not url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
                target = reverse_lazy("vendors:portal-home")
            return redirect(target)
    return render(request, "vendors/login.html", {
        "form": form,
        "pending_email": request.session.get("pending_verification_email", ""),
    })


@require_POST
def vendor_logout(request: HttpRequest) -> HttpResponse:
    logout(request)
    return redirect("vendors:login")


@method_decorator(throttle("vendor_password_reset", limit=10, window=3600, subject=lambda r: r.POST.get("email", "")), name="dispatch")
class VendorPasswordResetView(auth_views.PasswordResetView):
    template_name = "vendors/password_reset.html"
    email_template_name = "vendors/emails/password_reset_email.txt"
    subject_template_name = "vendors/emails/password_reset_subject.txt"
    success_url = reverse_lazy("vendors:password-reset-done")


class VendorPasswordResetDoneView(auth_views.PasswordResetDoneView):
    template_name = "vendors/password_reset_done.html"


class VendorPasswordResetConfirmView(auth_views.PasswordResetConfirmView):
    template_name = "vendors/password_reset_confirm.html"
    success_url = reverse_lazy("vendors:password-reset-complete")


class VendorPasswordResetCompleteView(auth_views.PasswordResetCompleteView):
    template_name = "vendors/password_reset_complete.html"
