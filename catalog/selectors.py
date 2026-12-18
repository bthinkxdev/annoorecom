"""Read-only query functions for the catalog app; views must not call the ORM directly."""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Optional

from django.core.cache import cache
from django.core.paginator import Paginator
from django.db.models import (
    Avg,
    Case,
    Count,
    DecimalField,
    F,
    IntegerField,
    Min,
    OuterRef,
    Prefetch,
    Q,
    QuerySet,
    Subquery,
    Value,
    When,
)
from django.db.models.functions import Lower

from catalog.models import (
    ModerationStatus,
    Product,
    ProductDocument,
    ProductImage,
    ProductRelation,
    ProductSpecification,
    ProductVariant,
    ProductVideo,
    RelationType,
    Review,
    ReviewPhoto,
)

PLP_CARD_FIELDS: tuple[str, ...] = (
    "id",
    "name",
    "name_ar",
    "slug",
    "sku",
    "base_price",
    "mrp",
    "color",
    "is_featured",
    "is_bestseller",
    "is_new_arrival",
    "stock_quantity",
    "low_stock_threshold",
    "category_id",
    "brand_id",
    "vendor",
)

HOMEPAGE_RAIL_LIMIT = 12
CATEGORY_TREE_CACHE_KEY = "catalog:category_tree:v2"
CATEGORY_TREE_TTL = 300
DEFAULT_CURRENCY_CACHE_KEY = "core:default_currency:v1"
DEFAULT_CURRENCY_TTL = 300


def get_product_display_price(*, product: Product) -> Decimal:
    """Display price for listing cards."""
    return product.effective_base_price


def _primary_image_prefetch() -> Prefetch:
    """
    Prefetch images ordered by primary status and display order.
    
    Used by homepage rails, PLP, and search dropdowns.
    Returns all images ordered with the primary one first.
    Templates must use `.0` to get the best available image.
    """
    return Prefetch(
        "images",
        queryset=ProductImage.objects.order_by("-is_primary", "display_order"),
        to_attr="primary_images",
    )


def _variants_prefetch() -> Prefetch:
    """Prefetch variants ordered by ID to attach variant_list for card displays."""
    return Prefetch(
        "variants",
        queryset=ProductVariant.objects.order_by("id"),
        to_attr="variant_list",
    )


def _homepage_rail_queryset(*, filters: Q, ordering: tuple = ("-created_at",)) -> QuerySet[Product]:
    """Base queryset for a single homepage rail with shared optimizations."""
    approved = Q(reviews__moderation_status=ModerationStatus.APPROVED)
    return (
        Product.objects.marketplace()
        .filter(filters)
        .select_related("category", "brand", "vendor")
        .prefetch_related(_primary_image_prefetch(), _variants_prefetch())
        .only(*PLP_CARD_FIELDS)
        .annotate(
            average_rating=Avg("reviews__rating", filter=approved),
            review_count=Count("reviews", filter=approved),
        )
        .order_by(*ordering)[:HOMEPAGE_RAIL_LIMIT]
    )


def get_homepage_product_rails() -> dict[str, list[Product]]:
    """
    Return homepage merchandising rails keyed by rail name.

    Query guarantee: 2 DB queries per rail (the bestseller rail is shared) —
      trending/bestsellers share one evaluated bestseller rail —
      plus one flash-sale discount lookup for all unique product ids.
    """
    bestseller_rail = list(_homepage_rail_queryset(filters=Q(is_bestseller=True)))
    #newest first, whether or not an admin flagged them: vendor-created products carry no admin flags
    new_arrivals = list(_homepage_rail_queryset(
        filters=Q(),
        ordering=(F("is_new_arrival").desc(), "-created_at"),
    ))
    featured = list(_homepage_rail_queryset(
        filters=Q(),
        ordering=(
            Case(
                When(homepage_featured__is_shown=True, then=Value(1)),
                When(homepage_featured__is_shown=False, then=Value(-1)),
                default=Value(0),
                output_field=IntegerField()
            ).desc(),
            Case(
                When(homepage_featured__is_shown=True, then=F("homepage_featured__updated_at")),
                default=None
            ).desc(nulls_last=True),
            Case(
                When(homepage_featured__is_shown=False, then=F("homepage_featured__updated_at")),
                default=None
            ).asc(nulls_last=True),
            "-created_at"
        )
    ))
    deals = list(_homepage_rail_queryset(
        filters=Q(mrp__gt=F("base_price")),
        ordering=(F("created_at").desc(),),
    ))
    rails = {
        "deals": deals,
        "trending": bestseller_rail,
        "bestsellers": bestseller_rail,
        "new_arrivals": new_arrivals,
        "featured": featured,
    }
    _decorate_homepage_rail_prices(rails)
    return rails


def get_products_by_category_slug(slug: str, limit: int | None = None) -> list[Product]:
    """Fetch products for a category, optionally limited. Decorates prices."""
    approved = Q(reviews__moderation_status=ModerationStatus.APPROVED)
    cat_filter = Q(category__slug=slug) | Q(category__parent__slug=slug)
    
    qs = (
        Product.objects.marketplace()
        .filter(cat_filter)
        .select_related("category", "brand", "vendor")
        .prefetch_related(_primary_image_prefetch(), _variants_prefetch())
        .only(*PLP_CARD_FIELDS)
        .annotate(
            average_rating=Avg("reviews__rating", filter=approved),
            review_count=Count("reviews", filter=approved),
        )
        .order_by(
            Case(
                When(homepage_featured__is_shown=True, then=Value(1)),
                When(homepage_featured__is_shown=False, then=Value(-1)),
                default=Value(0),
                output_field=IntegerField()
            ).desc(),
            Case(
                When(homepage_featured__is_shown=True, then=F("homepage_featured__updated_at")),
                default=None
            ).desc(nulls_last=True),
            Case(
                When(homepage_featured__is_shown=False, then=F("homepage_featured__updated_at")),
                default=None
            ).asc(nulls_last=True),
            "-created_at"
        )
    )
    if limit:
        qs = qs[:limit]
        
    products = list(qs)
    _decorate_homepage_rail_prices({"temp": products})
    return products


def _decorate_homepage_rail_prices(rails: dict[str, list[Product]]) -> None:
    """Attach ``display_price`` onto homepage rail products."""
    for products in rails.values():
        for product in products:
            product.display_price = product.effective_base_price


def _display_variant_value(field: str) -> Subquery:
    """
    SQL twin of ``Product.display_variant``: the default variant, else the first in-stock one,
    else the first variant (by id). Returns that variant's ``field`` (NULL when there are none).
    """
    in_stock = Case(
        When(stock_quantity__gt=0, then=Value(1)), default=Value(0), output_field=IntegerField()
    )
    return Subquery(
        ProductVariant.objects.filter(product=OuterRef("pk"))
        .annotate(_in_stock=in_stock)
        .order_by("-is_default", "-_in_stock", "id")
        .values(field)[:1],
        output_field=DecimalField(max_digits=12, decimal_places=2),
    )


def _with_sql_price(queryset: QuerySet[Product]) -> QuerySet[Product]:
    """
    Annotate ``sql_price`` / ``sql_mrp`` exactly like ``Product.effective_base_price`` /
    ``effective_mrp``: the display variant's value when it is > 0, otherwise the product's own.
    """
    if "sql_price" in queryset.query.annotations:
        return queryset
    return queryset.annotate(
        _variant_price=_display_variant_value("base_price"),
        _variant_mrp=_display_variant_value("mrp"),
    ).annotate(
        sql_price=Case(
            When(_variant_price__gt=0, then=F("_variant_price")),
            default=F("base_price"),
            output_field=DecimalField(max_digits=12, decimal_places=2),
        ),
        sql_mrp=Case(
            When(_variant_mrp__gt=0, then=F("_variant_mrp")),
            default=F("mrp"),
            output_field=DecimalField(max_digits=12, decimal_places=2),
        ),
    )


def _rating_annotations() -> dict[str, Any]:
    """Approved-review average and count, shared by every listing so cards show real ratings."""
    approved = Q(reviews__moderation_status=ModerationStatus.APPROVED)
    return {
        "average_rating": Avg("reviews__rating", filter=approved),
        "review_count": Count("reviews", filter=approved),
    }


def _apply_plp_filters(
    queryset: QuerySet[Product], filters: dict[str, Any], *, ignore: tuple[str, ...] = ()
) -> QuerySet[Product]:
    """
    Apply the PLP filter dict to a base queryset. ``ignore`` names filter keys to skip, which is
    how facet counts are computed (a facet never filters by its own selection).

    Price and deals use the *effective* price (see ``_with_sql_price``), so a product whose
    own base price is 0 is priced by its display variant, matching what the card shows.
    """
    active = {key: value for key, value in filters.items() if key not in ignore}
    if category_id := active.get("category_id"):
        # the category itself plus its active children, in one query (no separate child lookup)
        queryset = queryset.filter(
            Q(category_id=category_id) | Q(category__parent_id=category_id, category__is_active=True)
        )
    if collection_id := active.get("collection_id"):
        queryset = queryset.filter(collections__id=collection_id, collections__is_active=True)
    if search := active.get("q"):
        queryset = queryset.filter(Q(name__icontains=search) | Q(name_ar__icontains=search))
    if brand_ids := active.get("brand_ids"):
        queryset = queryset.filter(brand_id__in=brand_ids)
    if color := active.get("color"):
        queryset = queryset.filter(color__iexact=color)
    if active.get("featured"):
        queryset = queryset.filter(is_featured=True)
    if active.get("bestseller"):
        queryset = queryset.filter(is_bestseller=True)
    if active.get("new_arrival"):
        queryset = queryset.filter(is_new_arrival=True)
    if active.get("in_stock"):
        queryset = queryset.filter(stock_quantity__gt=0)
    if active.get("deals") or active.get("min_price") is not None or active.get("max_price") is not None:
        queryset = _with_sql_price(queryset)
    if active.get("deals"):
        queryset = queryset.filter(sql_mrp__gt=F("sql_price"))
    if (min_price := active.get("min_price")) is not None:
        queryset = queryset.filter(sql_price__gte=min_price)
    if (max_price := active.get("max_price")) is not None:
        queryset = queryset.filter(sql_price__lte=max_price)
    if min_rating := active.get("min_rating"):
        if "average_rating" not in queryset.query.annotations:
            queryset = queryset.annotate(**_rating_annotations())
        queryset = queryset.filter(average_rating__gte=min_rating)
    return queryset


def _apply_plp_sort(queryset: QuerySet[Product], sort: str) -> QuerySet[Product]:
    """
    Apply a PLP sort key. Every sort ends in ``-id`` so pagination is stable.

    ``popular``: bestsellers first, then most approved reviews, then newest.
    ``newest`` keeps the legacy behaviour of floating products pinned from the homepage manager
    to the top; explicit price/rating/popularity sorts are never overridden by that pin.
    """
    if sort == "popular":
        return queryset.order_by(
            F("is_bestseller").desc(), F("review_count").desc(), F("created_at").desc(), "-id"
        )
    if sort in ("price_asc", "price_desc"):
        queryset = _with_sql_price(queryset)
        price = F("sql_price")
        return queryset.order_by(price.asc() if sort == "price_asc" else price.desc(), "-id")
    if sort == "rating":
        return queryset.order_by(F("average_rating").desc(nulls_last=True), F("review_count").desc(), "-id")
    if sort == "name":
        return queryset.order_by("name", "id")
    return queryset.order_by(
        Case(
            When(homepage_featured__is_shown=True, then=Value(1)),
            When(homepage_featured__is_shown=False, then=Value(-1)),
            default=Value(0),
            output_field=IntegerField()
        ).desc(),
        Case(
            When(homepage_featured__is_shown=True, then=F("homepage_featured__updated_at")),
            default=None
        ).desc(nulls_last=True),
        Case(
            When(homepage_featured__is_shown=False, then=F("homepage_featured__updated_at")),
            default=None
        ).asc(nulls_last=True),
        "-created_at",
        "-id",
    )


def _plp_base(store: Optional[Any]) -> QuerySet[Product]:
    return Product.objects.for_store(store) if store is not None else Product.objects.marketplace()


def get_plp_products(
    *,
    filters: Optional[dict[str, Any]] = None,
    sort: str = "newest",
    page: int = 1,
    page_size: int = 24,
    user: Optional[Any] = None,
    store: Optional[Any] = None,
) -> dict[str, Any]:
    """
    Return a paginated PLP page with advanced filters and rating annotations.

    Query guarantee: exactly 4 DB queries (COUNT + page SELECT + primary image prefetch +
    variant prefetch) regardless of total product count. Facet counts are a separate selector
    (``get_plp_facets``, 2 more queries).

    ``total_count`` is the number of distinct products matching every filter. Only approved
    reviews contribute to ``average_rating`` / ``review_count``.
    """
    filters = filters or {}
    queryset = (
        _plp_base(store)
        .select_related("category", "brand", "vendor")
        .prefetch_related(_primary_image_prefetch(), _variants_prefetch())
        .only(*PLP_CARD_FIELDS)
        .annotate(**_rating_annotations())
    )
    queryset = _apply_plp_filters(queryset, filters)
    queryset = _apply_plp_sort(queryset, sort)

    paginator = Paginator(queryset, page_size)
    page_obj = paginator.get_page(page)
    results = list(page_obj.object_list)

    display_prices: dict[int, Decimal] = {}
    for product in results:
        product.display_price = product.effective_base_price
        display_prices[product.pk] = product.display_price

    return {
        "results": results,
        "display_prices": display_prices,
        "page": page_obj.number,
        "page_size": page_size,
        "total_count": paginator.count,
        "total_pages": paginator.num_pages,
        "has_next": page_obj.has_next(),
        "has_previous": page_obj.has_previous(),
        #None marks a gap ("…") so templates need not compare against the translated ellipsis string
        "page_range": [
            None if n == paginator.ELLIPSIS else n
            for n in paginator.get_elided_page_range(page_obj.number, on_each_side=1, on_ends=1)
        ],
    }


def get_plp_facets(*, filters: Optional[dict[str, Any]] = None, store: Optional[Any] = None) -> dict[str, list[dict]]:
    """
    Brand and colour options with counts for the current result set.

    Each facet is counted over the products matching every filter *except its own*, so ticking a
    brand does not make the other brands disappear. Counts depend only on the catalogue and the
    request filters (nothing per-user), so the result is safe to cache by filter key.

    A brand that is ticked but has no matches under the other filters is still listed (count 0)
    so the shopper can untick it.

    Query guarantee: 2 DB queries (brands + colours), +1 only in that ticked-but-empty case.
    """
    filters = filters or {}

    def faceted(ignore: str) -> QuerySet[Product]:
        matching = _apply_plp_filters(_plp_base(store), filters, ignore=(ignore,)).values("pk")
        return Product.objects.filter(pk__in=matching)

    brands = list(
        faceted("brand_ids")
        .filter(brand__isnull=False)
        .values("brand_id", "brand__name", "brand__name_ar")
        .annotate(count=Count("pk"))
        .order_by("brand__name")
    )
    colors = list(
        faceted("color")
        .exclude(color="")
        .annotate(color_key=Lower("color"))
        .values("color_key")
        .annotate(count=Count("pk"), label=Min("color"))
        .order_by("color_key")
    )
    brand_options = [
        {"pk": b["brand_id"], "name": b["brand__name"], "name_ar": b["brand__name_ar"], "count": b["count"]} for b in brands
    ]
    if missing := set(filters.get("brand_ids", [])) - {b["pk"] for b in brand_options}:
        from catalog.models import Brand

        brand_options.extend(
            {"pk": b.pk, "name": b.name, "name_ar": b.name_ar, "count": 0} for b in Brand.objects.filter(pk__in=missing).order_by("name")
        )
    return {
        "brands": brand_options,
        "colors": [{"key": c["color_key"], "name": c["label"], "count": c["count"]} for c in colors],
    }


def get_product_detail(*, slug: str) -> Optional[Product]:
    """
    1) product + select_related(category, brand)
    2) variants prefetch
    3) images prefetch (ordered)
    4) videos prefetch
    5) approved reviews prefetch
    6) review photos prefetch (via nested Prefetch on reviews)
    7) related products prefetch
    8) related product primary images prefetch
    9) FBT products prefetch
    10) FBT product primary images prefetch
    """
    approved_reviews_prefetch = Prefetch(
        "reviews",
        queryset=(
            Review.objects.filter(moderation_status=ModerationStatus.APPROVED)
            .select_related("customer", "customer__user")
            .prefetch_related(
                Prefetch("photos", queryset=ReviewPhoto.objects.order_by("id")),
            )
            .order_by("-created_at")
        ),
        to_attr="approved_reviews",
    )
    related_prefetch = Prefetch(
        "relations",
        queryset=ProductRelation.objects.filter(
            relation_type=RelationType.RELATED,
        )
        .select_related(
            "related_product",
            "related_product__category",
            "related_product__brand",
        )
        .prefetch_related(
            Prefetch(
                "related_product__images",
                queryset=ProductImage.objects.order_by("-is_primary", "display_order"),
                to_attr="primary_images",
            ),
        ),
        to_attr="related_relations",
    )
    fbt_prefetch = Prefetch(
        "relations",
        queryset=ProductRelation.objects.filter(
            relation_type=RelationType.FREQUENTLY_BOUGHT_TOGETHER,
        )
        .select_related(
            "related_product",
            "related_product__category",
            "related_product__brand",
        )
        .prefetch_related(
            Prefetch(
                "related_product__images",
                queryset=ProductImage.objects.order_by("-is_primary", "display_order"),
                to_attr="primary_images",
            ),
        ),
        to_attr="fbt_relations",
    )

    return (
        Product.objects.publicly_visible().filter(slug=slug)
        .select_related("category", "brand", "vendor")
        .prefetch_related(
            Prefetch(
                "variants",
                queryset=ProductVariant.objects.order_by("id"),
                to_attr="variant_list",
            ),
            Prefetch(
                "images",
                queryset=ProductImage.objects.order_by("display_order"),
            ),
            Prefetch(
                "videos",
                queryset=ProductVideo.objects.order_by("id"),
            ),
            Prefetch(
                "specifications",
                queryset=ProductSpecification.objects.order_by("display_order", "name"),
            ),
            Prefetch(
                "documents",
                queryset=ProductDocument.objects.order_by("display_order", "title"),
            ),
            approved_reviews_prefetch,
            related_prefetch,
            fbt_prefetch,
        )
        .first()
    )


RECENTLY_VIEWED_KEY_TEMPLATE = "catalog:recently_viewed:{viewer_key}"
RECENTLY_VIEWED_MAX = 20


def _recently_viewed_cache_key(*, viewer_key: str) -> str:
    return RECENTLY_VIEWED_KEY_TEMPLATE.format(viewer_key=viewer_key)


def record_product_view(*, viewer_key: str, product_id: int) -> None:
    """
    Push a product ID onto the Redis-backed recently-viewed list for a viewer.

    Not a selector — write path for Redis only (no DB).
    """
    from django.core.cache import cache

    key = _recently_viewed_cache_key(viewer_key=viewer_key)
    viewed: list[int] = cache.get(key, [])
    viewed = [pid for pid in viewed if pid != product_id]
    viewed.insert(0, product_id)
    cache.set(key, viewed[:RECENTLY_VIEWED_MAX], timeout=60 * 60 * 24 * 30)


def get_recently_viewed(
    *,
    viewer_key: str,
) -> list[Product]:
    """
    Hydrate the Redis recently-viewed list in a single DB round trip.

    Query guarantee: exactly 2 DB queries when IDs exist (1 product SELECT with
    select_related + 1 primary-image prefetch). Zero DB queries when list is empty.
    Redis order is preserved in Python — DB ORDER BY is intentionally not used.

    Params:
        viewer_key: Customer profile PK string or session key.
    Returns:
        List of Product instances in most-recent-first order.
    """
    from django.core.cache import cache

    key = _recently_viewed_cache_key(viewer_key=viewer_key)
    product_ids: list[int] = cache.get(key, [])
    if not product_ids:
        return []

    products = (
        Product.objects.marketplace().filter(id__in=product_ids)
        .select_related("category", "brand", "vendor")
        .prefetch_related(_primary_image_prefetch(), _variants_prefetch())
        .only(*PLP_CARD_FIELDS)
        .annotate(**_rating_annotations())
    )
    product_map = {product.id: product for product in products}
    return [product_map[pid] for pid in product_ids if pid in product_map]


def get_category_tree() -> list:
    """
    Return active root categories with prefetched children for the mega menu.

    Query guarantee: 2 queries (roots + children prefetch); cached 5 minutes.
    """
    from catalog.models import Category

    cached = cache.get(CATEGORY_TREE_CACHE_KEY)
    if cached is not None:
        return cached

    tree = list(
        Category.objects.filter(is_active=True, parent__isnull=True)
        .prefetch_related(
            Prefetch(
                "children",
                queryset=Category.objects.filter(is_active=True).order_by("display_order", "name"),
            )
        )
        .order_by("display_order", "name")
    )
    cache.set(CATEGORY_TREE_CACHE_KEY, tree, CATEGORY_TREE_TTL)
    return tree


def invalidate_category_tree_cache() -> None:
    """Clear cached navigation tree after category mutations."""
    cache.delete(CATEGORY_TREE_CACHE_KEY)


def get_search_suggestions(*, query: str, limit: int = 8) -> dict[str, list]:
    """
    Return product, brand, category, and equipment type matches for HTMX live search.
    """
    if not query or len(query.strip()) < 2:
        return {
            "products": [],
            "brands": [],
            "categories": [],
            "equipment_types": [],
            "stores": [],
        }

    from catalog.models import Brand, Category
    from vendors.models import Vendor

    clean_query = query.strip()
    products = list(
        Product.objects.marketplace().filter(Q(name__icontains=clean_query) | Q(name_ar__icontains=clean_query))
        .select_related("category", "vendor")
        .prefetch_related(_primary_image_prefetch(), _variants_prefetch())
        .only(*PLP_CARD_FIELDS)[:limit]
    )

    brands = list(Brand.objects.filter(Q(name__icontains=clean_query) | Q(name_ar__icontains=clean_query))[:5])
    stores = list(
        Vendor.objects.filter(
            Q(store_name__icontains=clean_query) | Q(store_name_ar__icontains=clean_query),
            status="active",
            store_visible=True,
        )[:5]
    )

    return {
        "products": products,
        "brands": brands,
        "categories": [],
        "equipment_types": [],
        "stores": stores,
    }


def get_root_categories(*, category_ids: list[int] | None = None) -> list:
    """Return root categories for homepage shop-by-category rail."""
    from catalog.models import Category

    qs = Category.objects.filter(is_active=True, parent__isnull=True).order_by(
        "display_order", "name"
    )
    if category_ids:
        qs = qs.filter(pk__in=category_ids)
    return list(qs)


def get_featured_brands(*, brand_ids: list[int] | None = None) -> list:
    """Return featured brands for homepage brand rail."""
    from catalog.models import Brand

    qs = Brand.objects.filter(is_featured=True).order_by("name")
    if brand_ids:
        qs = qs.filter(pk__in=brand_ids)
    return list(qs)


def get_products_for_section_config(*, config: dict) -> list[Product]:
    """
    Return products for collection sections driven by CMS config JSON.

    Config keys: product_ids, category_id, brand_id, min_price,
    limit, flags (model booleans).
    Query guarantee: 1 SELECT + 1 primary-image prefetch.
    """
    qs = Product.objects.marketplace()
    if product_ids := config.get("product_ids"):
        qs = qs.filter(pk__in=product_ids)
    if category_id := config.get("category_id"):
        qs = qs.filter(category_id=category_id)
    if brand_id := config.get("brand_id"):
        qs = qs.filter(brand_id=brand_id)
    if min_price := config.get("min_price"):
        qs = qs.filter(base_price__gte=min_price)
    for flag in config.get("flags", []):
        if hasattr(Product, flag):
            qs = qs.filter(**{flag: True})
    limit = config.get("limit", HOMEPAGE_RAIL_LIMIT)
    return list(
        qs.select_related("category", "brand", "vendor")
        .prefetch_related(_primary_image_prefetch(), _variants_prefetch())
        .only(*PLP_CARD_FIELDS)
        .order_by("-created_at")[:limit]
    )


def get_recent_approved_reviews(*, limit: int = 6) -> list[Review]:
    """
    Return recent approved reviews for homepage reviews section.

    Query guarantee: 1 SELECT with select_related product + customer.
    """
    return list(
        Review.objects.filter(moderation_status=ModerationStatus.APPROVED)
        .select_related("product", "customer", "customer__user")
        .order_by("-created_at")[:limit]
    )


def get_variant_price(
    *, product_id: int, variant_id: int | None = None, user: Optional[Any] = None, quantity: int = 1
) -> dict[str, str]:
    """
    Return computed price for a product/variant combination.

    Query guarantee: 1–2 SELECTs on product/variant.
    """

    product = Product.objects.publicly_visible().get(pk=product_id)

    retail_price = product.base_price
    resolved_variant_id = None
    
    # Safely evaluate product in-stock status
    is_in_stock = True
    if hasattr(product, 'is_in_stock'):
        val = getattr(product, 'is_in_stock')
        is_in_stock = val() if callable(val) else val
    elif hasattr(product, 'stock_quantity'):
        is_in_stock = product.stock_quantity > 0

    mrp = product.mrp

    if variant_id:
        variant = ProductVariant.objects.filter(pk=variant_id, product=product).first()
        if variant:
            if variant.base_price is not None and variant.base_price > 0:
                retail_price = variant.base_price
            if variant.mrp is not None and variant.mrp > 0:
                mrp = variant.mrp
            resolved_variant_id = variant.pk
            is_in_stock = variant.stock_quantity > 0

    display_price = retail_price

    result = {
        "base_price": str(product.base_price),
        "price": str(display_price),
        "retail_price": str(display_price),
        "variant_id": str(resolved_variant_id) if resolved_variant_id else "",
        "is_in_stock": is_in_stock,
        "stock_quantity": getattr(variant, 'stock_quantity', getattr(product, 'stock_quantity', 0)) if variant_id else getattr(product, 'stock_quantity', 0),
        "low_stock_threshold": getattr(variant, 'low_stock_threshold', getattr(product, 'low_stock_threshold', 5)) if variant_id else getattr(product, 'low_stock_threshold', 5),
        "mrp": str(mrp) if mrp else "",
        "has_mrp_discount": "true" if mrp and mrp > retail_price else "false",
        "discount_percent": int((mrp - retail_price) / mrp * 100) if mrp and mrp > retail_price else 0,
    }
    return result


def get_category_by_slug(*, slug: str):
    """Return an active category by slug. Query guarantee: 1 SELECT."""
    from catalog.models import Category

    return Category.objects.filter(slug=slug, is_active=True).first()


def get_plp_filter_options() -> dict:
    """Return the category options for the PLP sidebar (brands and colours come from ``get_plp_facets``)."""
    from catalog.models import Category
    categories = list(Category.objects.filter(is_active=True, parent__isnull=True).prefetch_related("children").order_by("display_order", "name"))
    
    subcategories_map = {}
    for cat in categories:
        subcategories_map[cat.pk] = [{"pk": child.pk, "name": child.name, "name_ar": child.name_ar} for child in cat.children.all() if child.is_active]
        
    return {
        "categories": categories,
        "subcategories_map": subcategories_map,
    }


def get_product_for_cart_add(
    *,
    product_id: int,
    variant_id: int | None = None,
) -> tuple[Optional[Product], Optional[ProductVariant]]:
    """
    Return product and optional variant for cart add operations.

    Query guarantee: 1 SELECT on product (+ 1 on variant when variant_id set).
    """
    product = (
        Product.objects.publicly_visible().filter(pk=product_id)
        .select_related("category", "brand", "vendor")
        .first()
    )
    if product is None:
        return None, None
    variant = None
    if variant_id:
        variant = ProductVariant.objects.filter(pk=variant_id, product=product).first()
    if variant is None:
        variant = ProductVariant.objects.filter(product=product).first()
    return product, variant


def get_products_by_ids(*, product_ids: list[int]) -> list[Product]:
    """Return minimal product rows for cart drawer. Query guarantee: 1 SELECT."""
    if not product_ids:
        return []
    return list(
        Product.objects.publicly_visible().filter(pk__in=product_ids).only(
            "id", "name", "name_ar", "slug", "base_price"
        )
    )


def get_related_products(*, product: Product, user: Optional[Any] = None, limit: int = 4) -> list[Product]:
    """
    Return related products for a product.
    1) Query explicit RELATED relationships.
    2) Fallback to active products in the same category.
    3) Fallback to active products in general.
    Optimized with select_related for category and brand, and prefetches primary images.
    """
    #explicit related products
    explicit_ids = list(
        ProductRelation.objects.filter(
            product=product,
            relation_type=RelationType.RELATED
        ).values_list("related_product_id", flat=True)
    )
    
    products = list(
        Product.objects.marketplace().filter(pk__in=explicit_ids)
        .select_related("category", "brand", "vendor")
        .prefetch_related(_primary_image_prefetch(), _variants_prefetch())
        .only(*PLP_CARD_FIELDS)
        .annotate(**_rating_annotations())
    )
    
    #fallback to same category
    if len(products) < limit:
        needed = limit - len(products)
        exclude_ids = [product.pk] + [p.pk for p in products]
        cat_products = (
            Product.objects.marketplace().filter(category=product.category)
            .exclude(pk__in=exclude_ids)
            .select_related("category", "brand", "vendor")
            .prefetch_related(_primary_image_prefetch(), _variants_prefetch())
            .only(*PLP_CARD_FIELDS)
            .annotate(**_rating_annotations())[:needed]
        )
        products.extend(list(cat_products))
        
    #general active products fallback if still not enough
    if len(products) < limit:
        needed = limit - len(products)
        exclude_ids = [product.pk] + [p.pk for p in products]
        fallback_products = (
            Product.objects.marketplace()
            .exclude(pk__in=exclude_ids)
            .select_related("category", "brand", "vendor")
            .prefetch_related(_primary_image_prefetch(), _variants_prefetch())
            .only(*PLP_CARD_FIELDS)
            .annotate(**_rating_annotations())[:needed]
        )
        products.extend(list(fallback_products))

    #decorate with display_price
    for p in products:
        p.display_price = p.effective_base_price

    return products



def build_rating_breakdown(reviews: list[Review]) -> dict[str, Any]:
    """
    Star distribution for the PDP reviews tab, from already-fetched approved reviews (no queries).

    Returns ``{"average", "count", "rows": [{"stars": 5..1, "count", "percent"}]}``.
    """
    counts = {stars: 0 for stars in range(5, 0, -1)}
    for review in reviews:
        if review.rating in counts:
            counts[review.rating] += 1
    total = sum(counts.values())
    return {
        "average": (sum(s * c for s, c in counts.items()) / total) if total else None,
        "count": total,
        "rows": [
            {"stars": stars, "count": count, "percent": round(count * 100 / total) if total else 0}
            for stars, count in counts.items()
        ],
    }
