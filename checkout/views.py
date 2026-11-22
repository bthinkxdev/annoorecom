"""HTTP views for the checkout app — Cash on Delivery, multi-vendor, guest or registered."""

from __future__ import annotations

import logging
import re

from django.conf import settings
from django.contrib import messages
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from accounts.selectors import get_address_by_id, get_saved_addresses
from cart.selectors import get_cart_for_request, get_cart_summary
from cart.services import get_or_create_cart
from catalog.exceptions import InsufficientStockError
from checkout.exceptions import CheckoutError
from checkout.forms import CheckoutAddressForm, CheckoutDeliveryForm, CheckoutPaymentForm
from checkout.services import (
    create_checkout_session,
    place_order,
    start_checkout_reservation,
    update_checkout_session,
)
from core import meta_pixel
from core.validators import EMIRATES, MOBILE_ERROR, PINCODE_ERROR, format_uae_mobile, normalize_postal_code
from orders.models import OrderSource
from payments.registry import get_enabled_gateways

logger = logging.getLogger(__name__)


def _get_checkout_cart(request: HttpRequest, create: bool = False):
    if request.GET.get("mode") == "cart":
        request.session["checkout_mode"] = "cart"
    if request.session.get("checkout_mode") == "buy_now":
        buy_now_cart_id = request.session.get("buy_now_cart_id")
        if buy_now_cart_id:
            from cart.models import Cart

            cart = Cart.objects.filter(pk=buy_now_cart_id).first()
            if cart:
                return cart
    if create:
        return get_or_create_cart(request=request)
    return get_cart_for_request(request=request)


def _source(request: HttpRequest):
    """(order source, vendor) — storefront when the customer was last browsing a vendor store."""
    from vendors.models import Vendor

    vendor_id = request.session.get("store_context")
    if vendor_id:
        vendor = Vendor.objects.filter(pk=vendor_id).first()
        if vendor:
            return OrderSource.STOREFRONT, vendor
    return OrderSource.MARKETPLACE, None


@require_POST
def checkout_fix_stock_view(request: HttpRequest) -> HttpResponse:
    """Reduce cart lines that exceed available stock down to what is available."""
    cart = _get_checkout_cart(request=request, create=False)
    if not cart:
        return HttpResponse("")
    from cart.models import CartItem
    from cart.services import _resolve_unit_price

    for item in CartItem.objects.filter(cart=cart).select_related("product", "variant"):
        max_stock = (item.variant.stock_quantity if item.variant else item.product.stock_quantity) or 0
        if 0 < max_stock < item.quantity:
            user = cart.customer_profile.user if (cart.customer_profile and cart.customer_profile.user_id) else None
            try:
                unit_price = _resolve_unit_price(product=item.product, variant=item.variant, user=user, quantity=max_stock)
            except Exception:
                unit_price = item.unit_price_at_add
            item.quantity = max_stock
            item.unit_price_at_add = unit_price
            item.save(update_fields=["quantity", "unit_price_at_add", "updated_at"])
    return redirect("checkout:checkout")


@never_cache
@require_GET
def checkout_view(request: HttpRequest) -> HttpResponse:
    """
    Checkout page. Opening it reserves the cart's stock for N minutes (default 15) and renders
    a countdown; when the timer ends the hold is released automatically.
    """
    cart = _get_checkout_cart(request=request, create=True)
    summary = get_cart_summary(cart=cart)

    profile = None
    if request.user.is_authenticated:
        from accounts.services import ensure_customer_profile_for_user

        profile = ensure_customer_profile_for_user(user=request.user)

    source, source_vendor = _source(request)
    session = create_checkout_session(
        cart=cart,
        customer_profile=profile,
        session_key=request.session.session_key or "",
        source=source,
        source_vendor=source_vendor,
    )

    addresses = []
    if profile:
        #the default address first, then the rest of the address book
        saved = list(get_saved_addresses(customer_profile=profile, page_size=10)["results"])
        default_id = profile.default_address_id
        addresses = sorted(saved, key=lambda a: a.pk != default_id)

    gateways = get_enabled_gateways()
    selected_gateway_key = request.session.get("checkout_gateway_key") or (next(iter(gateways), ""))

    reservation = None
    shortages = []
    if summary.lines and not summary.has_stock_issues:
        reservation = start_checkout_reservation(session=session, summary=summary)
        if not reservation.ok:
            shortages = reservation.shortages
            reservation = None

    expires_at = session.reservation_expires_at if reservation else None
    is_buy_now = request.session.get("checkout_mode") == "buy_now"
    mpx_events = []
    if summary.lines:
        params = meta_pixel.lines_params(summary.lines, value=summary.grand_total, currency=cart.currency)
        params["checkout_type"] = "buy_now" if is_buy_now else "cart"
        mpx_events.append(meta_pixel.event("InitiateCheckout", params))

    from core.services import get_site_settings

    site = get_site_settings()
    return render(request, "checkout/checkout.html", {
        "mpx_events": mpx_events,
        "cart": cart,
        "summary": summary,
        "quote": summary.quote,
        "checkout_session": session,
        "addresses": addresses,
        "emirates": EMIRATES,
        "payment_gateways": gateways,
        "selected_gateway_key": selected_gateway_key,
        "is_buy_now": is_buy_now,
        "reservation_active": expires_at is not None,
        "reservation_expires_ms": int(expires_at.timestamp() * 1000) if expires_at else 0,
        "reservation_minutes": site.reservation_minutes,
        "shortages": shortages,
    })


def _validate_contact(post) -> tuple[dict, dict]:
    """Return (cleaned, errors) for the contact block."""
    errors: dict[str, list[str]] = {}
    name = post.get("guest_name", "").strip()
    email = post.get("guest_email", "").strip()
    phone = post.get("guest_phone", "").strip()
    if not name:
        errors["guest_name"] = ["Name is required."]
    if not email:
        errors["guest_email"] = ["Email is required."]
    else:
        try:
            validate_email(email)
        except ValidationError:
            errors["guest_email"] = ["Enter a valid email address."]
    if not phone:
        errors["guest_phone"] = ["Mobile number is required."]
    elif not format_uae_mobile(phone):
        errors["guest_phone"] = [MOBILE_ERROR]
    return {"name": name, "email": email, "phone": format_uae_mobile(phone)}, errors


def _validate_address(post) -> tuple[dict, dict]:
    errors: dict[str, list[str]] = {}
    line1 = post.get("guest_address_line1", "").strip()
    line2 = post.get("guest_address_line2", "").strip()
    city = post.get("guest_city", "").strip()
    emirate = post.get("guest_state", "").strip()
    postal = post.get("guest_pincode", "").strip()
    if not line1:
        errors["guest_address_line1"] = ["Address line 1 is required."]
    elif not re.search(r"[A-Za-z0-9]", line1) or re.fullmatch(r"^[^A-Za-z]*$", line1) and not re.search(r"\d", line1):
        errors["guest_address_line1"] = ["Enter a valid address."]
    if not city:
        errors["guest_city"] = ["City / area is required."]
    if emirate not in EMIRATES:
        errors["guest_state"] = ["Select an emirate."]
    if postal and not normalize_postal_code(postal):
        errors["guest_pincode"] = [PINCODE_ERROR]
    return {"line1": line1, "line2": line2, "city": city, "state": emirate, "pincode": postal}, errors


@require_http_methods(["POST"])
def checkout_place_order_view(request: HttpRequest) -> HttpResponse:
    """Validate the form, then place the order atomically (stock, vendor split, VAT, commission)."""
    form = CheckoutPaymentForm(request.POST)
    if not form.is_valid():
        return render(request, "checkout/partials/errors.html", {"errors": form.errors})

    cart = _get_checkout_cart(request=request, create=False)
    if cart is None:
        raise Http404("Cart not found.")

    profile = None
    if request.user.is_authenticated:
        from accounts.services import ensure_customer_profile_for_user

        profile = ensure_customer_profile_for_user(user=request.user)

    source, source_vendor = _source(request)
    session = create_checkout_session(
        cart=cart, customer_profile=profile, session_key=request.session.session_key or "",
        source=source, source_vendor=source_vendor,
    )

    contact, errors = _validate_contact(request.POST)

    address = None
    address_form = CheckoutAddressForm(request.POST)
    if address_form.is_valid() and address_form.cleaned_data.get("address_id") and profile:
        address = get_address_by_id(address_id=address_form.cleaned_data["address_id"], customer_profile=profile)
    new_address = {}
    if address is None:
        new_address, addr_errors = _validate_address(request.POST)
        errors.update(addr_errors)
    elif address.state not in EMIRATES:
        errors["address_id"] = ["Please update the emirate on your saved address."]

    gateway_key = form.cleaned_data["gateway_key"]
    if gateway_key not in get_enabled_gateways():
        errors["gateway_key"] = ["Select an available payment method."]

    if errors:
        return render(request, "checkout/partials/errors.html", {"errors": errors})

    #A guest typing the email of an existing account must not be able to rewrite that account's
    #name, phone or address book: the order uses exactly what was typed here (stored on the session),
    #and the account itself is only touched for signed-in customers or brand-new accounts.
    from accounts.models import CustomerProfile

    owns_account = profile is not None
    if profile is None:
        existing = CustomerProfile.objects.filter(user__email__iexact=contact["email"]).first()
        if existing is None:
            from accounts.services import login_or_create_customer_by_email

            profile = login_or_create_customer_by_email(email=contact["email"], name=contact["name"])
            owns_account = True
        else:
            profile = existing

    if address is not None:
        address_data = {"label": address.label, "line1": address.line1, "line2": address.line2, "city": address.city,
                        "state": address.state, "pincode": address.pincode}
    else:
        address_data = {"label": "Delivery Address", **new_address}

    if owns_account:
        changed = False
        if contact["phone"] and profile.phone != contact["phone"]:
            profile.phone = contact["phone"]
            changed = True
        if changed:
            profile.save(update_fields=["phone", "updated_at"])
        first, _sep, last = contact["name"].partition(" ")
        if profile.user.first_name != first or profile.user.last_name != last:
            profile.user.first_name, profile.user.last_name = first, last
            profile.user.save(update_fields=["first_name", "last_name"])
        if address is None:
            from accounts.models import Address
            from accounts.services import set_default_address

            address = Address.objects.filter(customer_profile=profile, **new_address).first() or Address.objects.create(
                customer_profile=profile, label="Delivery Address", **new_address
            )
            set_default_address(customer_profile=profile, address_id=address.pk)
    update_checkout_session(
        checkout_session=session,
        address=address if owns_account else None,
        contact={
            "name": contact["name"], "email": contact["email"], "phone": contact["phone"],
            "label": address_data.get("label", ""), "line1": address_data["line1"], "line2": address_data["line2"],
            "city": address_data["city"], "state": address_data["state"], "pincode": address_data["pincode"],
        },
    )
    if session.customer_profile_id != profile.pk:
        session.customer_profile = profile
        session.save(update_fields=["customer_profile", "updated_at"])

    delivery_form = CheckoutDeliveryForm(request.POST)
    if delivery_form.is_valid():
        update_checkout_session(checkout_session=session, delivery_date=delivery_form.cleaned_data.get("delivery_date"))

    summary = get_cart_summary(cart=cart)
    if summary.has_stock_issues:
        response = render(request, "checkout/partials/errors.html", {"errors": {"__all__": [
            _("Some items are out of stock or unavailable. Please review your order summary.")
        ]}})
        response["HX-Trigger"] = "stockChanged"
        return response

    try:
        order = place_order(
            checkout_session_id=session.pk,
            idempotency_key=form.cleaned_data["idempotency_key"],
            gateway_key=gateway_key,
            customer_profile=profile,
            is_guest_checkout=not request.user.is_authenticated,
            terms_accepted=form.cleaned_data["accept_terms"],
        )
    except InsufficientStockError as exc:
        response = render(request, "checkout/partials/errors.html", {"errors": {"__all__": [str(exc)]}})
        response["HX-Trigger"] = "stockChanged"
        return response
    except CheckoutError as exc:
        return render(request, "checkout/partials/errors.html", {"errors": {"__all__": [str(exc)]}})

    if meta_pixel.is_enabled():
        tracking = meta_pixel.capture_tracking_context(
            request, checkout_type="buy_now" if request.session.get("checkout_mode") == "buy_now" else "cart"
        )
        tracking["source_url"] = request.build_absolute_uri(
            reverse("checkout:confirmation", kwargs={"reference": order.public_reference})
        )
        order.meta_tracking = tracking
        order.save(update_fields=["meta_tracking", "updated_at"])

    request.session["last_order_reference"] = order.public_reference
    confirmation_url = reverse("checkout:confirmation", kwargs={"reference": order.public_reference})
    if request.headers.get("HX-Request"):
        response = HttpResponse()
        response["HX-Redirect"] = confirmation_url
        return response
    return redirect(confirmation_url)


def _coupon_attempts_exceeded(request: HttpRequest) -> bool:
    """Throttle coupon guesses (default 10 per 10 minutes per client) so codes can't be brute-forced."""
    #behind a proxy the LAST X-Forwarded-For hop is the one the proxy itself appended; earlier hops are client-supplied
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    ip = (forwarded.split(",")[-1].strip() if forwarded else request.META.get("REMOTE_ADDR", "")) or "unknown"
    key = f"coupon-try:{ip}"
    limit = getattr(settings, "COUPON_ATTEMPT_LIMIT", 10)
    if cache.add(key, 1, timeout=600):
        return False
    try:
        return cache.incr(key) > limit
    except ValueError:
        cache.set(key, 1, timeout=600)
        return False


def _coupon_cart_and_return(request: HttpRequest):
    """The cart a coupon belongs to, and where to go back to (cart page or checkout; nothing else)."""
    if request.POST.get("next") == "cart":
        return get_cart_for_request(request=request), reverse("cart:page")
    return _get_checkout_cart(request=request), reverse("checkout:checkout")


@require_POST
def coupon_apply_view(request: HttpRequest) -> HttpResponse:
    """Apply a vendor coupon to the cart. The code is validated server-side against the live cart."""
    from coupons.services import CouponError, apply_coupon_to_cart

    cart, back = _coupon_cart_and_return(request)
    if cart is None:
        raise Http404("Cart not found.")
    if _coupon_attempts_exceeded(request):
        messages.error(request, _("Too many attempts. Please wait a few minutes and try again."))
        return redirect(back)
    try:
        application = apply_coupon_to_cart(cart=cart, code=request.POST.get("code", ""))
    except CouponError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, _("Coupon %(code)s applied: AED %(amount)s off %(store)s items.") % {
            "code": application.coupon.code, "amount": application.discount, "store": application.coupon.vendor.store_name,
        })
    return redirect(back)


@require_POST
def coupon_remove_view(request: HttpRequest) -> HttpResponse:
    from coupons.services import remove_coupon_from_cart

    cart, back = _coupon_cart_and_return(request)
    if cart is None:
        raise Http404("Cart not found.")
    remove_coupon_from_cart(cart=cart)
    messages.success(request, _("Coupon removed."))
    return redirect(back)


@never_cache
@require_GET
def checkout_confirmation_view(request: HttpRequest, reference: str) -> HttpResponse:
    """Order confirmation page, addressed by the unguessable tracking reference."""
    from orders.models import Order

    request.session["checkout_mode"] = "cart"
    order = get_object_or_404(
        Order.objects.prefetch_related("vendor_orders__vendor", "vendor_orders__items"), public_reference=reference.upper()
    )
    purchase_event = meta_pixel.purchase_page_event(order)
    return render(request, "checkout/confirmation_page.html", {
        "order": order,
        "vendor_orders": order.vendor_orders.all(),
        "mpx_events": [purchase_event] if purchase_event else [],
    })
