"""Homepage Builder: order, enable, schedule and configure the sections of the marketplace homepage.

Every state change is POST-only, audited (category "cms") and goes through the model so the
signal-based homepage cache refresh in ``cms.signals`` runs. Which controls a section offers comes
from ``cms.homepage_registry``.
"""

from __future__ import annotations

from django.contrib import messages
from django.db import transaction
from django.db.models import Max, Q
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from catalog.models import Product
from cms.homepage_registry import GROUPS, PRODUCT_RULES, grouped_specs, spec_for
from cms.models import HomepageSection
from cms.services import refresh_homepage_cache
from core import audit
from dashboard import forms
from dashboard.access import dashboard_required

NAV = "homepage"
LIST_URL = "dashboard:homepagesection-list"
ORDER_STEP = 10
PRODUCT_SEARCH_LIMIT = 20


def _status(section: HomepageSection, now) -> tuple[str, str]:
    """(code, label) for the badge: live, disabled, scheduled or ended."""
    if not section.is_active:
        return "disabled", "Disabled"
    if section.starts_at and section.starts_at > now:
        return "scheduled", "Scheduled"
    if section.ends_at and section.ends_at < now:
        return "ended", "Ended"
    return "live", "Live"


def _summary(section: HomepageSection, spec) -> list[str]:
    """Short facts about how the section picks and shows its content."""
    if spec is None:
        return []
    supports = spec.supports
    parts = []
    if "limit" in supports:
        parts.append(f"{section.item_limit or spec.default_limit} items")
    if "layout" in supports:
        parts.append(section.get_layout_display())
    if "products" in supports:
        picked = len(section.products.all())
        if picked:
            parts.append(f"{picked} hand-picked product{'s' if picked != 1 else ''}")
        elif "rule" in supports:
            rule = section.rule if section.rule in spec.rules else spec.default_rule
            parts.append(PRODUCT_RULES.get(rule, rule).split(" (")[0])
    if "categories" in supports and (count := len(section.categories.all())):
        parts.append(f"{count} {'category' if count == 1 else 'categories'}")
    if "vendors" in supports and (count := len(section.vendors.all())):
        parts.append(f"{count} {'store' if count == 1 else 'stores'}")
    return parts


def _snapshot(section: HomepageSection) -> dict:
    """The editable state of a section, for the audit trail."""
    if not section.pk:
        return {}
    return {
        "title": section.title,
        "subtitle": section.subtitle,
        "is_active": section.is_active,
        "layout": section.layout,
        "item_limit": section.item_limit,
        "view_all_url": section.view_all_url,
        "rule": section.rule,
        "dedupe": section.dedupe,
        "starts_at": section.starts_at.isoformat() if section.starts_at else None,
        "ends_at": section.ends_at.isoformat() if section.ends_at else None,
        "desktop_banner": section.desktop_banner.name or "",
        "mobile_banner": section.mobile_banner.name or "",
        "categories": sorted(section.categories.values_list("pk", flat=True)),
        "vendors": sorted(section.vendors.values_list("pk", flat=True)),
        "products": sorted(section.products.values_list("pk", flat=True)),
        "cards": (section.config or {}).get("cards", []),
    }


def _diff(before: dict, after: dict) -> dict:
    return {k: {"from": before.get(k), "to": v} for k, v in after.items() if before.get(k) != v}


@dashboard_required
@require_http_methods(["GET"])
def builder(request: HttpRequest) -> HttpResponse:
    now = timezone.now()
    sections = HomepageSection.objects.prefetch_related("categories", "vendors", "products").order_by("display_order", "id")
    group_labels = dict(GROUPS)
    rows = []
    for section in sections:
        spec = spec_for(section.section_type)
        code, label = _status(section, now)
        rows.append({
            "section": section,
            "spec": spec,
            "label": spec.label if spec else section.get_section_type_display(),
            "group": group_labels.get(spec.group, "") if spec else "",
            "status": code,
            "status_label": label,
            "summary": _summary(section, spec),
        })
    return render(request, "dashboard/homepage/builder.html", {
        "nav_section": NAV, "page_title": "Homepage builder", "rows": rows, "groups": grouped_specs(),
    })


@dashboard_required
@require_http_methods(["GET", "POST"])
def section_form(request: HttpRequest, pk: int | None = None) -> HttpResponse:
    """Create (``?type=<section type>``) or edit one section."""
    if pk is not None:
        section = get_object_or_404(HomepageSection, pk=pk)
        spec = spec_for(section.section_type)
        if spec is None:
            messages.error(request, "This section type is no longer supported. You can delete it.")
            return redirect(LIST_URL)
    else:
        spec = spec_for(request.GET.get("type", ""))
        if spec is None:
            messages.error(request, "Choose a section type to add.")
            return redirect(LIST_URL)
        section = HomepageSection(section_type=spec.type)

    before = _snapshot(section)
    form = forms.HomepageSectionForm(request.POST or None, request.FILES or None, instance=section, spec=spec)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            created = section.pk is None
            if created:
                section.display_order = (HomepageSection.objects.aggregate(top=Max("display_order"))["top"] or 0) + ORDER_STEP
            saved = form.save()
        after = _snapshot(saved)
        if created:
            audit.record(category="cms", action="homepage_section.created", obj=saved, actor=request.user,
                         changes={"section_type": saved.section_type, **after})
            messages.success(request, f"'{spec.label}' added to the homepage.")
        else:
            audit.record(category="cms", action="homepage_section.updated", obj=saved, actor=request.user,
                         changes=_diff(before, after))
            messages.success(request, f"'{saved.title or spec.label}' updated.")
        return redirect(LIST_URL)

    return render(request, "dashboard/homepage/section_form.html", {
        "nav_section": NAV, "page_title": f"{'Edit' if pk else 'Add'} {spec.label.lower()}", "form": form, "spec": spec,
        "section": section if pk else None, "selected_products": form.selected_products(),
    })


@dashboard_required
@require_POST
def section_toggle(request: HttpRequest, pk: int) -> HttpResponse:
    section = get_object_or_404(HomepageSection, pk=pk)
    section.is_active = not section.is_active
    section.save(update_fields=["is_active", "updated_at"])
    audit.record(category="cms", action="homepage_section.toggled", obj=section, actor=request.user,
                 changes={"is_active": {"from": not section.is_active, "to": section.is_active}})
    messages.success(request, f"'{section}' is now {'enabled' if section.is_active else 'disabled'}.")
    return redirect(LIST_URL)


@dashboard_required
@require_POST
def section_move(request: HttpRequest, pk: int) -> HttpResponse:
    """Swap with the neighbour above/below and renumber every section in steps of 10."""
    direction = request.POST.get("direction")
    if direction not in ("up", "down"):
        return HttpResponse("direction must be 'up' or 'down'.", status=400)
    with transaction.atomic():
        rows = list(HomepageSection.objects.select_for_update().order_by("display_order", "id"))
        index = next((i for i, row in enumerate(rows) if row.pk == pk), None)
        if index is None:
            raise Http404("Unknown homepage section.")
        target = index - 1 if direction == "up" else index + 1
        moved = None
        if 0 <= target < len(rows):
            rows[index], rows[target] = rows[target], rows[index]
            moved = rows[target]
        changed = []
        for position, row in enumerate(rows, start=1):
            if row.display_order != position * ORDER_STEP:
                row.display_order = position * ORDER_STEP
                changed.append(row)
        if changed:
            HomepageSection.objects.bulk_update(changed, ["display_order"])
    if moved is None:
        messages.info(request, "It is already at the " + ("top." if direction == "up" else "bottom."))
        return redirect(LIST_URL)
    refresh_homepage_cache()  # bulk_update sends no post_save signal
    audit.record(category="cms", action="homepage_section.moved", obj=moved, actor=request.user,
                 changes={"direction": direction, "position": target + 1, "order": [r.pk for r in rows]})
    return redirect(LIST_URL)


@dashboard_required
@require_POST
def section_delete(request: HttpRequest, pk: int) -> HttpResponse:
    section = get_object_or_404(HomepageSection, pk=pk)
    snapshot = {"section_type": section.section_type, **_snapshot(section)}
    audit.record(category="cms", action="homepage_section.deleted", obj=section, actor=request.user, changes=snapshot)
    name = section.title or str(section)
    section.delete()
    messages.success(request, f"'{name}' removed from the homepage.")
    return redirect(LIST_URL)


@dashboard_required
@require_http_methods(["GET"])
def product_search(request: HttpRequest) -> HttpResponse:
    """HTMX fragment: marketplace products matching ``q`` (name or SKU), as checkbox rows."""
    query = request.GET.get("q", "").strip()[:100]
    max_price = request.GET.get("max_price", "").strip()
    products = []
    if query:
        qs = Product.objects.marketplace().filter(Q(name__icontains=query) | Q(sku__icontains=query))
        if max_price.isdigit():
            qs = qs.filter(base_price__lte=int(max_price))
        products = list(qs.select_related("vendor").prefetch_related("images").order_by("name")[:PRODUCT_SEARCH_LIMIT])
    return render(request, "dashboard/homepage/_product_results.html", {"products": products, "query": query})
