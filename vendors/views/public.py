"""Public marketplace views: stores directory and individual vendor storefronts."""

from __future__ import annotations

from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_GET

from catalog.models import Product
from vendors.models import Vendor, VendorStatus


def _get_store(slug: str) -> Vendor:
    """Active (and suspended — shown as unavailable) stores are reachable; pending/rejected are hidden."""
    vendor = Vendor.objects.filter(slug=slug, store_visible=True, status__in=[VendorStatus.ACTIVE, VendorStatus.SUSPENDED]).first()
    if vendor is None:
        raise Http404("Store not found")
    return vendor


STORES_PAGE_SIZE = 24
STORE_SORTS = {"featured": ("-is_featured", "store_name"), "name": ("store_name",)}


@require_GET
def stores_directory(request: HttpRequest) -> HttpResponse:
    """All live vendor stores: searchable, featured-first or A-Z, paginated."""
    query = request.GET.get("q", "").strip()
    sort = request.GET.get("sort", "featured")
    if sort not in STORE_SORTS:
        sort = "featured"
    stores = (
        Vendor.objects.filter(status=VendorStatus.ACTIVE, store_visible=True)
        .annotate(
            product_count=Count(
                "products",
                filter=Q(products__is_active=True, products__approval_status="approved", products__is_store_visible=True),
            )
        )
        .order_by(*STORE_SORTS[sort], "pk")
    )
    if query:
        stores = stores.filter(Q(store_name__icontains=query) | Q(store_name_ar__icontains=query) | Q(description__icontains=query) | Q(description_ar__icontains=query))
    paginator = Paginator(stores, STORES_PAGE_SIZE)
    page_obj = paginator.get_page(request.GET.get("page"))
    return render(
        request,
        "vendors/stores.html",
        {
            "stores": page_obj.object_list,
            "page_obj": page_obj,
            "page_range": [
                None if n == paginator.ELLIPSIS else n
                for n in paginator.get_elided_page_range(page_obj.number, on_each_side=1, on_ends=1)
            ],
            "total_count": paginator.count,
            "query": query,
            "sort": sort,
        },
    )


@require_GET
def store_home(request: HttpRequest, slug: str, collection_slug: str | None = None) -> HttpResponse:
    """A vendor's own storefront (its products, search, filters) with a way back to the marketplace."""
    from catalog.views import plp_view

    store = _get_store(slug)
    if store.status == VendorStatus.SUSPENDED:
        return render(request, "vendors/store_unavailable.html", {"store": store}, status=200)
    request.session["store_context"] = store.pk  # orders placed from here are "storefront" orders
    collection = None
    if collection_slug:
        collection = get_object_or_404(store.collections, slug=collection_slug, is_active=True)
    return plp_view(request, store=store, collection=collection)


@require_GET
def store_product(request: HttpRequest, slug: str, product_slug: str) -> HttpResponse:
    """Product page inside a storefront (keeps the store navigation and Back-to-Marketplace link)."""
    from catalog.views import pdp_view

    store = _get_store(slug)
    if store.status == VendorStatus.SUSPENDED:
        return render(request, "vendors/store_unavailable.html", {"store": store}, status=200)
    request.session["store_context"] = store.pk
    return pdp_view(request, slug=product_slug, store=store)
