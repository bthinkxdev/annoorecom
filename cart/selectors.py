"""Read-only query functions for the cart app; views must not call the ORM directly."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Optional

from django.db.models import Prefetch, Q, Sum
from django.http import HttpRequest

from cart.models import Cart, CartItem
from catalog.models import ProductImage

_CART_CACHE_ATTR = "_annoor_resolved_cart"


def get_cart_for_request(*, request: HttpRequest) -> Optional[Cart]:
    """
    Resolve the persistent cart for the current request (guest or authenticated).

    Query guarantee: at most 1 SELECT on cart_cart per request (request-scoped cache). Creates nothing.
    """
    if hasattr(request, _CART_CACHE_ATTR):
        return getattr(request, _CART_CACHE_ATTR)

    #read-only: never create a session here (bots, cookie-less clients and badge polls must not cost a row)
    session_key = request.session.session_key

    cart = None
    if request.user.is_authenticated and hasattr(request.user, "customer_profile"):
        cart = (
            Cart.objects.filter(customer_profile=request.user.customer_profile)
            .select_related("currency")
            .first()
        )

    if cart is None:
        guest_cart_id = request.session.get("guest_cart_id")
        if guest_cart_id:
            cart = (
                Cart.objects.filter(pk=guest_cart_id)
                .select_related("currency")
                .first()
            )

    if cart is None and session_key:
        cart = (
            Cart.objects.filter(session_key=session_key)
            .select_related("currency")
            .first()
        )

    setattr(request, _CART_CACHE_ATTR, cart)
    return cart


@dataclass
class CartSummaryLine:
    """Hydrated cart line for templates and checkout."""

    item: CartItem
    product: Any
    variant: Any
    quantity: int
    unit_price_at_add: Decimal
    line_subtotal: Decimal
    max_stock: int = 0
    is_out_of_stock: bool = False
    exceeds_stock: bool = False
    is_unavailable: bool = False      # vendor suspended / product unpublished
    is_price_changed: bool = False
    quote_line: Any = None            # checkout.pricing.QuoteLine (net / VAT / gross)


@dataclass
class CartSummary:
    """Computed cart totals — single selector call, no N+1."""

    cart: Cart
    lines: list[CartSummaryLine] = field(default_factory=list)
    subtotal: Decimal = Decimal("0.00")
    delivery_charge: Decimal = Decimal("0.00")   # delivery excluding VAT, all vendors
    vat_total: Decimal = Decimal("0.00")
    grand_total: Decimal = Decimal("0.00")
    quote: Any = None                              # checkout.pricing.CartQuote (per-vendor breakdown, after any coupon)
    quote_before_coupon: Any = None                # the same quote without the coupon (what coupon rules are checked against)
    item_count: int = 0
    has_stock_issues: bool = False
    has_out_of_stock_items: bool = False
    has_exceeds_stock_items: bool = False
    coupon: Any = None                             # coupons.services.CouponApplication when a valid code is applied
    coupon_error: str = ""                         # why the applied code no longer works (shown to the customer)
    discount_total: Decimal = Decimal("0.00")      # vendor-funded coupon discount, VAT included
    has_active_coupons: bool = False

    @property
    def vendor_groups(self) -> list[dict[str, Any]]:
        """Cart lines grouped per vendor (same order as the quote) for the vendor-wise cart view."""
        by_vendor: dict[int, list[CartSummaryLine]] = {}
        for line in self.lines:
            by_vendor.setdefault(line.product.vendor_id, []).append(line)
        return [
            {"vendor": vq.vendor, "quote": vq, "lines": by_vendor.get(vq.vendor.pk, [])}
            for vq in (self.quote.vendors if self.quote else [])
        ]


def get_cart_by_id(*, cart_id: int) -> Optional[Cart]:
    """
    Return a cart by primary key.

    Query guarantee: exactly 1 SELECT on cart_cart.
    """
    return Cart.objects.filter(pk=cart_id).select_related("currency").first()


def get_cart_item_count(*, cart: Cart | None) -> int:
    """
    Return total item quantity for a cart without hydrating line items.

    Query guarantee: exactly 1 aggregate SELECT on cart_cartitem (0 rows → 0).
    """
    if cart is None:
        return 0
    total = CartItem.objects.filter(cart=cart).aggregate(total=Sum("quantity"))["total"]
    return int(total or 0)


def get_cart_count(*, request: HttpRequest) -> int:
    """
    Return total item quantity in the persistent cart.

    Query guarantee: 0–1 SELECT (cart lookup) + 0–1 aggregate on cart items.
    """
    cart = get_cart_for_request(request=request)
    return get_cart_item_count(cart=cart)


def get_cart_product_ids(*, request: HttpRequest = None, cart=None) -> set[int]:
    """Return a set of product IDs currently in the cart where all purchasable variants are added."""
    if not cart and request:
        cart = get_cart_for_request(request=request)
    if not cart:
        return set()
    items = list(CartItem.objects.filter(cart=cart).values_list("product_id", "variant_id"))
    if not items:
        return set()
    candidate_ids = {pid for pid, _ in items}
    from catalog.models import ProductVariant
    variant_map = {}
    for pid, vid in ProductVariant.objects.filter(product_id__in=candidate_ids, stock_quantity__gt=0).values_list("product_id", "id"):
        variant_map.setdefault(pid, set()).add(vid)
    cart_variant_map = {}
    for pid, vid in items:
        if vid:
            cart_variant_map.setdefault(pid, set()).add(vid)
    fully_in_cart = set()
    for pid in candidate_ids:
        if pid in variant_map and variant_map[pid]:
            if variant_map[pid].issubset(cart_variant_map.get(pid, set())):
                fully_in_cart.add(pid)
        else:
            fully_in_cart.add(pid)
    return fully_in_cart


def get_cart_item_keys(*, request: HttpRequest) -> set[str]:
    """Return a set of composite item keys ('pid_vid' or 'pid') currently in the cart."""
    cart = get_cart_for_request(request=request)
    if not cart:
        return set()
    return {f"{pid}_{vid}" if vid else f"{pid}" for pid, vid in CartItem.objects.filter(cart=cart).values_list("product_id", "variant_id")}


def _wishlist_items_qs(*, request: HttpRequest):
    """Shared queryset for the current request's wishlist items."""
    from accounts.models import WishlistItem

    if request.user.is_authenticated and hasattr(request.user, "customer_profile"):
        return WishlistItem.objects.filter(
            wishlist__customer_profile=request.user.customer_profile
        )
    guest_id = request.session.get("guest_wishlist_id")
    if guest_id:
        return WishlistItem.objects.filter(wishlist_id=guest_id)
    if not request.session.session_key:
        return WishlistItem.objects.none()
    return WishlistItem.objects.filter(wishlist__session_key=request.session.session_key)


def get_wishlist_count(*, request: HttpRequest) -> int:
    """Return wishlist item count from the persistent Wishlist model."""
    return _wishlist_items_qs(request=request).count()


def get_wishlist_product_ids(*, request: HttpRequest) -> set[int]:
    """Return product IDs currently on the request wishlist."""
    return set(_wishlist_items_qs(request=request).values_list("product_id", flat=True))


def get_cart_summary(*, cart: Cart) -> CartSummary:
    """
    Return a fully computed cart summary for drawer, checkout, and payment.

    Query guarantee: one cart-items SELECT (with product, category, brand, vendor, variant and the
    primary image prefetched) plus the site-settings lookup; a coupon, if applied, adds its own
    lookups inside ``coupons.services.evaluate_coupon``.
    """
    items = list(
        CartItem.objects.filter(cart=cart)
        .select_related(
            "product",
            "product__category",
            "product__brand",
            "product__vendor",
            "variant",
        )
        .prefetch_related(
            Prefetch(
                "product__images",
                queryset=ProductImage.objects.filter(is_primary=True).order_by("display_order"),
                to_attr="primary_images",
            ),
        )
        .order_by("id")
    )

    lines: list[CartSummaryLine] = []
    subtotal = Decimal("0.00")
    item_count = 0
    has_stock_issues = False
    has_out_of_stock_items = False
    has_exceeds_stock_items = False

    from cart.services import _resolve_unit_price

    for item in items:
        try:
            unit_price = _resolve_unit_price(
                product=item.product,
                variant=item.variant,
                user=cart.customer_profile.user if hasattr(cart, "customer_profile") and cart.customer_profile else None,
                quantity=item.quantity,
            )
        except Exception:
            unit_price = item.unit_price_at_add

        line_subtotal = unit_price * item.quantity
        subtotal += line_subtotal
        item_count += item.quantity
        max_stock = item.variant.stock_quantity if item.variant else item.product.stock_quantity
        if max_stock is None:
            max_stock = 0
        vendor = item.product.vendor
        unavailable = not (
            item.product.is_active
            and item.product.approval_status == "approved"
            and vendor.is_selling
        )
        is_out = unavailable or not item.product.is_in_stock or max_stock <= 0
        exceeds = not is_out and item.quantity > max_stock
        if is_out:
            has_out_of_stock_items = True
        if exceeds:
            has_exceeds_stock_items = True
        if is_out or exceeds:
            has_stock_issues = True

        lines.append(
            CartSummaryLine(
                item=item,
                product=item.product,
                variant=item.variant,
                quantity=item.quantity,
                unit_price_at_add=unit_price,
                line_subtotal=line_subtotal,
                max_stock=max_stock,
                is_out_of_stock=is_out,
                exceeds_stock=exceeds,
                is_unavailable=unavailable,
                is_price_changed=unit_price != item.unit_price_at_add,
            )
        )

    from checkout.pricing import build_quote
    from core.services import get_site_settings

    entries = [(l.item, l.product, l.variant, l.quantity, l.unit_price_at_add) for l in lines]
    vat_rate = get_site_settings().vat_rate_percent
    quote = base_quote = build_quote(entries=entries, vat_rate_percent=vat_rate)

    coupon_application, coupon_error = None, ""
    if cart.coupon_code and lines:
        from coupons.services import CouponError, customer_key, evaluate_coupon

        try:
            coupon_application = evaluate_coupon(
                code=cart.coupon_code, quote=base_quote, key=customer_key(profile_id=cart.customer_profile_id)
            )
            if coupon_application.coupon.vendor_id:
                quote = build_quote(
                    entries=entries,
                    vat_rate_percent=vat_rate,
                    discounts={coupon_application.coupon.vendor_id: (coupon_application.coupon, coupon_application.discount)},
                )
            else:
                quote = build_quote(
                    entries=entries,
                    vat_rate_percent=vat_rate,
                    platform_discount=coupon_application.discount,
                )
        except CouponError as exc:
            coupon_error = str(exc)
    quote_lines = {id(q.source): q for q in quote.lines}
    for line in lines:
        line.quote_line = quote_lines.get(id(line.item))

    from coupons.models import Coupon
    has_active_coupons = Coupon.objects.filter(
        Q(vendor__isnull=True) | Q(vendor_id__in=[vq.vendor.pk for vq in quote.vendors]),
        is_active=True,
    ).exists()

    #totals come from the per-vendor quote
    return CartSummary(
        cart=cart,
        lines=lines,
        subtotal=quote.items_net,
        delivery_charge=quote.delivery_net,
        vat_total=quote.vat_total,
        grand_total=quote.total,
        quote=quote,
        quote_before_coupon=base_quote,
        coupon=coupon_application,
        coupon_error=coupon_error,
        discount_total=quote.discount_total,
        has_active_coupons=has_active_coupons,
        item_count=item_count,
        has_stock_issues=has_stock_issues,
        has_out_of_stock_items=has_out_of_stock_items,
        has_exceeds_stock_items=has_exceeds_stock_items,
    )
