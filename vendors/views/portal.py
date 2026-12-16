"""Vendor portal: dashboard, products, inventory, orders, earnings and store settings.

Every query is scoped to ``request.vendor`` — a vendor can never see another vendor's
products, orders or finances (PRD §18 vendor data isolation).
"""

from __future__ import annotations

import functools

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count, Q, Sum
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST

from catalog.models import ApprovalStatus, Collection, Product, ProductVariant
from core import audit
from finance.models import LedgerEntry, Settlement
from finance.services import get_vendor_earnings
from orders.exceptions import InvalidOrderStatusTransitionError
from orders.models import PLACED_STATUS_CHOICES, UNPLACED_STATUSES, OrderItem, OrderStatus, VendorOrder
from orders.services import next_statuses, self_dealing_reasons, transition_vendor_order
from vendors import services
from vendors.forms import CollectionForm, QuickProductForm, StoreSettingsForm
from vendors.models import Vendor, VendorStatus

_STATUS_LABELS = dict(OrderStatus.choices)
#vendor-side actions (cancel is allowed up to dispatch; delivery confirmation is shared with staff)
VENDOR_ACTIONS = {
    OrderStatus.CONFIRMED: "Accept order",
    OrderStatus.PROCESSING: "Start processing",
    OrderStatus.READY_FOR_DISPATCH: "Mark ready for dispatch",
    OrderStatus.DISPATCHED: "Mark dispatched",
    OrderStatus.DELIVERED: "Mark delivered",
    OrderStatus.CANCELLED: "Cancel order",
}


def vendor_required(view=None, *, full_access_only: bool = False):
    """
    Gate a portal view behind a verified vendor login.

    Pending / rejected vendors only see the status page (``full_access_only`` views redirect there).
    Suspended vendors keep read access and can fulfil orders already placed; every write on a
    ``full_access_only`` view (products, stock, coupons, store settings) is refused for them.
    """

    def decorator(fn):
        @functools.wraps(fn)
        def wrapper(request: HttpRequest, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect(f"{reverse('vendors:login')}?next={request.path}")
            vendor = Vendor.objects.select_related("user").filter(user=request.user).first()
            if vendor is None:
                raise Http404()
            if not vendor.email_verified:
                messages.error(request, "Please verify your email address first.")
                return redirect("vendors:login")
            if full_access_only and vendor.status in (VendorStatus.PENDING, VendorStatus.REJECTED):
                return redirect("vendors:portal-home")
            if full_access_only and vendor.status == VendorStatus.SUSPENDED and request.method not in ("GET", "HEAD", "OPTIONS"):
                #suspended: read-only, apart from fulfilling orders already placed (those views are not full_access_only)
                messages.error(request, "Your store is suspended: you can view your data and fulfil existing orders only.")
                return redirect("vendors:portal-home")
            request.vendor = vendor
            return fn(request, *args, **kwargs)

        return wrapper

    return decorator(view) if view else decorator


def _ctx(request, nav, title, **extra):
    return {
        "vendor": request.vendor,
        "nav_section": nav,
        "page_title": title,
        "sidebar_low_stock": (
            Product.objects.filter(vendor=request.vendor, variants__isnull=True, stock_quantity__lte=5).count()
            + ProductVariant.objects.filter(product__vendor=request.vendor, stock_quantity__lte=5).count()
        ),
        **extra,
    }


@vendor_required
@require_http_methods(["GET"])
def portal_home(request: HttpRequest) -> HttpResponse:
    vendor = request.vendor
    products = Product.objects.filter(vendor=vendor)
    open_orders = VendorOrder.objects.placed().filter(vendor=vendor).exclude(status__in=[OrderStatus.DELIVERED, OrderStatus.CANCELLED])
    store_url = request.build_absolute_uri(vendor.get_absolute_url())
    return render(request, "vendors/portal/home.html", _ctx(
        request, "home", "Dashboard",
        store_url=store_url,
        product_count=products.count(),
        pending_products=products.filter(approval_status=ApprovalStatus.PENDING).count(),
        low_stock_products=sorted(
            [(p.name, p.stock_quantity) for p in products.filter(variants__isnull=True, stock_quantity__lte=5)]
            + [(f"{v.product.name} \u2014 {v.name}", v.stock_quantity) for v in ProductVariant.objects.filter(product__vendor=vendor, stock_quantity__lte=5).select_related("product")],
            key=lambda x: x[1],
        )[:5],
        top_products=(
            OrderItem.objects.filter(vendor_order__vendor=vendor)
            .exclude(vendor_order__status__in=[OrderStatus.CANCELLED, *UNPLACED_STATUSES])
            .values("product_id", "product__name")
            .annotate(units=Sum("quantity"), revenue=Sum("line_total"))
            .order_by("-units")[:5]
        ),
        new_orders=open_orders.filter(status=OrderStatus.PENDING).count(),
        open_orders=open_orders.count(),
        recent_orders=VendorOrder.objects.placed().filter(vendor=vendor).select_related("order")[:6],
        earnings=get_vendor_earnings(vendor=vendor) if vendor.status != VendorStatus.PENDING else None,
    ))


# ------------------------------------------------------------------------ products


@vendor_required(full_access_only=True)
@require_http_methods(["GET"])
def product_list(request: HttpRequest) -> HttpResponse:
    qs = Product.objects.filter(vendor=request.vendor).select_related("category").prefetch_related("images").order_by("-updated_at")
    query = request.GET.get("q", "").strip()
    if query:
        qs = qs.filter(Q(name__icontains=query) | Q(sku__icontains=query))
    status = request.GET.get("status", "")
    if status in ApprovalStatus.values:
        qs = qs.filter(approval_status=status)
    page_obj = Paginator(qs, 20).get_page(request.GET.get("page"))
    return render(request, "vendors/portal/product_list.html", _ctx(
        request, "products", "My products",
        page_obj=page_obj, objects=page_obj.object_list, query=query, status=status,
        approval_choices=ApprovalStatus.choices,
    ))


@vendor_required(full_access_only=True)
@require_http_methods(["GET", "POST"])
def product_create(request: HttpRequest) -> HttpResponse:
    if request.vendor.status != VendorStatus.ACTIVE:
        messages.error(request, "Your store must be active before you can publish products.")
        return redirect("vendors:portal-home")
    form = QuickProductForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        product = services.create_quick_product(
            vendor=request.vendor, actor=request.user, name=data["name"], price=data["price"],
            stock_quantity=data["stock_quantity"], image=data["image"], mrp=data["mrp"],
            category=data["category"], sku=data["sku"],
        )
        if product.approval_status == ApprovalStatus.PENDING:
            messages.success(request, f"'{product.name}' added and sent for approval.")
        else:
            messages.success(request, f"'{product.name}' added.")
        if "save_add_another" in request.POST:
            return redirect("vendors:portal-product-create")
        return redirect("vendors:portal-products")
    return render(request, "vendors/portal/product_quick_form.html", _ctx(
        request, "products", "Add product", form=form,
        optional_fields=[form["category"], form["mrp"], form["sku"]],
    ))


@vendor_required(full_access_only=True)
@require_http_methods(["GET", "POST"])
def product_update(request: HttpRequest, pk: int) -> HttpResponse:
    from dashboard.views.catalog import _render_product_form

    product = get_object_or_404(Product, pk=pk, vendor=request.vendor)
    return _render_product_form(request, product, "edit", portal_vendor=request.vendor)


@vendor_required(full_access_only=True)
@require_POST
def product_toggle_active(request: HttpRequest, pk: int) -> HttpResponse:
    product = get_object_or_404(Product, pk=pk, vendor=request.vendor)
    product.is_active = not product.is_active
    product.updated_by = request.user
    product.save(update_fields=["is_active", "updated_by", "updated_at"])
    audit.record(category="product", action="product.active_toggled", obj=product, actor=request.user,
                 changes={"is_active": product.is_active})
    messages.success(request, f"'{product.name}' is now {'active' if product.is_active else 'inactive'}.")
    return redirect("vendors:portal-products")


@vendor_required(full_access_only=True)
@require_http_methods(["GET", "POST"])
def inventory(request: HttpRequest) -> HttpResponse:
    """Quick stock updates (no re-approval needed for stock changes)."""
    from catalog.services import adjust_stock
    from catalog.exceptions import InsufficientStockError
    from catalog.models import ProductVariant

    products = Product.objects.filter(vendor=request.vendor).prefetch_related("variants").order_by("name")
    if request.method == "POST":
        kind, pk = request.POST.get("kind", ""), request.POST.get("id", "")
        try:
            new_qty = int(request.POST.get("quantity", ""))
            if new_qty < 0 or new_qty > 1_000_000:
                raise ValueError
        except ValueError:
            messages.error(request, "Enter a valid stock quantity.")
            return redirect("vendors:portal-inventory")
        if kind == "variant":
            target = get_object_or_404(ProductVariant, pk=pk, product__vendor=request.vendor)
        else:
            target = get_object_or_404(Product, pk=pk, vendor=request.vendor)
        try:
            adjust_stock(target=target, delta=new_qty - target.stock_quantity, reason=f"vendor_update:{request.user.pk}")
            messages.success(request, "Stock updated.")
        except InsufficientStockError as exc:
            messages.error(request, str(exc))
        return redirect("vendors:portal-inventory")
    return render(request, "vendors/portal/inventory.html", _ctx(request, "inventory", "Inventory", products=products))


# -------------------------------------------------------------------------- orders


@vendor_required
@require_http_methods(["GET"])
def order_list(request: HttpRequest) -> HttpResponse:
    qs = VendorOrder.objects.placed().filter(vendor=request.vendor).select_related("order").order_by("-created_at")
    status = request.GET.get("status", "")
    if status in OrderStatus.values:
        qs = qs.filter(status=status)
    query = request.GET.get("q", "").strip()
    if query:
        qs = qs.filter(reference__icontains=query)
    page_obj = Paginator(qs, 20).get_page(request.GET.get("page"))
    return render(request, "vendors/portal/order_list.html", _ctx(
        request, "orders", "Orders", page_obj=page_obj, objects=page_obj.object_list,
        statuses=PLACED_STATUS_CHOICES, status=status, query=query,
    ))


@vendor_required
@require_http_methods(["GET"])
def order_detail(request: HttpRequest, pk: int) -> HttpResponse:
    """A vendor sees only its own items plus the delivery details needed for fulfilment."""
    vo = get_object_or_404(
        VendorOrder.objects.placed().select_related("order", "vendor").prefetch_related("items__product"), pk=pk, vendor=request.vendor
    )
    snap = vo.order.delivery_address_snapshot or {}
    flagged = bool(self_dealing_reasons(vo))
    actions = [
        (s, VENDOR_ACTIONS[s]) for s in next_statuses(vo.status)
        if s in VENDOR_ACTIONS and not (flagged and s == OrderStatus.DELIVERED)
    ]
    return render(request, "vendors/portal/order_detail.html", _ctx(
        request, "orders", f"Order {vo.reference}", vo=vo, address=snap, actions=actions, flagged_for_review=flagged,
        history=vo.status_history.select_related("changed_by"),
    ))


@vendor_required
@require_POST
def order_transition(request: HttpRequest, pk: int) -> HttpResponse:
    vo = get_object_or_404(VendorOrder.objects.placed(), pk=pk, vendor=request.vendor)
    new_status = request.POST.get("new_status", "")
    if new_status not in VENDOR_ACTIONS:
        raise Http404()
    try:
        transition_vendor_order(
            vendor_order=vo,
            new_status=new_status,
            actor=request.user,
            note=request.POST.get("note", ""),
            tracking_reference=request.POST.get("tracking_reference") or None,
            courier_name=request.POST.get("courier_name") or None,
        )
        messages.success(request, f"{vo.reference}: {_STATUS_LABELS.get(new_status)}.")
    except InvalidOrderStatusTransitionError as exc:
        messages.error(request, str(exc))
    return redirect("vendors:portal-order-detail", pk=pk)


# ------------------------------------------------------------------------ earnings


@vendor_required
@require_http_methods(["GET"])
def earnings(request: HttpRequest) -> HttpResponse:
    vendor = request.vendor
    ledger = Paginator(LedgerEntry.objects.filter(vendor=vendor).select_related("vendor_order"), 15).get_page(request.GET.get("page"))
    from finance.models import CommissionEntry

    commissions = CommissionEntry.objects.filter(vendor_order__vendor=vendor).select_related("vendor_order", "order_item")[:30]
    return render(request, "vendors/portal/earnings.html", _ctx(
        request, "earnings", "Earnings & settlements",
        summary=get_vendor_earnings(vendor=vendor),
        ledger=ledger,
        settlements=Settlement.objects.filter(vendor=vendor)[:20],
        commissions=commissions,
    ))


# ------------------------------------------------------------------ store settings


@vendor_required(full_access_only=True)
@require_http_methods(["GET", "POST"])
def store_settings(request: HttpRequest) -> HttpResponse:
    vendor = request.vendor
    form = StoreSettingsForm(request.POST or None, request.FILES or None, instance=vendor)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Store settings saved.")
        return redirect("vendors:portal-store")
    return render(request, "vendors/portal/store_settings.html", _ctx(
        request, "store", "Store settings", form=form,
        store_url=request.build_absolute_uri(vendor.get_absolute_url()),
    ))


# ------------------------------------------------------------------- collections


@vendor_required(full_access_only=True)
@require_http_methods(["GET"])
def collection_list(request: HttpRequest) -> HttpResponse:
    collections = Collection.objects.filter(vendor=request.vendor).annotate(product_count=Count("products"))
    return render(request, "vendors/portal/collection_list.html", _ctx(request, "collections", "Collections", collections=collections))


@vendor_required(full_access_only=True)
@require_http_methods(["GET", "POST"])
def collection_edit(request: HttpRequest, pk: int | None = None) -> HttpResponse:
    collection = get_object_or_404(Collection, pk=pk, vendor=request.vendor) if pk else None
    form = CollectionForm(request.POST or None, request.FILES or None, instance=collection, vendor=request.vendor)
    if request.method == "POST" and form.is_valid():
        saved = form.save()
        audit.record(category="product", action="collection.saved", obj=saved, actor=request.user,
                     changes={"name": saved.name, "products": saved.products.count()})
        messages.success(request, f"Collection '{saved.name}' saved.")
        return redirect("vendors:portal-collections")
    return render(request, "vendors/portal/collection_form.html", _ctx(
        request, "collections", "Edit collection" if collection else "New collection", form=form, collection=collection,
    ))


@vendor_required(full_access_only=True)
@require_POST
def collection_delete(request: HttpRequest, pk: int) -> HttpResponse:
    collection = get_object_or_404(Collection, pk=pk, vendor=request.vendor)
    name = collection.name
    collection.delete()      # products stay; only the grouping is removed
    audit.record(category="product", action="collection.deleted", object_type="catalog.Collection", object_repr=name, actor=request.user)
    messages.success(request, f"Collection '{name}' deleted. Its products were not affected.")
    return redirect("vendors:portal-collections")
