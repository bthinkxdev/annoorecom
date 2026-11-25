"""The Homepage Builder's catalogue of section types.

One ``SectionSpec`` per ``HomepageSectionType``: what it is called in the builder, which template
renders it, what the admin may configure on it, and how it picks its content. The engine
(``cms.homepage_engine``) resolves a section by looking its spec up here, so adding a section type
means one enum value, one spec and one template.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from cms.models import HomepageSectionType as T

# what the builder form offers for a type
CATEGORIES, VENDORS, PRODUCTS, BANNERS, LAYOUT, RULE, LIMIT = (
    "categories", "vendors", "products", "banners", "layout", "rule", "limit",
)

# groups shown in the "Add section" picker, in this order
GROUPS = (
    ("intro", "Marketplace introduction"),
    ("offers", "Offers & promotions"),
    ("discovery", "Product discovery"),
    ("vendors", "Vendor discovery"),
    ("engagement", "Engagement & trust"),
    ("conversion", "Information & conversion"),
)

# automatic product selection rules (the labels are shown in the builder)
PRODUCT_RULES = {
    "best_sellers": "Best sellers (most units ordered in the last 90 days)",
    "new_arrivals": "Newest products",
    "featured": "Featured products (flagged by the admin)",
    "deals": "Discounted products (MRP above price)",
    "biggest_discounts": "Highest genuine discounts",
    "under_50": "Priced AED 50 or less",
    "under_100": "Priced AED 100 or less",
    "top_rated": "Top rated (approved reviews)",
    "favourites": "Most wishlisted",
    "recently_viewed": "Recently viewed by this visitor",
}


@dataclass(frozen=True)
class SectionSpec:
    type: str
    label: str
    group: str
    template: str
    kind: str                                  # products | stores | categories | subcategories | collections | reviews | static | hero | tabs | composite | category_blocks
    description: str = ""
    default_title: str = ""
    default_limit: int = 0
    default_rule: str = ""
    default_view_all: str = ""
    supports: frozenset = field(default_factory=frozenset)
    lazy_ok: bool = True                       # may be loaded after first paint
    rules: tuple = ()                          # rules the admin may choose between (products kind)


def _products(type_, label, group, rule, title, limit=10, view_all="/shop/", description=""):
    return SectionSpec(
        type=type_, label=label, group=group, template="cms/sections/products.html", kind="products",
        description=description, default_title=title, default_limit=limit, default_rule=rule, default_view_all=view_all,
        supports=frozenset({CATEGORIES, VENDORS, PRODUCTS, BANNERS, LAYOUT, RULE, LIMIT}), rules=tuple(PRODUCT_RULES),
    )


def _stores(type_, label, rule, title, limit=5, description=""):
    return SectionSpec(
        type=type_, label=label, group="vendors", template="cms/sections/stores.html", kind="stores",
        description=description, default_title=title, default_limit=limit, default_rule=rule, default_view_all="/stores/",
        supports=frozenset({VENDORS, BANNERS, LAYOUT, LIMIT}),
    )


def _static(type_, label, group, template, title="", description="", supports=(), lazy=True):
    return SectionSpec(
        type=type_, label=label, group=group, template=template, kind="static", description=description,
        default_title=title, supports=frozenset(supports), lazy_ok=lazy,
    )


REGISTRY: dict[str, SectionSpec] = {s.type: s for s in (
    # ---- marketplace introduction
    SectionSpec(T.HERO_SLIDER, "Hero banner", "intro", "cms/sections/hero.html", "hero", lazy_ok=False,
                description="Uploaded hero slides (Hero slides page) with three promo tiles from the top categories.",
                supports=frozenset({CATEGORIES})),
    _static(T.QUICK_NAVIGATION, "Quick navigation", "intro", "cms/sections/quick_navigation.html",
            description="Round shortcuts: All Categories, Stores, Deals, New Arrivals, Best Sellers (phone layout).", lazy=False),
    _static(T.BENEFITS, "Marketplace benefits", "intro", "cms/sections/benefits.html",
            description="Delivery, trusted vendors, secure shopping, cash on delivery and support.", lazy=False),
    SectionSpec(T.SHOP_BY_CATEGORY, "Shop by category", "intro", "cms/sections/categories.html", "categories",
                description="Category tiles. Pick categories, or leave empty for the top ones.", default_title="Shop by Category",
                default_limit=9, default_view_all="/shop/", supports=frozenset({CATEGORIES, LIMIT, BANNERS})),
    SectionSpec(T.SHOP_BY_SUBCATEGORY, "Shop by subcategory", "intro", "cms/sections/subcategories.html", "subcategories",
                description="Popular subcategories as chips. Pick parent categories, or leave empty for all.",
                default_title="Popular Subcategories", default_limit=12, default_view_all="/shop/",
                supports=frozenset({CATEGORIES, LIMIT})),
    # ---- offers and promotions
    _products(T.TODAYS_DEALS, "Today's deals", "offers", "deals", "Today's Deals", 10, "/shop/?deals=1",
              "Discounted products, best discount first."),
    SectionSpec(T.DEALS_FEATURED_ROW, "Deals banner + featured stores", "offers", "cms/sections/deals_featured_row.html",
                "composite", description="The 'Today's Deals' banner beside the featured stores.", default_title="Today's Deals",
                default_limit=5, default_view_all="/shop/?deals=1", supports=frozenset({VENDORS, LIMIT})),
    _products(T.DEALS_UNDER_50, "Best deals under AED 50", "offers", "under_50", "Best Deals Under AED 50", 10, "/shop/?max_price=50"),
    _products(T.DEALS_UNDER_100, "Best deals under AED 100", "offers", "under_100", "Best Deals Under AED 100", 10, "/shop/?max_price=100"),
    _products(T.BIGGEST_DISCOUNTS, "Biggest discounts", "offers", "biggest_discounts", "Biggest Discounts", 10, "/shop/?deals=1",
              "Products with the highest genuine discounts (at least 10% off the MRP)."),
    # ---- product discovery
    _products(T.BEST_SELLERS, "Best sellers", "discovery", "best_sellers", "Best Sellers", 10, "/shop/?bestseller=1",
              "Chosen from real orders; falls back to the admin's best-seller flag."),
    _products(T.NEW_ARRIVALS, "New arrivals", "discovery", "new_arrivals", "New Arrivals", 10, "/shop/?new_arrival=1"),
    _products(T.FEATURED_PRODUCTS, "Featured products", "discovery", "featured", "Featured Products", 10, "/shop/?featured=1"),
    _products(T.TOP_RATED_PRODUCTS, "Top rated products", "discovery", "top_rated", "Top Rated Products", 10, "/shop/",
              "Products with excellent approved reviews (a minimum number of reviews applies)."),
    _products(T.CUSTOMER_FAVOURITES, "Customer favourites", "discovery", "favourites", "Customer Favourites", 10, "/shop/",
              "Products customers have wishlisted most."),
    SectionSpec(T.RECENTLY_VIEWED, "Recently viewed", "discovery", "cms/sections/products.html", "products",
                description="This visitor's own browsing history. Hidden when there is none.", default_title="Recently Viewed",
                default_limit=10, default_rule="recently_viewed", supports=frozenset({LAYOUT, LIMIT}), rules=("recently_viewed",)),
    SectionSpec(T.DISCOVER_TABS, "Discover products (category tabs)", "discovery", "cms/sections/discover_tabs.html", "tabs",
                description="New products with category tabs that switch the grid.", default_title="Discover Products",
                default_limit=10, default_view_all="/shop/", supports=frozenset({CATEGORIES, LIMIT})),
    SectionSpec(T.CATEGORY_PRODUCTS, "Category shopping", "discovery", "cms/sections/category_blocks.html", "category_blocks",
                description="One product row per chosen category (Fashion, Electronics, Home, Beauty, Groceries, Kids, Sports, Automotive...). "
                            "Leave empty to use the first categories that have products.",
                default_title="", default_limit=5, default_rule="new_arrivals", supports=frozenset({CATEGORIES, LAYOUT, LIMIT, RULE, BANNERS}),
                rules=tuple(PRODUCT_RULES)),
    # ---- vendor discovery
    _stores(T.FEATURED_STORES, "Featured stores", "featured", "Featured Stores", 8),
    _stores(T.TOP_RATED_STORES, "Top rated stores", "top_rated", "Top Rated Stores", 8,
            "Stores ranked by their store rating."),
    _stores(T.NEW_STORES, "Recently joined stores", "newest", "New on AnNoor", 8),
    _stores(T.LOCAL_STORES, "Shop local UAE", "local", "Shop Local UAE", 8,
            "Stores in the visitor's chosen emirate; all UAE stores when none is chosen."),
    SectionSpec(T.POPULAR_COLLECTIONS, "Popular collections", "vendors", "cms/sections/collections.html", "collections",
                description="Collections created by vendors, most products first.", default_title="Popular Collections",
                default_limit=8, supports=frozenset({VENDORS, LIMIT})),
    # ---- engagement, trust and conversion
    SectionSpec(T.REVIEWS, "Customer reviews", "engagement", "cms/sections/reviews.html", "reviews",
                description="Recent approved customer reviews.", default_title="What customers say", default_limit=6,
                supports=frozenset({LIMIT})),
    _static(T.WHY_ANNOOR, "Why shop at AnNoor", "engagement", "cms/sections/why_annoor.html", "Shop from UAE's Trusted Sellers"),
    _static(T.MARKETING_FEATURES, "Feature cards", "engagement", "cms/sections/marketing_features.html",
            description="Custom cards (title, text, link) entered in the section's configuration."),
    _static(T.BECOME_VENDOR, "Become a vendor", "conversion", "cms/sections/become_vendor.html", "Sell on AnNoor",
            supports=(BANNERS,)),
    _static(T.APP_PROMO, "AnNoor mobile app", "conversion", "cms/sections/app_promo.html", "Get AnNoor App"),
    _static(T.NEWSLETTER, "Newsletter subscription", "conversion", "cms/sections/newsletter.html", "Stay in the loop"),
    SectionSpec(T.HELP_SUPPORT, "Help & support", "conversion", "cms/sections/help_support.html", "static",
                description="Top FAQs plus contact links.", default_title="Need help?", default_limit=4, supports=frozenset({LIMIT})),
)}


def spec_for(section_type: str) -> SectionSpec | None:
    return REGISTRY.get(section_type)


def grouped_specs() -> list[tuple[str, str, list[SectionSpec]]]:
    """[(group key, group label, [specs])] in picker order."""
    return [(key, label, [s for s in REGISTRY.values() if s.group == key]) for key, label in GROUPS]
