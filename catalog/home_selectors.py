"""Product selection rules for the Homepage Builder.

``get_products_by_rule`` returns card-ready products for one homepage section. Ranking (which product
ids, in which order) is cached briefly because it is the same for every visitor; exclusions (products
already shown higher up) and hydration happen afterwards, per request. Every rule has a fallback so a
young marketplace still fills its sections, and returns ``[]`` (the section hides) when nothing is eligible.

Rules that need an aggregate over a multi-valued relation (orders, wishlists, reviews) rank ids in a
separate query instead of joining, so counts are never multiplied by an unrelated join.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Iterable, Sequence

from django.conf import settings
from django.core.cache import cache
from django.db.models import Avg, Count, F, Q, Sum
from django.utils import timezone

from catalog.models import Category, ModerationStatus, Product, Review
from catalog.selectors import (
    PLP_CARD_FIELDS,
    _decorate_homepage_rail_prices,
    _primary_image_prefetch,
    _variants_prefetch,
    get_recently_viewed,
)

RANK_CACHE_SECONDS = 120
CANDIDATES = 60                 # ids ranked per rule/scope; exclusions and the limit are applied to these
BEST_SELLER_DAYS = 90
MIN_DISCOUNT_PERCENT = 10       # "biggest discounts" only shows genuine reductions
MIN_REVIEWS_TOP_RATED = int(getattr(settings, "HOMEPAGE_TOP_RATED_MIN_REVIEWS", 3))
MIN_RATING_TOP_RATED = Decimal("4.0")


def _scope(qs, category_ids: Sequence[int], vendor_ids: Sequence[int]):
    if category_ids:
        children = Category.objects.filter(parent_id__in=category_ids).values_list("id", flat=True)
        qs = qs.filter(Q(category_id__in=category_ids) | Q(category_id__in=children))
    if vendor_ids:
        qs = qs.filter(vendor_id__in=vendor_ids)
    return qs


def _by_discount(qs, limit: int = CANDIDATES) -> list[int]:
    """
    Product ids ordered by discount (MRP - price) / MRP, then newest. Sorted in Python over a bounded
    candidate set: decimal division inside SQL is not portable (SQLite and PostgreSQL disagree on integer
    vs decimal arithmetic), and the result is cached for a couple of minutes anyway.
    """
    rows = list(qs.order_by("-created_at").values_list("id", "mrp", "base_price")[:2000])

    def discount(row) -> Decimal:
        _, mrp, price = row
        return (mrp - price) / mrp if mrp and mrp > 0 else Decimal("0")

    rows.sort(key=discount, reverse=True)       # stable: ties keep the newest-first order
    return [row[0] for row in rows[:limit]]


def _ids(qs) -> list[int]:
    return list(qs.values_list("id", flat=True)[:CANDIDATES])


def _rank(rule: str, category_ids: Sequence[int], vendor_ids: Sequence[int]) -> list[int]:
    base = _scope(Product.objects.marketplace(), category_ids, vendor_ids)
    newest = base.order_by("-created_at", "-id")

    if rule == "new_arrivals":
        return _ids(newest)
    if rule == "featured":
        return _ids(base.filter(is_featured=True).order_by("-created_at")) or _ids(newest)
    if rule in ("deals", "biggest_discounts"):
        discounted = base.filter(mrp__gt=F("base_price"), base_price__gt=0)
        if rule == "biggest_discounts":
            # price at most (100 - MIN_DISCOUNT_PERCENT)% of the MRP, compared column to column
            discounted = discounted.filter(base_price__lte=F("mrp") * (Decimal(100 - MIN_DISCOUNT_PERCENT) / 100))
        return _by_discount(discounted)
    if rule in ("under_50", "under_100"):
        return _by_discount(base.filter(base_price__gt=0, base_price__lte=50 if rule == "under_50" else 100))
    if rule == "best_sellers":
        from orders.models import UNPLACED_STATUSES, OrderItem

        since = timezone.now() - timedelta(days=BEST_SELLER_DAYS)
        sold = (
            OrderItem.objects.filter(created_at__gte=since, product__in=base.values("id"))
            .exclude(vendor_order__status__in=["cancelled", *UNPLACED_STATUSES])
            .values("product_id").annotate(units=Sum("quantity")).order_by("-units")[:CANDIDATES]
        )
        ranked = [row["product_id"] for row in sold]
        flagged = [pid for pid in _ids(base.filter(is_bestseller=True).order_by("-created_at")) if pid not in ranked]
        return ranked + flagged           # real sales first, then the admin's flag as a fallback
    if rule == "favourites":
        from accounts.models import WishlistItem

        wished = (
            WishlistItem.objects.filter(product__in=base.values("id"))
            .values("product_id").annotate(n=Count("id")).order_by("-n")[:CANDIDATES]
        )
        return [row["product_id"] for row in wished]
    if rule == "top_rated":
        def rated(min_reviews: int) -> list[int]:
            rows = (
                Review.objects.filter(moderation_status=ModerationStatus.APPROVED, product__in=base.values("id"))
                .values("product_id").annotate(avg=Avg("rating"), n=Count("id"))
                .filter(n__gte=min_reviews, avg__gte=MIN_RATING_TOP_RATED).order_by("-avg", "-n")[:CANDIDATES]
            )
            return [row["product_id"] for row in rows]

        strict = rated(MIN_REVIEWS_TOP_RATED)
        return strict if len(strict) >= 4 else rated(1)     # young catalogue: relax the review threshold
    return []


def _ranked_ids(rule: str, category_ids: Sequence[int], vendor_ids: Sequence[int]) -> list[int]:
    key = f"home:rank:{rule}:{','.join(map(str, sorted(category_ids)))}:{','.join(map(str, sorted(vendor_ids)))}"
    cached = cache.get(key)
    if cached is not None:
        return cached
    ids = _rank(rule, category_ids, vendor_ids)
    cache.set(key, ids, RANK_CACHE_SECONDS)
    return ids


def _hydrate(ids: Iterable[int]) -> list[Product]:
    ids = list(ids)
    if not ids:
        return []
    approved = Q(reviews__moderation_status=ModerationStatus.APPROVED)
    by_id = {
        p.pk: p
        for p in (
            Product.objects.marketplace().filter(pk__in=ids)
            .select_related("category", "brand", "vendor")
            .prefetch_related(_primary_image_prefetch(), _variants_prefetch())
            .only(*PLP_CARD_FIELDS)
            .annotate(average_rating=Avg("reviews__rating", filter=approved), review_count=Count("reviews", filter=approved))
        )
    }
    products = [by_id[i] for i in ids if i in by_id]          # keep the ranking order
    _decorate_homepage_rail_prices({"home": products})
    return products


def get_products_by_rule(
    *,
    rule: str,
    limit: int,
    category_ids: Sequence[int] = (),
    vendor_ids: Sequence[int] = (),
    product_ids: Sequence[int] = (),
    exclude_ids: Iterable[int] = (),
    viewer_key: str = "",
) -> list[Product]:
    """
    Products for one homepage section.

    Hand-picked ``product_ids`` win over any rule and keep their order. ``recently_viewed`` is the
    visitor's own history. Otherwise ``rule`` ranks the marketplace (cached ~2 minutes), restricted to
    ``category_ids`` / ``vendor_ids``. ``exclude_ids`` removes products shown in sections above.
    """
    exclude = set(exclude_ids)
    if product_ids:
        ids = [pid for pid in product_ids if pid not in exclude]
        if rule in ("under_50", "under_100") and ids:
            cap = 50 if rule == "under_50" else 100
            allowed = set(Product.objects.filter(pk__in=ids, base_price__lte=cap).values_list("pk", flat=True))
            ids = [pid for pid in ids if pid in allowed]
        return _hydrate(ids[:limit])
    if rule == "recently_viewed":
        if not viewer_key:
            return []
        viewed = [p for p in get_recently_viewed(viewer_key=viewer_key) if p.pk not in exclude]
        return viewed[:limit]
    ranked = [pid for pid in _ranked_ids(rule, tuple(category_ids), tuple(vendor_ids)) if pid not in exclude]
    return _hydrate(ranked[:limit])
