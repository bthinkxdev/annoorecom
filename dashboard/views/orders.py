"""Order management for staff / Super Admin: list, detail, vendor-order transitions, COD collection, refund retries."""

from __future__ import annotations

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import F, Q
from django.db.models.functions import Coalesce
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from dashboard.access import dashboard_required
from orders.exceptions import InvalidOrderStatusTransitionError, OrderNotEditableError
from orders.forms import OrderAddressForm
from orders.models import UNPLACED_STATUSES, Order, OrderSource, OrderStatus, VendorOrder
from orders.services import (
    self_dealing_reasons,
    ADDRESS_EDITABLE_STATUSES,
    next_statuses,
    transition_order_status,
    transition_vendor_order,
    update_order_delivery_address,
)
from vendors.models import Vendor

_STATUS_LABELS = dict(OrderStatus.choices)


@dashboard_required
@require_http_methods(["GET"])
def order_list(request: HttpRequest) -> HttpResponse:
    """Paginated, filterable order list (status, payment, vendor, source, search)."""
    qs = Order.objects.select_related("customer_profile__user", "currency", "source_vendor").prefetch_related(
        "vendor_orders__vendor"
    )
    qs = qs.order_by(Coalesce("success_at", "created_at").desc(), "-created_at")

    tab = request.GET.get("tab", "").strip()
    status = request.GET.get("status", "").strip()
    if tab == "abandoned":
        qs = qs.filter(order_status__in=UNPLACED_STATUSES)
        if status:
            qs = qs.filter(order_status=status)
    else:
        # unpaid card checkouts are not orders yet: staff see them only by filtering for them
        qs = qs.filter(order_status=status) if status else qs.placed()
    vendor_id = request.GET.get("vendor", "").strip()
    if vendor_id.isdigit():
        qs = qs.filter(vendor_orders__vendor_id=int(vendor_id)).distinct()
    source = request.GET.get("source", "").strip()
    if source in OrderSource.values:
        qs = qs.filter(source=source)
    customer = request.GET.get("customer", "").strip()
    if customer:
        qs = qs.filter(
            Q(customer_profile__user__first_name__icontains=customer)
            | Q(customer_profile__user__last_name__icontains=customer)
            | Q(customer_profile__user__email__icontains=customer)
            | Q(customer_profile__phone__icontains=customer)
        ).distinct()
    query = request.GET.get("q", "").strip()
    if query:
        qs = qs.filter(
            Q(order_number__icontains=query)
            | Q(public_reference__icontains=query)
            | Q(vendor_orders__reference__icontains=query)
            | Q(contact_name__icontains=query)
        ).distinct()

    from payments.models import PaymentStatus

    payment_status = request.GET.get("payment_status", "").strip()
    if payment_status:
        qs = qs.filter(payment_transactions__status=payment_status).distinct()

    page_obj = Paginator(qs, 25).get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)

    def _clear_url(param: str) -> str:
        p = request.GET.copy()
        p.pop("page", None)
        p.pop(param, None)
        return f"{request.path}?{p.urlencode()}" if p else request.path

    active_filters = []
    if status:
        active_filters.append({"label": _STATUS_LABELS.get(status, status), "clear_url": _clear_url("status")})
    if vendor_id.isdigit():
        v = Vendor.objects.filter(pk=vendor_id).first()
        active_filters.append({"label": f"Vendor: {v.store_name if v else vendor_id}", "clear_url": _clear_url("vendor")})
    if source in OrderSource.values:
        active_filters.append({"label": dict(OrderSource.choices)[source], "clear_url": _clear_url("source")})
    if payment_status:
        active_filters.append({
            "label": f"Payment: {dict(PaymentStatus.choices).get(payment_status, payment_status)}",
            "clear_url": _clear_url("payment_status"),
        })
    if customer:
        active_filters.append({"label": f'Customer: "{customer}"', "clear_url": _clear_url("customer")})
    if query:
        active_filters.append({"label": f'Search: "{query}"', "clear_url": _clear_url("q")})

    return render(request, "dashboard/orders/list.html", {
        "nav_section": "orders",
        "page_title": "Orders",
        "page_obj": page_obj,
        "objects": page_obj.object_list,
        "statuses": OrderStatus.choices,
        "payment_statuses": PaymentStatus.choices,
        "vendors": Vendor.objects.order_by("store_name"),
        "sources": OrderSource.choices,
        "current_tab": tab,
        "current_status": status,
        "current_vendor": vendor_id,
        "current_source": source,
        "current_customer": customer,
        "current_payment_status": payment_status,
        "search_query": query,
        "querystring": params.urlencode(),
        "active_filters": active_filters,
    })


@dashboard_required
@require_http_methods(["GET"])
def order_detail(request: HttpRequest, pk: int) -> HttpResponse:
    """Order detail: vendor orders with their own status controls, payment, history."""
    order = get_object_or_404(
        Order.objects.select_related("customer_profile__user", "currency", "source_vendor"), pk=pk
    )
    vendor_orders = []
    for vo in order.vendor_orders.select_related("vendor").prefetch_related("items__product"):
        vo.allowed_choices = [(s, _STATUS_LABELS[s]) for s in next_statuses(vo.status)]
        vo.self_dealing = self_dealing_reasons(vo)
        vendor_orders.append(vo)

    snapshot = order.delivery_address_snapshot or {}
    address_form = OrderAddressForm(initial={k: snapshot.get(k, "") for k in
                                             ("name", "email", "phone", "line1", "line2", "city", "state", "pincode")})
    open_statuses = {vo.status for vo in vendor_orders}
    return render(request, "dashboard/orders/detail.html", {
        "nav_section": "orders",
        "page_title": f"Order {order.order_number}",
        "order": order,
        "is_placed": order.order_status not in UNPLACED_STATUSES,
        "vendor_orders": vendor_orders,
        "history": order.status_history.select_related("changed_by", "vendor_order").all(),
        "payments": order.payment_transactions.select_related("currency").prefetch_related("refunds"),
        "address_form": address_form,
        "address_editable": bool(open_statuses) and open_statuses <= (ADDRESS_EDITABLE_STATUSES | {OrderStatus.CANCELLED}),
        "can_collect_cod": (
            order.order_status in (OrderStatus.DISPATCHED, OrderStatus.DELIVERED, OrderStatus.PARTIALLY_DELIVERED)
            and order.payment_transactions.filter(gateway_key="cod", status="pending").exists()
        ),
        "can_force": request.user.is_superuser,
    })


@dashboard_required
@require_POST
def vendor_order_transition(request: HttpRequest, pk: int) -> HttpResponse:
    """Move one vendor order through the state machine (staff act on behalf of the vendor)."""
    vendor_order = get_object_or_404(VendorOrder.objects.placed().select_related("order"), pk=pk)
    new_status = request.POST.get("new_status", "")
    try:
        transition_vendor_order(
            vendor_order=vendor_order,
            new_status=new_status,
            actor=request.user,
            note=request.POST.get("note", ""),
            tracking_reference=request.POST.get("tracking_reference") or None,
            courier_name=request.POST.get("courier_name") or None,
            force=request.user.is_superuser and request.POST.get("force") == "1",
        )
        messages.success(request, f"{vendor_order.reference} moved to {_STATUS_LABELS.get(new_status, new_status)}.")
    except InvalidOrderStatusTransitionError as exc:
        messages.error(request, str(exc))
    return redirect("dashboard:order-detail", pk=vendor_order.order_id)


@dashboard_required
@require_POST
def order_transition(request: HttpRequest, pk: int) -> HttpResponse:
    """Apply a status to every open vendor order of the parent order (e.g. confirm all)."""
    order = get_object_or_404(Order.objects.placed(), pk=pk)
    new_status = request.POST.get("new_status", "")
    try:
        transition_order_status(order=order, new_status=new_status, actor=request.user, note=request.POST.get("note", ""))
        messages.success(request, f"Order updated to {_STATUS_LABELS.get(new_status, new_status)}.")
    except InvalidOrderStatusTransitionError as exc:
        messages.error(request, str(exc))
    return redirect("dashboard:order-detail", pk=pk)


@dashboard_required
@require_POST
def order_collect_cod(request: HttpRequest, pk: int) -> HttpResponse:
    """Record that the COD cash for this order has been collected."""
    from payments.services import mark_cod_collected

    order = get_object_or_404(Order, pk=pk)
    if order.order_status not in (OrderStatus.DISPATCHED, OrderStatus.DELIVERED, OrderStatus.PARTIALLY_DELIVERED):
        messages.error(request, "COD can only be marked collected after dispatch or delivery.")
        return redirect("dashboard:order-detail", pk=pk)
    if mark_cod_collected(order=order, actor=request.user):
        messages.success(request, "Cash on Delivery payment marked as collected.")
    else:
        messages.error(request, "No Cash on Delivery payment found for this order.")
    return redirect("dashboard:order-detail", pk=pk)


@dashboard_required
@require_POST
def order_refund_retry(request: HttpRequest, pk: int, refund_pk: int) -> HttpResponse:
    """Send a card refund again after it failed or got no answer from Stripe."""
    from payments.models import PaymentRefund, RefundStatus
    from payments.stripe_services import retry_refund

    get_object_or_404(PaymentRefund, pk=refund_pk, payment__order_id=pk)
    refund = retry_refund(refund_pk)
    if refund.status == RefundStatus.FAILED or not refund.external_id:
        messages.error(request, f"The refund could not be sent: {refund.failure_message or 'no answer from Stripe'}")
    else:
        messages.success(request, f"Refund of AED {refund.amount} sent to the customer's card.")
    return redirect("dashboard:order-detail", pk=pk)


@dashboard_required
@require_http_methods(["GET"])
def order_invoice_detail(request: HttpRequest, pk: int) -> HttpResponse:
    """VAT-ready HTML invoice for an order (one section per vendor)."""
    from core.services import get_site_settings

    order = get_object_or_404(Order.objects.placed().select_related("customer_profile__user", "currency"), pk=pk)
    return render(request, "shared/order_invoice.html", {
        "order": order,
        "vendor_orders": order.vendor_orders.select_related("vendor").prefetch_related("items"),
        "site_settings": get_site_settings(),
    })


@dashboard_required
@require_http_methods(["POST"])
def order_bulk_invoice_detail(request: HttpRequest) -> HttpResponse:
    """Printable invoices for the selected orders."""
    from core.services import get_site_settings

    order_ids = [i for i in request.POST.getlist("order_ids") if i.isdigit()]
    if not order_ids:
        messages.error(request, "No orders selected for printing.")
        return redirect("dashboard:order-list")
    orders_qs = (
        Order.objects.select_related("customer_profile__user", "currency")
        .prefetch_related("vendor_orders__vendor", "vendor_orders__items")
        .placed()
        .filter(pk__in=order_ids)
        .order_by(F("success_at").desc(nulls_last=True), "-created_at")
    )
    return render(request, "shared/order_bulk_invoice.html", {"orders": orders_qs, "site_settings": get_site_settings()})


@dashboard_required
@require_POST
def order_address_update(request: HttpRequest, pk: int) -> HttpResponse:
    """Update an order's frozen delivery address snapshot (until dispatched)."""
    order = get_object_or_404(Order.objects.placed(), pk=pk)
    form = OrderAddressForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Could not update address: please check the fields and try again.")
        return redirect("dashboard:order-detail", pk=pk)
    try:
        update_order_delivery_address(order=order, data=form.cleaned_data, actor=request.user)
        messages.success(request, "Delivery address updated.")
    except OrderNotEditableError as exc:
        messages.error(request, str(exc))
    return redirect("dashboard:order-detail", pk=pk)
