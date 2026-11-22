"""HTTP views for the orders app: customer order history and guest order tracking."""

from __future__ import annotations

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from orders.selectors import get_customer_orders, get_order_by_reference, get_order_tracking_view


def _profile(request: HttpRequest):
    """The signed-in user's customer profile (created on demand for staff / vendor logins)."""
    from accounts.services import ensure_customer_profile_for_user

    return ensure_customer_profile_for_user(user=request.user)


@login_required
@require_GET
def order_tracking_view(request: HttpRequest, order_id: int) -> HttpResponse:
    """Registered customer's order tracking page with status timeline."""
    tracking = get_order_tracking_view(order_id=order_id, customer_profile=_profile(request))
    if tracking is None:
        raise Http404("Order not found.")
    return render(request, "orders/tracking.html", {
        "tracking": tracking,
        "order": tracking.order,
        "status_history": tracking.status_history,
    })


@login_required
@require_GET
def order_list_view(request: HttpRequest) -> HttpResponse:
    """Customer order history page."""
    profile = _profile(request)
    page = int(request.GET.get("page", 1)) if request.GET.get("page", "1").isdigit() else 1
    orders_page = get_customer_orders(customer_profile=profile, page=page, page_size=20)
    return render(request, "orders/order_list.html", {
        "orders": orders_page["results"],
        "pagination": {
            "page": orders_page["page"],
            "total_count": orders_page["total_count"],
            "total_pages": orders_page["total_pages"],
            "has_next": orders_page["has_next"],
            "has_previous": orders_page["has_previous"],
        },
    })


@login_required
@require_GET
def order_detail_view(request: HttpRequest, order_id: int) -> HttpResponse:
    """Customer order details page (only the customer's own orders)."""
    tracking = get_order_tracking_view(order_id=order_id, customer_profile=_profile(request))
    if tracking is None:
        raise Http404("Order not found.")
    return render(request, "orders/order_detail.html", {
        "order": tracking.order,
        "vendor_orders": tracking.order.vendor_orders.select_related("vendor").prefetch_related("items__product"),
        "tracking": tracking,
    })


# ------------------------------------------------------------- guest order tracking


def _client_ip(request: HttpRequest) -> str:
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    return (forwarded.split(",")[0].strip() if forwarded else request.META.get("REMOTE_ADDR", "")) or "unknown"


def _rate_limited(request: HttpRequest) -> bool:
    """Throttle tracking lookups per IP (default 10 / minute) so references can't be probed."""
    key = f"order-track:{_client_ip(request)}"
    limit = getattr(settings, "ORDER_TRACKING_RATE_LIMIT", 10)
    if cache.add(key, 1, timeout=60):
        return False
    try:
        return cache.incr(key) > limit
    except ValueError:  # key expired between add and incr
        cache.set(key, 1, timeout=60)
        return False


@never_cache
@require_http_methods(["GET", "POST"])
def track_lookup(request: HttpRequest) -> HttpResponse:
    """Guests (and anyone) track an order with the order reference alone."""
    error = ""
    if request.method == "POST":
        if _rate_limited(request):
            return render(request, "orders/track_lookup.html", {"error": "Too many attempts. Please wait a minute and try again."}, status=429)
        reference = request.POST.get("reference", "").strip().upper()
        if get_order_by_reference(reference=reference) is not None:
            return redirect("orders:track-result", reference=reference)
        error = "We couldn't find an order with that reference."
    return render(request, "orders/track_lookup.html", {"error": error, "reference": request.POST.get("reference", "")})


@never_cache
@require_GET
def track_result(request: HttpRequest, reference: str) -> HttpResponse:
    """Public tracking page — status and items only, with the delivery address masked."""
    if _rate_limited(request):
        return render(request, "orders/track_lookup.html", {"error": "Too many attempts. Please wait a minute and try again."}, status=429)
    order = get_order_by_reference(reference=reference.upper())
    if order is None:
        raise Http404("Order not found.")
    snap = order.delivery_address_snapshot or {}
    phone = str(snap.get("phone") or "")
    masked = {
        "first_name": (snap.get("name") or "").split(" ")[0],
        "city": snap.get("city", ""),
        "state": snap.get("state", ""),
        "phone": f"{'•' * max(len(phone) - 3, 0)}{phone[-3:]}" if phone else "",
    }
    response = render(request, "orders/track_result.html", {
        "order": order,
        "vendor_orders": order.vendor_orders.select_related("vendor").prefetch_related("items"),
        "history": order.status_history.filter(vendor_order__isnull=True),
        "masked": masked,
    })
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response
