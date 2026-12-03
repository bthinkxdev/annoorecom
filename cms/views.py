"""HTTP views for the cms app; thin request parsing delegating to selectors/services."""

from __future__ import annotations

from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from catalog.home_selectors import get_products_by_rule
from catalog.selectors import get_products_by_category_slug
from cms.homepage_engine import build_page, resolve_lazy
from cms.selectors import get_active_homepage_sections
from cms.services import build_homepage_sections_snapshot
from core import meta_pixel
from core.seo import seo_context

DISCOVER_LIMIT = 10   # two rows of the five-up product grid


@require_GET
def discover_view(request: HttpRequest) -> HttpResponse:
    """HTMX: product grid for one 'Discover Products' tab (a root category, or all when blank)."""
    slug = request.GET.get("category", "").strip()
    if slug:
        products = get_products_by_category_slug(slug, limit=DISCOVER_LIMIT)
    else:
        products = get_products_by_rule(rule="new_arrivals", limit=DISCOVER_LIMIT)
    return render(request, "cms/partials/discover_grid.html", {"products": products})


def _can_preview(request: HttpRequest) -> bool:
    from dashboard.access import is_super_admin

    return request.GET.get("preview") == "1" and request.user.is_authenticated and is_super_admin(request.user)


@require_GET
def homepage_view(request: HttpRequest) -> HttpResponse:
    """
    The marketplace home page, assembled from the Homepage Builder's sections.

    ``?preview=1`` (Super Admin only) also shows disabled and scheduled-out sections, flagged as such.
    """
    request.session.pop("store_context", None)  # the marketplace, not a vendor storefront
    preview = _can_preview(request)
    sections = build_homepage_sections_snapshot(include_inactive=True) if preview else get_active_homepage_sections()
    if preview and request.GET.get("section", "").isdigit():
        sid = int(request.GET["section"])
        sections = [s for s in sections if s["id"] == sid]
    context = seo_context(
        request=request,
        title="Annoor — Shop many stores in one place",
        description="Discover products from many vendors and pay on delivery in the UAE.",
    )
    context["blocks"] = build_page(request, sections, preview=preview)
    context["preview"] = preview
    context["mpx_events"] = [meta_pixel.event("ViewHome", custom=True)]
    response = render(request, "cms/homepage.html", context)
    response["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response["Pragma"] = "no-cache"
    return response


@never_cache
@require_GET
def homepage_section_view(request: HttpRequest, section_id: int) -> HttpResponse:
    """HTMX: one below-the-fold section, loaded when it scrolls into view. Empty body when it has nothing to show."""
    section = next((s for s in get_active_homepage_sections() if s["id"] == section_id), None)
    if section is None:
        raise Http404("Unknown homepage section.")
    block = resolve_lazy(request, section)
    if block is None:
        return HttpResponse("")
    return render(request, "cms/partials/section_block.html", {"block": block})
