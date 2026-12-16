"""Customer and inquiry management."""

from __future__ import annotations

from django.db.models import F
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, render

from accounts.models import CustomerProfile
from core.models import ContactInquiry
from dashboard import forms
from dashboard.access import dashboard_required
from dashboard.views.base import DashboardListView, DashboardUpdateView, DashboardDeleteView


class CustomerListView(DashboardListView):
    model = CustomerProfile
    nav_section = "customers"
    url_basename = "customer"
    singular_name = "Customer"
    plural_name = "Customers"
    search_fields = ["user__email", "user__username", "phone"]
    select_related = ["user"]
    can_create = True
    can_delete = False
    columns = [
        {"label": "Name", "name": "user.get_full_name"},
        {"label": "Email", "name": "user.email"},
        {"label": "Phone", "name": "get_phone"},
        {"label": "Verified", "name": "phone_verified", "type": "bool"},
    ]


@dashboard_required
def customer_create(request: HttpRequest) -> HttpResponse:
    """Staff create a customer account (PRD 8.4); the customer later signs in with an email code."""
    from django.contrib import messages
    from django.shortcuts import redirect
    from django.urls import reverse

    from accounts.services import login_or_create_customer_by_email
    from core import audit

    form = forms.StaffCustomerForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        existed = CustomerProfile.objects.filter(user__email__iexact=d["email"]).exists()
        profile = login_or_create_customer_by_email(email=d["email"], name=f"{d['first_name']} {d['last_name']}".strip())
        if d.get("phone"):
            profile.phone = d["phone"]
            profile.save(update_fields=["phone", "updated_at"])
        if not existed:
            audit.record(category="staff", action="customer.created_by_staff", obj=profile, actor=request.user)
        messages.success(request, f"Customer {'already existed — details updated' if existed else 'created'}.")
        return redirect("dashboard:customer-detail", pk=profile.pk)
    return render(request, "dashboard/crud/form.html", {
        "nav_section": "customers", "page_title": "Add customer", "form": form, "form_mode": "create",
        "singular_name": "Customer", "cancel_url": reverse("dashboard:customer-list"),
    })


class CustomerUpdateView(DashboardUpdateView):
    model = CustomerProfile
    form_class = forms.CustomerProfileForm
    nav_section = "customers"
    url_basename = "customer"
    singular_name = "Customer"


@dashboard_required
def customer_detail(request: HttpRequest, pk: int) -> HttpResponse:
    """Customer profile with addresses and recent orders."""
    profile = get_object_or_404(CustomerProfile.objects.select_related("user"), pk=pk)
    context = {
        "nav_section": "customers",
        "page_title": str(profile),
        "profile": profile,
        "addresses": profile.addresses.all(),
        "orders": profile.orders.placed().order_by(F("success_at").desc(nulls_last=True), "-created_at")[:10],
    }
    return render(request, "dashboard/customers/detail.html", context)


class ContactInquiryListView(DashboardListView):
    model = ContactInquiry
    nav_section = "inquiries"
    url_basename = "inquiry"
    singular_name = "Inquiry"
    plural_name = "Inquiries"
    search_fields = ["name", "email", "message"]
    can_create = False
    can_view = True
    can_edit = False
    can_delete = True
    columns = [
        {"label": "Name", "name": "name"},
        {"label": "Email", "name": "email"},
        {"label": "Date", "name": "created_at", "type": "date"},
    ]


class ContactInquiryDeleteView(DashboardDeleteView):
    model = ContactInquiry
    nav_section = "inquiries"
    url_basename = "inquiry"
    singular_name = "Inquiry"


@dashboard_required
def inquiry_detail(request: HttpRequest, pk: int) -> HttpResponse:
    """Read full inquiry message."""
    inquiry = get_object_or_404(ContactInquiry, pk=pk)
    context = {
        "nav_section": "inquiries",
        "page_title": f"Inquiry from {inquiry.name}",
        "inquiry": inquiry,
    }
    return render(request, "dashboard/customers/inquiry_detail.html", context)
