"""Vendor portal: create and manage the vendor's own coupons.

Every query is scoped to ``request.vendor``; a vendor can neither see nor change another
vendor's coupons. Coupon changes are audit-logged because they move the vendor's earnings.
"""

from __future__ import annotations

from django.contrib import messages
from django.db.models import Sum
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from core import audit
from coupons.forms import CouponForm
from coupons.models import Coupon
from vendors.views.portal import _ctx, vendor_required


@vendor_required(full_access_only=True)
@require_http_methods(["GET"])
def coupon_list(request: HttpRequest) -> HttpResponse:
    coupons = Coupon.objects.filter(vendor=request.vendor).annotate(discount_given=Sum("redemptions__amount"))
    return render(request, "coupons/portal/coupon_list.html", _ctx(request, "coupons", "Coupons", coupons=coupons))


@vendor_required(full_access_only=True)
@require_http_methods(["GET", "POST"])
def coupon_edit(request: HttpRequest, pk: int | None = None) -> HttpResponse:
    instance = get_object_or_404(Coupon, pk=pk, vendor=request.vendor) if pk else None
    form = CouponForm(request.POST or None, instance=instance)
    if request.method == "POST" and form.is_valid():
        coupon = form.save(commit=False)
        coupon.vendor = request.vendor
        coupon.save()
        audit.record(
            category="financial",
            action="coupon.updated" if instance else "coupon.created",
            obj=coupon,
            actor=request.user,
            changes={"code": coupon.code, "type": coupon.discount_type, "value": coupon.value, "active": coupon.is_active},
        )
        messages.success(request, "Coupon saved.")
        return redirect("coupons:portal-list")
    return render(request, "coupons/portal/coupon_form.html", _ctx(
        request, "coupons", "Edit coupon" if instance else "New coupon", form=form, coupon=instance
    ))


@vendor_required(full_access_only=True)
@require_POST
def coupon_toggle(request: HttpRequest, pk: int) -> HttpResponse:
    coupon = get_object_or_404(Coupon, pk=pk, vendor=request.vendor)
    coupon.is_active = not coupon.is_active
    coupon.save(update_fields=["is_active", "updated_at"])
    audit.record(
        category="financial", action="coupon.toggled", obj=coupon, actor=request.user, changes={"active": coupon.is_active}
    )
    messages.success(request, f"Coupon {coupon.code} {'activated' if coupon.is_active else 'deactivated'}.")
    return redirect("coupons:portal-list")
