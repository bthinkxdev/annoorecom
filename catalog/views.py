"""HTTP views for the catalog app; thin request parsing delegating to selectors/services."""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation

from django.http import Http404, HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render
from django.utils.translation import gettext as _
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_GET, require_POST
from django.contrib.auth.decorators import login_required
from django.contrib import messages

from cart.forms import MAX_LINE_QUANTITY
from catalog.models import Product
from catalog.forms import ReviewSubmissionForm

from catalog.selectors import (
    build_rating_breakdown,
    get_category_by_slug,
    get_plp_facets,
    get_plp_filter_options,
    get_plp_products,
    get_product_detail,
    get_recently_viewed,
    get_related_products,
    get_search_suggestions,
    get_variant_price,
    record_product_view,
)
from core import meta_pixel
from core.i18n import localized
from core.net import safe_back
from core.throttle import throttle
from core.seo import build_plp_canonical_url, build_product_json_ld, resolve_meta_title, seo_context


PLP_SORTS = ("popular", "newest", "price_asc", "price_desc", "rating", "name")
PLP_MIN_RATINGS = (2, 3, 4)


def _to_int(value: str | None) -> int | None:
    """Positive int from a query-string value, or None for anything malformed."""
    try:
        number = int(value or "")
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _to_price(value: str | None) -> Decimal | None:
    """Non-negative finite decimal from a query-string value, or None."""
    try:
        number = Decimal((value or "").strip())
    except (InvalidOperation, ValueError):
        return None
    return number if number.is_finite() and number >= 0 else None


def _parse_plp_filters(request: HttpRequest) -> dict:
    """Parse shareable PLP filter query params into a selector filter dict; malformed values are ignored."""
    filters: dict = {}
    category_id = _to_int(request.GET.get("category"))
    subcategory_id = _to_int(request.GET.get("subcategory"))
    if subcategory_id:
        filters["category_id"] = subcategory_id
        filters["subcategory_id"] = subcategory_id
        if category_id:
            filters["parent_category_id"] = category_id
    elif category_id:
        filters["category_id"] = category_id

    if brand_ids := [b for b in (_to_int(v) for v in request.GET.getlist("brand")) if b]:
        filters["brand_ids"] = brand_ids
    if color := request.GET.get("color", "").strip():
        filters["color"] = color[:50]
    if search := request.GET.get("q", "").strip():
        filters["q"] = search[:80]
    for flag, param in (
        ("featured", "featured"),
        ("bestseller", "bestseller"),
        ("new_arrival", "new_arrival"),
        ("deals", "deals"),
        ("in_stock", "in_stock"),
    ):
        if request.GET.get(param) == "1":
            filters[flag] = True
    min_price = _to_price(request.GET.get("min_price"))
    max_price = _to_price(request.GET.get("max_price"))
    if min_price is not None and max_price is not None and min_price > max_price:
        min_price, max_price = max_price, min_price
    if min_price is not None:
        filters["min_price"] = min_price
    if max_price is not None:
        filters["max_price"] = max_price
    if (min_rating := _to_int(request.GET.get("min_rating"))) in PLP_MIN_RATINGS:
        filters["min_rating"] = min_rating
    return filters


def _active_filter_chips(*, filters: dict, brand_options: list[dict]) -> list[dict]:
    """
    Removable chips for the applied filters. ``name`` is the space-separated form field(s) the
    chip clears and ``value`` the single option to untick (empty for plain inputs).
    """
    chips: list[dict] = []
    brand_names = {b["pk"]: b["name"] for b in brand_options}
    for brand_id in filters.get("brand_ids", []):
        if brand_id in brand_names:
            chips.append({"label": brand_names[brand_id], "name": "brand", "value": brand_id})
    if filters.get("color"):
        chips.append({"label": filters["color"], "name": "color", "value": ""})
    min_price, max_price = filters.get("min_price"), filters.get("max_price")
    if min_price is not None and max_price is not None:
        price_label = _("AED %(min)s to %(max)s") % {"min": min_price, "max": max_price}
    elif min_price is not None:
        price_label = _("From AED %(min)s") % {"min": min_price}
    elif max_price is not None:
        price_label = _("Up to AED %(max)s") % {"max": max_price}
    else:
        price_label = ""
    if price_label:
        chips.append({"label": price_label, "name": "min_price max_price", "value": ""})
    if filters.get("min_rating"):
        chips.append({"label": _("%(n)s stars & up") % {"n": filters["min_rating"]}, "name": "min_rating", "value": ""})
    for key, label in (
        ("in_stock", _("In stock")),
        ("deals", _("Deals")),
        ("featured", _("Featured")),
        ("bestseller", _("Bestsellers")),
        ("new_arrival", _("New arrivals")),
    ):
        if filters.get(key):
            chips.append({"label": label, "name": key, "value": "1"})
    if filters.get("q"):
        chips.append({"label": _("Search: %(q)s") % {"q": filters["q"]}, "name": "q", "value": ""})
    return chips


def _clean_push_url(request: HttpRequest) -> str:
    """Request URL without empty query params (an untouched form sends ``min_price=&...``)."""
    params = request.GET.copy()
    for key in [k for k in params if not any(params.getlist(k))]:
        del params[key]
    query = params.urlencode()
    return f"{request.path}?{query}" if query else request.path


def _plp_pixel_events(*, request: HttpRequest, plp_data: dict, active_cat) -> list[dict]:
    """ViewCategory for a listing; Search when the header search box sent ``?q=``."""
    products = plp_data["results"]
    prices = plp_data["display_prices"]
    content_ids = [meta_pixel.content_id(p) for p in products]
    base = {
        "content_type": "product",
        "content_ids": content_ids,
        "currency": meta_pixel.currency_code(),
        "num_results": plp_data["total_count"],
    }
    events = []
    query = request.GET.get("q", "").strip()
    if query:
        events.append(meta_pixel.event("Search", {**base, "search_string": query[:100]}))
    category_params = {
        **base,
        "content_category": active_cat.name if active_cat else "All products",
        "category_id": active_cat.pk if active_cat else "",
        "value": float(sum(prices.get(p.pk, 0) for p in products)),
    }
    events.append(meta_pixel.event("ViewCategory", category_params, custom=True))
    return events


@require_GET
def plp_view(request: HttpRequest, category_slug: str | None = None, store=None, collection=None) -> HttpResponse:
    """
    Product listing page with HTMX partial support for the product grid.

    With ``store`` (a Vendor) it lists only that vendor's storefront products; otherwise it
    lists the central marketplace catalogue.
    """
    if store is None:
        request.session.pop("store_context", None)  # back on the central marketplace
    filters = _parse_plp_filters(request)
    if store is not None:
        # storefronts are organised by the vendor's own collections, never by marketplace categories
        for key in ("category_id", "subcategory_id", "parent_category_id", "brand_ids"):
            filters.pop(key, None)
        category_slug = None
        if collection is not None:
            filters["collection_id"] = collection.pk
    category = None
    if category_slug:
        category = get_category_by_slug(slug=category_slug)
        if category is None:
            raise Http404("Category not found")

        if not filters.get("subcategory_id"):
            filters["category_id"] = category.pk

    resolved_cat = category
    if not resolved_cat and (cat_id := filters.get("category_id")):
        from catalog.models import Category

        resolved_cat = Category.objects.filter(pk=cat_id, is_active=True).first()

    subcategories = []
    if resolved_cat:
        if resolved_cat.parent_id:
            subcategories = list(resolved_cat.parent.children.filter(is_active=True))
            filters["subcategory_id"] = resolved_cat.pk
            filters["parent_category_id"] = resolved_cat.parent_id
        else:
            subcategories = list(resolved_cat.children.filter(is_active=True))
            filters["parent_category_id"] = resolved_cat.pk

    default_sort = "popular" if resolved_cat else "newest"
    sort = request.GET.get("sort", default_sort)
    if sort not in PLP_SORTS:
        sort = default_sort
    page = _to_int(request.GET.get("page")) or 1
    plp_data = get_plp_products(filters=filters, sort=sort, page=page, user=request.user, store=store)
    facets = get_plp_facets(filters=filters, store=store)
    filter_options = get_plp_filter_options()

    active_cat = resolved_cat if resolved_cat else None
    title = (
        resolve_meta_title(obj=active_cat, fallback=_("Shop All | Annoor"))
        if active_cat
        else _("Shop All | Annoor")
    )
    if active_cat:
        description = localized(active_cat, "description").strip()[:160] or _(
            "Browse %(name)s — products from many vendors."
        ) % {"name": localized(active_cat, "name")}
    else:
        description = _("Browse Annoor — Shop many stores in one place.")

    context = seo_context(
        request=request,
        obj=active_cat,
        title=f"{title} | Annoor",
        description=description,
        canonical_url=build_plp_canonical_url(request=request, category_slug=category_slug),
    )
    active_filters = _active_filter_chips(filters=filters, brand_options=facets["brands"])
    context.update(
        {
            "plp": plp_data,
            "active_filters": active_filters,
            "filters": filters,
            "sort": sort,
            "view": "list" if request.GET.get("view") == "list" else "grid",
            "categories": filter_options["categories"],
            "brand_options": facets["brands"],
            "color_options": facets["colors"],
            "subcategories": subcategories,
            "active_category": active_cat,
            "store": store,
            "collection": collection,
        }
    )
    if store is not None:
        context["collections"] = list(store.collections.filter(is_active=True))

    #the HTMX grid partial (filters / pagination) is not a new page view
    is_grid_partial = request.headers.get("HX-Request") and not request.headers.get("HX-History-Restore-Request")
    if not is_grid_partial:
        context["mpx_events"] = _plp_pixel_events(
            request=request, plp_data=plp_data, active_cat=active_cat
        )

    if request.headers.get("HX-Request") and not request.headers.get("HX-History-Restore-Request"):
        context["is_partial"] = True
        response = render(request, "catalog/partials/product_grid.html", context)
        response["HX-Push-Url"] = _clean_push_url(request)
    else:
        response = render(request, "vendors/store/plp.html" if store is not None else "catalog/plp.html", context)
    response["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response["Pragma"] = "no-cache"
    return response


def _viewer_key(request: HttpRequest) -> str:
    """Stable key for the recently-viewed list: the account, else an EXISTING session. Browsing never creates a session."""
    if request.user.is_authenticated:
        return f"user-{request.user.pk}"
    if not request.session.session_key:
        return ""
    return f"session-{request.session.session_key}"


@require_GET
def pdp_view(request: HttpRequest, slug: str, store=None) -> HttpResponse:
    """Product detail page with gallery, variants, reviews, and delivery estimate."""
    product = get_product_detail(slug=slug)
    if product is None:
        if Product.objects.filter(slug=slug).exists():
            messages.warning(request, "This product is currently unavailable.")
            return redirect(safe_back(request))
        raise Http404("Product not found")
    if store is not None and product.vendor_id != store.pk:
        raise Http404("Product not found in this store")

    viewer_key = _viewer_key(request)
    recently_viewed = []
    if viewer_key:
        recently_viewed = [p for p in get_recently_viewed(viewer_key=viewer_key) if p.pk != product.pk][:8]
        record_product_view(viewer_key=viewer_key, product_id=product.pk)

    from core.services import get_site_settings

    site_settings = get_site_settings()

    from cart.models import CartItem
    from cart.selectors import get_cart_for_request

    cart = get_cart_for_request(request=request)
    variant_id = request.GET.get("variant_id")
    target_variant = None
    if variant_id and variant_id.isdigit():
        target_variant = product.variants.filter(pk=int(variant_id)).first()
    else:
        target_variant = product.display_variant

    cart_item = None
    if cart:
        if target_variant:
            cart_item = CartItem.objects.filter(cart=cart, product=product, variant=target_variant).first()
        else:
            cart_item = CartItem.objects.filter(cart=cart, product=product, variant__isnull=True).first()
    is_in_cart = cart_item is not None

    quantity = cart_item.quantity if cart_item else 1
    price_data = get_variant_price(product_id=product.pk, variant_id=target_variant.pk if target_variant else None, user=request.user, quantity=quantity)

    reviews = getattr(product, "approved_reviews", [])
    rating_breakdown = build_rating_breakdown(reviews)
    review_count = rating_breakdown["count"]
    average_rating = rating_breakdown["average"]

    product.review_count = review_count
    product.average_rating = average_rating

    related_products = get_related_products(product=product, user=request.user)
    if store is not None:  # a storefront never advertises other vendors' products
        recently_viewed = [p for p in recently_viewed if p.vendor_id == store.pk]
        related_products = [p for p in related_products if p.vendor_id == store.pk]

    from cart.selectors import get_wishlist_product_ids

    is_in_wishlist = product.pk in get_wishlist_product_ids(request=request)    #read-only: no wishlist row per visitor


    has_delivered_order = False
    if request.user.is_authenticated and hasattr(request.user, "customer_profile"):
        from orders.models import OrderItem, OrderStatus
        has_delivered_order = OrderItem.objects.filter(
            product=product,
            order__customer_profile=request.user.customer_profile,
            order__order_status=OrderStatus.DELIVERED
        ).exists()

    context = seo_context(
        request=request,
        obj=product,
        title=f"{localized(product, 'name')} | Annoor",
        description=_("%(name)s — buy online from Annoor.") % {"name": localized(product, "name")},
    )
    context["mpx_events"] = [
        meta_pixel.event(
            "ViewContent",
            meta_pixel.product_params(
                product, price=price_data["price"], variant=target_variant
            ),
        )
    ]
    context.update(
        {
            "product": product,
            "store": store,
            "base_template": "vendors/store/base.html" if store is not None else "base.html",
            "vendor": product.vendor,
            "price_data": price_data,
            "site_settings": site_settings,
            "rating_breakdown": rating_breakdown,
            "recently_viewed": recently_viewed,

            "whatsapp_number": site_settings.whatsapp_number,
            "is_in_cart": is_in_cart,
            "cart_item": cart_item,
            "selected_variant_id": target_variant.pk if target_variant else "",
            "target_variant": target_variant,
            "is_in_wishlist": is_in_wishlist,
            "related_products": related_products,
            "has_delivered_order": has_delivered_order,
            "product_json_ld": json.dumps(
                build_product_json_ld(
                    product=product,
                    price=price_data["price"],
                    request=request,
                    average_rating=average_rating,
                    review_count=review_count,
                )
            ),
        }
    )
    response = render(request, "catalog/pdp.html", context)
    response["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response["Pragma"] = "no-cache"
    return response


@require_GET
def search_suggestions_view(request: HttpRequest) -> HttpResponse:
    """HTMX live search suggestions partial."""
    query = request.GET.get("q", "").strip()
    if len(query) < 2:
        response = render(
            request,
            "catalog/partials/search_suggestions.html",
            {
                "products": [],
                "brands": [],
                "categories": [],
                "equipment_types": [],
                "stores": [],
                "query": "",
            },
        )
        response.content = response.content.strip()
        return response
    suggestions = get_search_suggestions(query=query)
    context = {
        "products": suggestions.get("products", []),
        "brands": suggestions.get("brands", []),
        "categories": suggestions.get("categories", []),
        "equipment_types": suggestions.get("equipment_types", []),
        "stores": suggestions.get("stores", []),
        "query": query,
    }
    response = render(
        request,
        "catalog/partials/search_suggestions.html",
        context,
    )
    response.content = response.content.strip()
    return response


@require_GET
def variant_price_view(request: HttpRequest, product_id: int) -> JsonResponse:
    """JSON endpoint for variant price updates on PDP."""
    variant_id = request.GET.get("variant_id")
    quantity = _to_int(request.GET.get("quantity", "1"))
    if quantity is None or not 1 <= quantity <= MAX_LINE_QUANTITY:
        quantity = 1
    parsed_variant = None
    if variant_id:
        parsed_variant = _to_int(variant_id)
        if parsed_variant is None or parsed_variant < 1:
            return JsonResponse({"error": "Invalid variant."}, status=400)
    try:
        data = get_variant_price(product_id=product_id, variant_id=parsed_variant, user=request.user, quantity=quantity)
    except Product.DoesNotExist:
        raise Http404("Product not found")
    
    from cart.models import CartItem
    from cart.selectors import get_cart_for_request
    
    cart = get_cart_for_request(request=request)
    cart_item = None
    if cart:
        if parsed_variant:
            cart_item = CartItem.objects.filter(cart=cart, product_id=product_id, variant_id=parsed_variant).first()
        else:
            cart_item = CartItem.objects.filter(cart=cart, product_id=product_id, variant__isnull=True).first()
    data["is_in_cart"] = cart_item is not None

    from core.selectors import get_currency_by_code, get_default_currency
    from core.templatetags.storefront_tags import money_label

    session_currency = request.session.get("storefront_currency", "")
    display_currency = (
        get_currency_by_code(code=session_currency) if session_currency else get_default_currency()
    )
    if "price" in data:
        data["formatted_price"] = money_label(data["price"], display_currency)
    if data.get("mrp"):
        data["formatted_mrp"] = money_label(data["mrp"], display_currency)
    if data.get("original_price"):
        data["formatted_original_price"] = money_label(data["original_price"], display_currency)

    return JsonResponse(data)



@login_required
@require_POST
@throttle("review-submit", limit=5, window=3600, subject=lambda request: str(request.user.pk))
def submit_review_view(request, product_id: int):
    """Handle product review submission from the customer order details page."""
    from catalog.forms import ReviewSubmissionForm
    from catalog.services import ReviewNotAllowed, submit_review

    back = safe_back(request)
    product = get_object_or_404(Product.objects.publicly_visible().select_related("vendor"), pk=product_id)
    form = ReviewSubmissionForm(request.POST)

    if not hasattr(request.user, "customer_profile"):
        messages.error(request, "Only customers can submit reviews.")
        return redirect(back)

    if not form.is_valid():
        messages.error(request, "There was an error with your review submission. Please check your inputs.")
        return redirect(back)
    try:
        submit_review(
            product=product,
            customer=request.user.customer_profile,
            rating=form.cleaned_data["rating"],
            title=form.cleaned_data["title"],
            body=form.cleaned_data["body"],
        )
    except ReviewNotAllowed as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "Thank you for your valuable review!")
    return redirect(back)
