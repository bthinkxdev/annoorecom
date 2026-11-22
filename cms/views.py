"""HTTP views for the cms app; thin request parsing delegating to selectors/services."""

from __future__ import annotations

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET

from catalog.selectors import get_category_tree, get_homepage_product_rails, get_products_by_category_slug
from cms.models import HomepageSectionType
from cms.selectors import get_active_homepage_sections, get_hero_slides
from cms.services import get_section_render_context
from core import meta_pixel
from core.seo import seo_context


#homepage blocks built into the marketplace layout (they replace the matching CMS section types)
NATIVE_SECTIONS = frozenset(
    {"hero_slider", "shop_by_category", "new_arrivals", "featured_products", "best_sellers", "category_products", "featured_brands"}
)


@require_GET
def discover_view(request: HttpRequest) -> HttpResponse:
    """HTMX: product grid for one 'Discover Products' tab (a root category, or all when blank)."""
    slug = request.GET.get("category", "").strip()
    if slug:
        products = get_products_by_category_slug(slug, limit=8)
    else:
        rails = get_homepage_product_rails()
        products = (rails["new_arrivals"] or rails["featured"])[:8]
    return render(request, "cms/partials/discover_grid.html", {"products": products})


@require_GET
def homepage_view(request: HttpRequest) -> HttpResponse:
    """Render the CMS-driven homepage (marketplace home) with the featured vendor stores."""
    request.session.pop("store_context", None)  # the marketplace, not a vendor storefront
    from vendors.models import Vendor, VendorStatus

    featured_stores = list(
        Vendor.objects.filter(status=VendorStatus.ACTIVE, store_visible=True).order_by("-is_featured", "-created_at")[:8]
    )
    sections = get_active_homepage_sections()
    product_rails = get_homepage_product_rails()
    #the marketplace layout renders these natively; every other CMS section (reviews, newsletter, banners...) still follows the admin's order
    #(and skip stored rows of retired section types, which no longer have a partial to render)
    sections = [
        s for s in sections if s["section_type"] not in NATIVE_SECTIONS and s["section_type"] in HomepageSectionType.values
    ]
    section_contexts = [
        {
            "section_type": section["section_type"],
            "partial": f"cms/sections/{section['section_type']}.html",
            "context": get_section_render_context(section=section, product_rails=product_rails),
        }
        for section in sections
    ]
    context = seo_context(
        request=request,
        title="Annoor — Shop many stores in one place",
        description="Discover products from many vendors and pay on delivery in the UAE.",
    )
    context["section_contexts"] = section_contexts
    context["featured_stores"] = featured_stores
    context["hero_slides"] = get_hero_slides()
    context["promo_categories"] = get_category_tree()[:3]
    context["deals"] = product_rails["deals"][:6]
    context["discover_products"] = (product_rails["new_arrivals"] or product_rails["featured"])[:8]
    context["discover_tabs"] = get_category_tree()[:5]
    context["mpx_events"] = [meta_pixel.event("ViewHome", custom=True)]
    response = render(request, "cms/homepage.html", context)
    response["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response["Pragma"] = "no-cache"
    return response
