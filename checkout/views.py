"""HTTP views for the checkout app — Cash on Delivery or card, multi-vendor, guest or registered."""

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
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from accounts.selectors import get_address_by_id, get_saved_addresses
from cart.selectors import get_cart_for_request, get_cart_summary
from catalog.exceptions import InsufficientStockError
from checkout.exceptions import CheckoutError
from checkout.models import CheckoutSession
from checkout.forms import CheckoutAddressForm, CheckoutDeliveryForm, CheckoutPaymentForm
from checkout.services import (
    create_checkout_session,
    place_order,
    start_checkout_reservation,
    update_checkout_session,
)
from core import meta_pixel, throttle
from core.i18n import localized
from core.net import client_ip
from core.validators import EMIRATES, MOBILE_ERROR, PINCODE_ERROR, format_uae_mobile, normalize_postal_code
from orders.models import UNPLACED_STATUSES, OrderSource, OrderStatus
from payments import stripe_services
from payments.models import PaymentTransaction
from payments.registry import get_enabled_gateways, get_payment_adapter

logger = logging.getLogger(__name__)

#the card payment this browser session is waiting on, so only it gets the full confirmation page
CARD_PAYMENT_SESSION_KEY = "card_payment_id"


def _get_checkout_cart(request: HttpRequest):
    if request.GET.get("mode") == "cart":
        request.session["checkout_mode"] = "cart"
    if request.session.get("checkout_mode") == "buy_now":
        buy_now_cart_id = request.session.get("buy_now_cart_id")
        if buy_now_cart_id:
            from cart.models import Cart

            cart = Cart.objects.filter(pk=buy_now_cart_id).first()
            if cart:
                return cart
    return get_cart_for_request(request=request)


def _close_open_payment(cart):
    """
    Settle a card payment this cart is still waiting on, closing its payment page if it is unpaid.
    Returns ``(outcome, payment)``, or ``(None, None)`` when nothing was waiting.
    """
    payment = (
        PaymentTransaction.objects.filter(
            gateway_key=stripe_services.GATEWAY_KEY,
            order__order_status=OrderStatus.AWAITING_PAYMENT,
            order__checkout_sessions__cart=cart,
        ).select_related("order").first()
    )
    if payment is None:
        return None, None
    return stripe_services.settle(payment_id=payment.pk, cancel=True), payment


def _paid_url(request: HttpRequest, payment: PaymentTransaction) -> str:
    """Where to send a customer whose card payment placed an order."""
    order = payment.order
    if request.session.get(CARD_PAYMENT_SESSION_KEY) != payment.pk:
        #the payment link was opened somewhere else: that browser gets the masked confirmation
        return reverse("checkout:confirmation", kwargs={"reference": order.public_reference})
    del request.session[CARD_PAYMENT_SESSION_KEY]
    request.session["last_order_reference"] = order.public_reference
    if order.coupon_code and order.is_guest_checkout:
        cart_subject = f"{client_ip(request)}:{order.coupon_code}"
        throttle.hit("coupon-guest-redeem", cart_subject, limit=getattr(settings, "COUPON_GUEST_ORDERS_PER_IP", 3), window=86400)
    return reverse("checkout:confirmation-latest")


def _refunded_message() -> str:
    return _("Your payment arrived, but we could no longer reserve your items. Your order was not placed and the full amount is being refunded to your card.")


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
    cart = _get_checkout_cart(request=request)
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
    cart = _get_checkout_cart(request=request)
    if cart is None:                                    #nothing was ever added: opening checkout creates no rows
        return redirect("cart:page")

    outcome, payment = _close_open_payment(cart)
    if outcome is stripe_services.Outcome.PAID:
        return redirect(_paid_url(request, payment))
    if outcome is stripe_services.Outcome.REFUNDED:
        messages.error(request, _refunded_message())
        return redirect("cart:page")
    if outcome is stripe_services.Outcome.OPEN:
        messages.warning(request, _("We are still checking your last card payment. If you were charged, your order will appear and you will get an email; please wait before paying again."))
        return redirect("cart:page")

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

    from core.services import get_site_settings

    site = get_site_settings()
    reservation = None
    shortages = []
    if summary.lines and not summary.has_stock_issues:
        #A live hold is simply kept; creating a NEW hold is limited per client so stock cannot be locked from fresh sessions.
        #Over the limit the customer can still order (stock is re-checked at placement), there is just no hold or timer.
        holding = session.reservation_expires_at is not None and session.reservation_expires_at > timezone.now()
        over_hold_limit = not holding and throttle.hit(
            "checkout-reserve", client_ip(request),
            limit=getattr(settings, "CHECKOUT_RESERVATIONS_PER_IP", 6), window=900,
        )
        if not over_hold_limit:
            reservation = start_checkout_reservation(session=session, summary=summary)
            if not reservation.ok:
                shortages = reservation.shortages
                reservation = None
    expires_at = reservation.expires_at if reservation else None

    is_buy_now = request.session.get("checkout_mode") == "buy_now"
    mpx_events = []
    if summary.lines:
        params = meta_pixel.lines_params(summary.lines, value=summary.grand_total, currency=cart.currency)
        params["checkout_type"] = "buy_now" if is_buy_now else "cart"
        mpx_events.append(meta_pixel.event("InitiateCheckout", params))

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

    cart = _get_checkout_cart(request=request)
    if cart is None:
        raise Http404("Cart not found.")

    #Double-submit: the key only ever finds a COMPLETED session of THIS requester's own cart; it can never
    #return someone else's order, and a key we did not generate matches nothing.
    replayed = (
        CheckoutSession.objects.filter(cart=cart, idempotency_key=form.cleaned_data["idempotency_key"], order__isnull=False)
        .exclude(order__order_status__in=UNPLACED_STATUSES)
        .select_related("order").first()
    )
    if replayed is not None:
        return _confirmation_response(request, replayed.order)

    outcome, payment = _close_open_payment(cart)
    if outcome is stripe_services.Outcome.PAID:
        return _redirect_response(request, _paid_url(request, payment))
    if outcome is stripe_services.Outcome.REFUNDED:
        return _error_response(request, _refunded_message())
    if outcome is stripe_services.Outcome.OPEN:
        return _error_response(request, _("We are still checking your last card payment. Please wait a minute and try again."))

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

    #An unauthenticated checkout never reuses or creates an account from a typed email: that would let anyone
    #file orders into a stranger's history. Guests get a pure guest order (tracked by its reference); the
    #account itself is only touched for the signed-in customer.
    if address is not None:
        address_data = {"label": address.label, "line1": address.line1, "line2": address.line2, "city": address.city,
                        "state": address.state, "pincode": address.pincode}
    else:
        address_data = {"label": "Delivery Address", **new_address}

    if profile is not None:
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
        address=address if profile is not None else None,
        contact={
            "name": contact["name"], "email": contact["email"], "phone": contact["phone"],
            "label": address_data.get("label", ""), "line1": address_data["line1"], "line2": address_data["line2"],
            "city": address_data["city"], "state": address_data["state"], "pincode": address_data["pincode"],
        },
    )
    if profile is not None and session.customer_profile_id != profile.pk:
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

    pay_online = get_payment_adapter(gateway_key=gateway_key).is_async
    if pay_online and throttle.hit("checkout-card", client_ip(request), limit=getattr(settings, "CHECKOUT_CARD_ATTEMPTS_PER_IP", 10), window=900):
        #every attempt holds stock for the life of its payment page
        return _error_response(request, _("Too many payment attempts. Please wait a few minutes and try again."))

    #typed emails are free to invent, so a guest's coupon use is also capped per client IP
    guest_coupon_subject = f"{client_ip(request)}:{cart.coupon_code}" if (profile is None and cart.coupon_code) else ""
    guest_coupon_limit = getattr(settings, "COUPON_GUEST_ORDERS_PER_IP", 3)
    if guest_coupon_subject and throttle.blocked("coupon-guest-redeem", guest_coupon_subject, limit=guest_coupon_limit, window=86400):
        return render(request, "checkout/partials/errors.html", {"errors": {"__all__": [
            _("This coupon has been used too many times from your connection. Remove it or sign in to continue.")
        ]}})

    try:
        order = place_order(
            checkout_session_id=session.pk,
            idempotency_key=session.idempotency_key,
            gateway_key=gateway_key,
            customer_profile=profile,
            is_guest_checkout=profile is None,
            terms_accepted=form.cleaned_data["accept_terms"],
        )
    except InsufficientStockError as exc:
        response = render(request, "checkout/partials/errors.html", {"errors": {"__all__": [str(exc)]}})
        response["HX-Trigger"] = "stockChanged"
        return response
    except CheckoutError as exc:
        return render(request, "checkout/partials/errors.html", {"errors": {"__all__": [str(exc)]}})

    if guest_coupon_subject and order.coupon_code and not pay_online:      #a card order counts once it is paid
        throttle.hit("coupon-guest-redeem", guest_coupon_subject, limit=guest_coupon_limit, window=86400)

    if meta_pixel.is_enabled():
        tracking = meta_pixel.capture_tracking_context(
            request, checkout_type="buy_now" if request.session.get("checkout_mode") == "buy_now" else "cart"
        )
        #never the confirmation URL: it would hand the order's tracking reference to Meta
        tracking["source_url"] = request.build_absolute_uri(reverse("checkout:checkout"))
        order.meta_tracking = tracking
        order.save(update_fields=["meta_tracking", "updated_at"])

    if not pay_online:
        return _confirmation_response(request, order)

    try:
        payment_url = stripe_services.start_payment(
            order=order,
            #Stripe substitutes the placeholder itself, so it must not be URL-encoded
            success_url=request.build_absolute_uri(reverse("checkout:payment-return")) + "?session_id={CHECKOUT_SESSION_ID}",
            cancel_url=request.build_absolute_uri(reverse("checkout:payment-cancel")),
        )
    except stripe_services.PaymentUnavailable as exc:
        return _error_response(request, str(exc))
    request.session[CARD_PAYMENT_SESSION_KEY] = order.payment_transactions.get().pk
    return _redirect_response(request, payment_url)


def _error_response(request: HttpRequest, message: str) -> HttpResponse:
    return render(request, "checkout/partials/errors.html", {"errors": {"__all__": [message]}})


def _redirect_response(request: HttpRequest, url: str) -> HttpResponse:
    if request.headers.get("HX-Request"):
        response = HttpResponse()
        response["HX-Redirect"] = url
        return response
    return redirect(url)


def _confirmation_response(request: HttpRequest, order) -> HttpResponse:
    """Remember the order for this browser session and send it to the reference-free confirmation URL."""
    request.session["last_order_reference"] = order.public_reference
    return _redirect_response(request, reverse("checkout:confirmation-latest"))


@never_cache
@require_GET
def payment_return_view(request: HttpRequest) -> HttpResponse:
    """Stripe sends the customer here after paying. The result is read from Stripe, never from this request."""
    session_id = request.GET.get("session_id", "")
    payment = None
    if session_id:
        payment = (
            PaymentTransaction.objects.filter(gateway_key=stripe_services.GATEWAY_KEY, external_intent_id=session_id)
            .select_related("order").first()
        )
    if payment is None:
        raise Http404("Payment not found.")

    outcome = stripe_services.settle(payment_id=payment.pk)
    if outcome is stripe_services.Outcome.PAID:
        return redirect(_paid_url(request, payment))
    if outcome is stripe_services.Outcome.REFUNDED:
        messages.error(request, _refunded_message())
        return redirect("cart:page")
    if outcome is stripe_services.Outcome.RELEASED:
        messages.info(request, _("The payment was not completed and you have not been charged."))
        return redirect("checkout:checkout")
    messages.info(request, _("We are confirming your payment. You will get an email as soon as your order is placed; there is no need to pay again."))
    return redirect("cart:page")


@never_cache
@require_GET
def payment_cancel_view(request: HttpRequest) -> HttpResponse:
    """Stripe's back link. Closes the payment page and returns the customer to checkout with their cart intact."""
    payment_id = request.session.get(CARD_PAYMENT_SESSION_KEY)
    payment = PaymentTransaction.objects.filter(pk=payment_id).select_related("order").first() if payment_id else None
    if payment is None:
        return redirect("checkout:checkout")
    outcome = stripe_services.settle(payment_id=payment.pk, cancel=True)
    if outcome is stripe_services.Outcome.PAID:
        return redirect(_paid_url(request, payment))
    if outcome is stripe_services.Outcome.RELEASED:
        del request.session[CARD_PAYMENT_SESSION_KEY]
        messages.info(request, _("Payment cancelled. You have not been charged."))
    return redirect("checkout:checkout")


def _coupon_attempts_exceeded(request: HttpRequest) -> bool:
    """Throttle coupon guesses (default 10 per 10 minutes per client) so codes can't be brute-forced."""
    ip = client_ip(request)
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
        store_label = localized(application.coupon.vendor, "store_name") if application.coupon.vendor else _("Marketplace")
        messages.success(request, _("Coupon %(code)s applied: AED %(amount)s off %(store)s items.") % {
            "code": application.coupon.code, "amount": application.discount, "store": store_label,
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


def _may_see_full_order(request: HttpRequest, order) -> bool:
    """Full delivery details only for the browser that placed the order or its logged-in owner."""
    if order.public_reference and request.session.get("last_order_reference") == order.public_reference:
        return True
    profile = order.customer_profile
    return bool(request.user.is_authenticated and profile is not None and profile.user_id == request.user.pk)


def _render_confirmation(request: HttpRequest, order) -> HttpResponse:
    from orders.selectors import masked_delivery

    request.session["checkout_mode"] = "cart"
    full = _may_see_full_order(request, order)
    purchase_event = meta_pixel.purchase_page_event(order)
    response = render(request, "checkout/confirmation_page.html", {
        "order": order,
        "vendor_orders": order.vendor_orders.all(),
        "show_full_details": full,
        "masked": None if full else masked_delivery(order),
        "mpx_events": [purchase_event] if purchase_event else [],
    })
    response["X-Robots-Tag"] = "noindex, nofollow"
    response["Referrer-Policy"] = "same-origin"
    return response


def _confirmation_queryset():
    from orders.models import Order

    return Order.objects.placed().select_related("customer_profile__user").prefetch_related("vendor_orders__vendor", "vendor_orders__items")


@never_cache
@require_GET
def checkout_confirmation_latest_view(request: HttpRequest) -> HttpResponse:
    """Confirmation for the order this browser session just placed (no reference in the URL)."""
    reference = request.session.get("last_order_reference")
    order = _confirmation_queryset().filter(public_reference=reference).first() if reference else None
    if order is None:
        return redirect("orders:track")
    return _render_confirmation(request, order)


@never_cache
@require_GET
def checkout_confirmation_view(request: HttpRequest, reference: str) -> HttpResponse:
    """Order confirmation addressed by the unguessable tracking reference; masked unless the viewer owns the order."""
    order = get_object_or_404(_confirmation_queryset(), public_reference=reference.upper())
    return _render_confirmation(request, order)
