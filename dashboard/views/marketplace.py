"""Marketplace back-office: vendors, product approvals, commission, finance, staff and audit log."""

from __future__ import annotations

import csv
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from catalog.models import ApprovalStatus, Product
from core import audit
from core.models import AuditCategory, AuditLog
from core.roles import ALL_CODES, ROLE_DEFINITIONS
from dashboard import forms as dash_forms
from dashboard.access import dashboard_required, is_super_admin
from dashboard.views.base import (
    DashboardCreateView,
    DashboardDeleteView,
    DashboardListView,
    DashboardUpdateView,
)
from finance import services as finance_services
from finance.models import CommissionEntry, CommissionRule, LedgerEntry, Settlement, SettlementMethod
from orders.models import OrderStatus, VendorOrder
from vendors import services as vendor_services
from vendors.forms import StaffVendorForm, VendorAdminForm
from vendors.models import ApprovalMode, Vendor, VendorStatus
from vendors.services import VendorError

User = get_user_model()


def _paginate(request, qs, per_page=25):
    page_obj = Paginator(qs, per_page).get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    return page_obj, params.urlencode()


# ============================================================== vendors


@dashboard_required
@require_http_methods(["GET"])
def vendor_list(request: HttpRequest) -> HttpResponse:
    qs = Vendor.objects.select_related("user").annotate(
        product_count=Count("products", distinct=True),
        pending_product_count=Count("products", filter=Q(products__approval_status=ApprovalStatus.PENDING), distinct=True),
    ).order_by("-created_at")
    query = request.GET.get("q", "").strip()
    if query:
        qs = qs.filter(Q(store_name__icontains=query) | Q(business_name__icontains=query) | Q(user__email__icontains=query) | Q(phone__icontains=query))
    status = request.GET.get("status", "")
    if status in VendorStatus.values:
        qs = qs.filter(status=status)
    page_obj, qstring = _paginate(request, qs)
    return render(request, "dashboard/marketplace/vendor_list.html", {
        "nav_section": "vendors", "page_title": "Vendors", "page_obj": page_obj, "objects": page_obj.object_list,
        "query": query, "status": status, "statuses": VendorStatus.choices, "querystring": qstring,
        "counts": {s: Vendor.objects.filter(status=s).count() for s in VendorStatus.values},
    })


@dashboard_required
@require_http_methods(["GET", "POST"])
def vendor_create(request: HttpRequest) -> HttpResponse:
    """Staff 'Add New Vendor': the vendor receives a secure invitation link — no password is shared."""
    form = StaffVendorForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            vendor = vendor_services.create_vendor_by_staff(
                staff_user=request.user, business_name=d["business_name"], contact_name=d["contact_name"],
                email=d["email"], phone=d["phone"], store_name=d["store_name"], emirate=d["emirate"], city=d.get("city", ""), description=d.get("description", ""),
                logo=d.get("logo"), banner=d.get("banner"),
            )
        except VendorError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, f"Vendor '{vendor.store_name}' created. An invitation email was sent to {vendor.email}.")
            return redirect("dashboard:vendor-detail", pk=vendor.pk)
    return render(request, "dashboard/marketplace/vendor_form.html", {
        "nav_section": "vendors", "page_title": "Add new vendor", "form": form, "mode": "create",
    })


@dashboard_required
@require_http_methods(["GET", "POST"])
def vendor_update(request: HttpRequest, pk: int) -> HttpResponse:
    vendor = get_object_or_404(Vendor, pk=pk)
    form = VendorAdminForm(request.POST or None, request.FILES or None, instance=vendor, can_set_policy=is_super_admin(request.user))
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Vendor updated.")
        return redirect("dashboard:vendor-detail", pk=pk)
    return render(request, "dashboard/marketplace/vendor_form.html", {
        "nav_section": "vendors", "page_title": f"Edit {vendor.store_name}", "form": form, "mode": "edit", "vendor": vendor,
    })


@dashboard_required
@require_http_methods(["GET"])
def vendor_detail(request: HttpRequest, pk: int) -> HttpResponse:
    vendor = get_object_or_404(Vendor.objects.select_related("user", "created_by_staff", "approved_by"), pk=pk)
    open_orders = VendorOrder.objects.filter(vendor=vendor)
    return render(request, "dashboard/marketplace/vendor_detail.html", {
        "nav_section": "vendors", "page_title": vendor.store_name, "vendor": vendor,
        "product_count": Product.objects.filter(vendor=vendor).count(),
        "pending_products": Product.objects.filter(vendor=vendor, approval_status=ApprovalStatus.PENDING).count(),
        "order_count": open_orders.count(),
        "recent_orders": open_orders.select_related("order")[:8],
        "earnings": finance_services.get_vendor_earnings(vendor=vendor),
        "approval_modes": ApprovalMode.choices,
        "can_set_policy": is_super_admin(request.user),
    })


@dashboard_required
@require_POST
def vendor_action(request: HttpRequest, pk: int) -> HttpResponse:
    vendor = get_object_or_404(Vendor, pk=pk)
    action = request.POST.get("action", "")
    reason = request.POST.get("reason", "").strip()
    try:
        if action == "approve":
            vendor_services.approve_vendor(vendor=vendor, actor=request.user)
        elif action == "reject":
            vendor_services.reject_vendor(vendor=vendor, actor=request.user, reason=reason)
        elif action == "suspend":
            vendor_services.suspend_vendor(vendor=vendor, actor=request.user, reason=reason)
        elif action == "reactivate":
            vendor_services.reactivate_vendor(vendor=vendor, actor=request.user)
        elif action == "approval_mode":
            if not is_super_admin(request.user):
                messages.error(request, "Only the Super Admin can change a vendor's product approval mode.")
                return redirect("dashboard:vendor-detail", pk=pk)
            vendor_services.set_approval_mode(vendor=vendor, mode=request.POST.get("mode", ""), actor=request.user)
        elif action == "set_rating":
            if not is_super_admin(request.user):
                messages.error(request, "Only the Super Admin can change a store's rating.")
                return redirect("dashboard:vendor-detail", pk=pk)
            vendor_services.set_initial_rating(vendor=vendor, value=request.POST.get("initial_rating", ""), actor=request.user)
        elif action == "recalculate_rating":
            vendor_services.recalculate_vendor_ratings(vendor_ids=[vendor.pk])
        elif action in ("toggle_storefront", "toggle_marketplace"):
            field = "store_visible" if action == "toggle_storefront" else "marketplace_enabled"
            setattr(vendor, field, not getattr(vendor, field))
            vendor.save(update_fields=[field, "updated_at"])
        elif action == "resend_invite" and vendor.invitation_pending:
            from notifications.tasks import dispatch_vendor_account_email

            dispatch_vendor_account_email.delay(vendor_id=vendor.pk, kind="invite", link=vendor_services.invitation_link(vendor))
        else:
            messages.error(request, "Unknown action.")
            return redirect("dashboard:vendor-detail", pk=pk)
        messages.success(request, "Vendor updated.")
    except VendorError as exc:
        messages.error(request, str(exc))
    return redirect("dashboard:vendor-detail", pk=pk)


# ========================================================= product approvals


@dashboard_required
@require_http_methods(["GET"])
def pending_product_list(request: HttpRequest) -> HttpResponse:
    qs = Product.objects.filter(approval_status=ApprovalStatus.PENDING).select_related("vendor", "category", "created_by").prefetch_related("images").order_by("created_at")
    vendor_id = request.GET.get("vendor", "")
    if vendor_id.isdigit():
        qs = qs.filter(vendor_id=int(vendor_id))
    page_obj, qstring = _paginate(request, qs, 20)
    return render(request, "dashboard/marketplace/pending_products.html", {
        "nav_section": "pending_products", "page_title": "Product approvals", "page_obj": page_obj,
        "objects": page_obj.object_list, "querystring": qstring,
        "vendors": Vendor.objects.filter(products__approval_status=ApprovalStatus.PENDING).distinct().order_by("store_name"),
        "current_vendor": vendor_id,
    })


@dashboard_required
@require_POST
def pending_product_decision(request: HttpRequest, pk: int) -> HttpResponse:
    product = get_object_or_404(Product, pk=pk)
    decision = request.POST.get("decision", "")
    if decision == "approve":
        vendor_services.approve_product(product=product, actor=request.user)
        messages.success(request, f"'{product.name}' approved and published according to its visibility settings.")
    elif decision == "reject":
        vendor_services.reject_product(product=product, actor=request.user, reason=request.POST.get("reason", "").strip())
        messages.success(request, f"'{product.name}' rejected.")
    return redirect(request.POST.get("next") or "dashboard:pending-product-list")


# ================================================================ commission


class CommissionRuleListView(DashboardListView):
    model = CommissionRule
    nav_section = "commission_rules"
    url_basename = "commission-rule"
    singular_name = "Commission rule"
    plural_name = "Commission rules"
    select_related = ["vendor", "category"]
    default_ordering = ["scope", "-is_active"]
    columns = [
        {"label": "Applies to", "name": "__str__"},
        {"label": "Scope", "name": "get_scope_display"},
        {"label": "Type", "name": "get_commission_type_display"},
        {"label": "Rate", "name": "rate"},
        {"label": "Active", "name": "is_active", "type": "bool"},
        {"label": "Notes", "name": "notes"},
    ]


class CommissionRuleCreateView(DashboardCreateView):
    model = CommissionRule
    form_class = dash_forms.CommissionRuleForm
    nav_section = "commission_rules"
    url_basename = "commission-rule"
    singular_name = "Commission rule"


class CommissionRuleUpdateView(DashboardUpdateView):
    model = CommissionRule
    form_class = dash_forms.CommissionRuleForm
    nav_section = "commission_rules"
    url_basename = "commission-rule"
    singular_name = "Commission rule"


class CommissionRuleDeleteView(DashboardDeleteView):
    model = CommissionRule
    nav_section = "commission_rules"
    url_basename = "commission-rule"
    singular_name = "Commission rule"


@dashboard_required
@require_http_methods(["GET"])
def commission_list(request: HttpRequest) -> HttpResponse:
    """Commission records: per vendor / order / product, with marketplace totals."""
    qs = CommissionEntry.objects.select_related("vendor_order__vendor", "order_item__product").order_by("-created_at")
    vendor_id = request.GET.get("vendor", "")
    if vendor_id.isdigit():
        qs = qs.filter(vendor_order__vendor_id=int(vendor_id))
    status = request.GET.get("status", "")
    if status in ("pending", "earned", "void"):
        qs = qs.filter(status=status)
    totals = {row["status"]: row["t"] or Decimal("0") for row in qs.values("status").annotate(t=Sum("amount"))}
    page_obj, qstring = _paginate(request, qs)
    return render(request, "dashboard/marketplace/commission_list.html", {
        "nav_section": "commission", "page_title": "Commission records", "page_obj": page_obj,
        "objects": page_obj.object_list, "querystring": qstring, "totals": totals,
        "vendors": Vendor.objects.order_by("store_name"), "current_vendor": vendor_id, "status": status,
    })


# ================================================================== finance


@dashboard_required
@require_http_methods(["GET"])
def finance_list(request: HttpRequest) -> HttpResponse:
    """Outstanding balance per vendor."""
    vendors = Vendor.objects.annotate(balance=Sum("ledger_entries__amount")).order_by("-balance", "store_name")
    rows = [(v, v.balance or Decimal("0.00")) for v in vendors]
    return render(request, "dashboard/marketplace/finance_list.html", {
        "nav_section": "finance", "page_title": "Vendor settlements", "rows": rows,
        "total_outstanding": sum((b for _v, b in rows), Decimal("0.00")),
    })


@dashboard_required
@require_http_methods(["GET", "POST"])
def finance_vendor(request: HttpRequest, pk: int) -> HttpResponse:
    """One vendor: balance, ledger, settlements, and the manual settlement / adjustment forms."""
    vendor = get_object_or_404(Vendor, pk=pk)
    form = dash_forms.SettlementForm(request.POST if request.POST.get("form") == "settlement" else None)
    adj_form = dash_forms.AdjustmentForm(request.POST if request.POST.get("form") == "adjustment" else None)
    if request.method == "POST":
        try:
            if request.POST.get("form") == "settlement" and form.is_valid():
                finance_services.record_settlement(vendor=vendor, actor=request.user, **form.cleaned_data)
                messages.success(request, "Settlement recorded.")
                return redirect("dashboard:finance-vendor", pk=pk)
            if request.POST.get("form") == "adjustment" and adj_form.is_valid():
                finance_services.post_adjustment(vendor=vendor, actor=request.user, **adj_form.cleaned_data)
                messages.success(request, "Adjustment posted.")
                return redirect("dashboard:finance-vendor", pk=pk)
        except finance_services.FinanceError as exc:
            messages.error(request, str(exc))
    ledger, qstring = _paginate(request, LedgerEntry.objects.filter(vendor=vendor).select_related("vendor_order"), 20)
    return render(request, "dashboard/marketplace/finance_vendor.html", {
        "nav_section": "finance", "page_title": f"{vendor.store_name} — finance", "vendor": vendor,
        "summary": finance_services.get_vendor_earnings(vendor=vendor), "ledger": ledger, "querystring": qstring,
        "settlements": Settlement.objects.filter(vendor=vendor).select_related("recorded_by")[:20],
        "form": form, "adj_form": adj_form,
    })


@dashboard_required
@require_http_methods(["GET"])
def settlement_list(request: HttpRequest) -> HttpResponse:
    qs = Settlement.objects.select_related("vendor", "recorded_by")
    vendor_id = request.GET.get("vendor", "")
    if vendor_id.isdigit():
        qs = qs.filter(vendor_id=int(vendor_id))
    page_obj, qstring = _paginate(request, qs)
    return render(request, "dashboard/marketplace/settlement_list.html", {
        "nav_section": "settlements", "page_title": "Settlement history", "page_obj": page_obj, "objects": page_obj.object_list,
        "querystring": qstring, "vendors": Vendor.objects.order_by("store_name"), "current_vendor": vendor_id,
    })


# ==================================================================== staff


def _staff_queryset():
    codes = list(ALL_CODES)
    return (
        User.objects.filter(is_active=True)
        .filter(Q(is_superuser=True) | Q(groups__permissions__codename__in=codes) | Q(user_permissions__codename__in=codes) | Q(groups__name="SuperAdmin"))
        .exclude(vendor__isnull=False)
        .distinct()
        .order_by("username")
    )


@dashboard_required
@require_http_methods(["GET"])
def staff_list(request: HttpRequest) -> HttpResponse:
    staff = list(_staff_queryset().prefetch_related("groups"))
    return render(request, "dashboard/marketplace/staff_list.html", {
        "nav_section": "staff", "page_title": "Staff & permissions", "staff": staff, "roles": ROLE_DEFINITIONS,
    })


def _permission_choices():
    labels = dict(__import__("core.models", fromlist=["PlatformPermission"]).PlatformPermission._meta.permissions)
    return [(code, labels[code]) for code in ALL_CODES]


@dashboard_required
@require_http_methods(["GET", "POST"])
def staff_edit(request: HttpRequest, pk: int | None = None) -> HttpResponse:
    """Create a staff account (invite by email) or change its role and individual permissions."""
    user = get_object_or_404(User, pk=pk) if pk else None
    if user is not None and user.is_superuser and user != request.user and not request.user.is_superuser:
        messages.error(request, "Only a superuser can edit another superuser.")
        return redirect("dashboard:staff-list")
    form = dash_forms.StaffForm(request.POST or None, instance=user, permission_choices=_permission_choices(),
                                role_choices=[(n, n) for n in ROLE_DEFINITIONS])
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            d = form.cleaned_data
            created = user is None
            staff = form.save(commit=False)
            if created:
                staff.username = staff.email.lower()
                staff.set_unusable_password()
                staff.is_staff = False  # dashboard roles do not use Django admin
            staff.save()
            before = {
                "roles": sorted(staff.groups.values_list("name", flat=True)),
                "perms": sorted(staff.user_permissions.filter(content_type__app_label="core").values_list("codename", flat=True)),
            }
            groups = Group.objects.filter(name__in=d["roles"])
            staff.groups.set(list(groups) + list(staff.groups.exclude(name__in=ROLE_DEFINITIONS.keys()).exclude(name__in=d["roles"])))
            perms = Permission.objects.filter(content_type__app_label="core", codename__in=d["permissions"])
            others = staff.user_permissions.exclude(content_type__app_label="core")
            staff.user_permissions.set(list(perms) + list(others))
            after = {"roles": sorted(d["roles"]), "perms": sorted(d["permissions"])}
            audit.record(category="staff", action="staff.created" if created else "staff.permissions_changed",
                         obj=staff, actor=request.user, changes={"before": before, "after": after})
        if created:
            vendor_services.send_password_setup_email(staff)
            messages.success(request, f"Staff account created. A password-setup link was emailed to {staff.email}.")
        else:
            messages.success(request, "Staff permissions updated.")
        return redirect("dashboard:staff-list")
    return render(request, "dashboard/marketplace/staff_form.html", {
        "nav_section": "staff", "page_title": "Edit staff member" if user else "Add staff member", "form": form, "staff_user": user,
    })


@dashboard_required
@require_POST
def staff_deactivate(request: HttpRequest, pk: int) -> HttpResponse:
    user = get_object_or_404(User, pk=pk)
    if user == request.user:
        messages.error(request, "You cannot deactivate your own account.")
    elif user.is_superuser and not request.user.is_superuser:
        messages.error(request, "Only a superuser can deactivate a superuser.")
    else:
        user.is_active = False
        user.save(update_fields=["is_active"])
        audit.record(category="staff", action="staff.deactivated", obj=user, actor=request.user)
        messages.success(request, "Staff account deactivated.")
    return redirect("dashboard:staff-list")


# ================================================================ audit log


@dashboard_required
@require_http_methods(["GET"])
def audit_list(request: HttpRequest) -> HttpResponse:
    qs = AuditLog.objects.select_related("actor")
    category = request.GET.get("category", "")
    if category in AuditCategory.values:
        qs = qs.filter(category=category)
    query = request.GET.get("q", "").strip()
    if query:
        qs = qs.filter(Q(action__icontains=query) | Q(object_repr__icontains=query) | Q(actor_label__icontains=query) | Q(object_id=query))
    for key, lookup in (("from", "created_at__date__gte"), ("to", "created_at__date__lte")):
        val = request.GET.get(key, "")
        if val:
            try:
                qs = qs.filter(**{lookup: timezone.datetime.fromisoformat(val).date()})
            except ValueError:
                pass
    if request.GET.get("export") == "csv":
        response = HttpResponse(content_type="text/csv")
        response["Content-Disposition"] = 'attachment; filename="audit-log.csv"'
        writer = csv.writer(response)
        writer.writerow(["time", "category", "action", "actor", "object", "object_id", "changes", "ip"])
        for e in qs[:5000]:
            writer.writerow([e.created_at.isoformat(), e.category, e.action, e.actor_label, e.object_repr, e.object_id, e.changes, e.ip_address])
        return response
    page_obj, qstring = _paginate(request, qs, 40)
    return render(request, "dashboard/marketplace/audit_list.html", {
        "nav_section": "audit", "page_title": "Audit log", "page_obj": page_obj, "objects": page_obj.object_list,
        "querystring": qstring, "categories": AuditCategory.choices, "category": category, "query": query,
        "date_from": request.GET.get("from", ""), "date_to": request.GET.get("to", ""),
    })
