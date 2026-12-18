"""Data layer for the cms app — models only, no business logic."""

from __future__ import annotations

from django.core.validators import FileExtensionValidator
from django.db import models
from django.utils import timezone

from core.models import SEOModel, TimeStampedModel
from core.sanitize import clean_html


class HomepageSectionType(models.TextChoices):
    """
    Every homepage block type the Homepage Builder offers. To add one: an enum value here, a
    ``SectionSpec`` in ``cms/homepage_registry.py`` and a template in ``templates/cms/sections/``.
    """

    # --- marketplace introduction
    HERO_SLIDER = "hero_slider", "Hero banner"
    QUICK_NAVIGATION = "quick_navigation", "Quick navigation"
    BENEFITS = "benefits", "Marketplace benefits"
    SHOP_BY_CATEGORY = "shop_by_category", "Shop by category"
    SHOP_BY_SUBCATEGORY = "shop_by_subcategory", "Shop by subcategory"
    # --- offers and promotions
    TODAYS_DEALS = "todays_deals", "Today's deals"
    DEALS_FEATURED_ROW = "deals_featured_row", "Deals banner + featured stores"
    DEALS_UNDER_50 = "deals_under_50", "Best deals under AED 50"
    DEALS_UNDER_100 = "deals_under_100", "Best deals under AED 100"
    BIGGEST_DISCOUNTS = "biggest_discounts", "Biggest discounts"
    # --- product discovery
    BEST_SELLERS = "best_sellers", "Best sellers"
    NEW_ARRIVALS = "new_arrivals", "New arrivals"
    FEATURED_PRODUCTS = "featured_products", "Featured products"
    TOP_RATED_PRODUCTS = "top_rated_products", "Top rated products"
    CUSTOMER_FAVOURITES = "customer_favourites", "Customer favourites"
    RECENTLY_VIEWED = "recently_viewed", "Recently viewed"
    DISCOVER_TABS = "discover_tabs", "Discover products (category tabs)"
    CATEGORY_PRODUCTS = "category_products", "Category shopping"
    # --- vendors
    FEATURED_STORES = "featured_stores", "Featured stores"
    TOP_RATED_STORES = "top_rated_stores", "Top rated stores"
    NEW_STORES = "new_stores", "Recently joined stores"
    LOCAL_STORES = "local_stores", "Shop local UAE"
    POPULAR_COLLECTIONS = "popular_collections", "Popular collections"
    # --- engagement, trust and conversion
    REVIEWS = "reviews", "Customer reviews"
    MARKETING_FEATURES = "marketing_features", "Feature cards"
    WHY_ANNOOR = "why_annoor", "Why shop at AnNoor"
    BECOME_VENDOR = "become_vendor", "Become a vendor"
    APP_PROMO = "app_promo", "AnNoor mobile app"
    NEWSLETTER = "newsletter", "Newsletter subscription"
    HELP_SUPPORT = "help_support", "Help & support"


class SectionLayout(models.TextChoices):
    GRID = "grid", "Grid"
    CAROUSEL = "carousel", "Carousel"


class PublishableModel(models.Model):
    """Mixin for scheduled publishing."""

    is_published = models.BooleanField(default=False, db_index=True, verbose_name="Is published")
    publish_at = models.DateTimeField(
        null=True,
        blank=True,
        db_index=True,
        verbose_name="Publish at",
        help_text="Leave blank to publish immediately when is_published is checked.",
    )

    class Meta:
        abstract = True

    @property
    def is_live(self) -> bool:
        if not self.is_published:
            return False
        if self.publish_at and self.publish_at > timezone.now():
            return False
        return True


class HomepageSection(TimeStampedModel):
    """Configurable homepage section rendered via cms/sections/<type>.html partials."""

    section_type = models.CharField(
        max_length=40,
        choices=HomepageSectionType.choices,
        db_index=True,
        verbose_name="Section type",
    )
    title = models.CharField(max_length=200, blank=True, verbose_name="Title")
    title_ar = models.CharField(max_length=200, blank=True, default="", verbose_name="Title (Arabic)")
    display_order = models.PositiveIntegerField(
        default=0, db_index=True, verbose_name="Display order"
    )
    is_active = models.BooleanField(default=True, db_index=True, verbose_name="Is active")
    config = models.JSONField(default=dict, blank=True, verbose_name="Configuration")

    subtitle = models.CharField(max_length=200, blank=True, verbose_name="Subtitle")
    subtitle_ar = models.CharField(max_length=200, blank=True, default="", verbose_name="Subtitle (Arabic)")
    layout = models.CharField(max_length=10, choices=SectionLayout.choices, default=SectionLayout.GRID)
    item_limit = models.PositiveSmallIntegerField(
        null=True, blank=True, verbose_name="Items to show", help_text="Blank = the section type's default."
    )
    view_all_url = models.CharField(
        max_length=300, blank=True, verbose_name="View all link",
        help_text="Blank = the section type's default (for example the deals page). Use a site path such as /shop/?deals=1.",
    )
    rule = models.CharField(
        max_length=40, blank=True, verbose_name="Automatic selection rule",
        help_text="How products are chosen automatically. Blank = the section type's default.",
    )
    dedupe = models.BooleanField(
        default=True, verbose_name="Skip products already shown above",
        help_text="Keeps the same product from repeating in several sections.",
    )
    starts_at = models.DateTimeField(null=True, blank=True, verbose_name="Show from")
    ends_at = models.DateTimeField(null=True, blank=True, verbose_name="Show until")
    desktop_banner = models.ImageField(upload_to="cms/sections/", blank=True, verbose_name="Desktop banner")
    mobile_banner = models.ImageField(upload_to="cms/sections/", blank=True, verbose_name="Mobile banner")
    categories = models.ManyToManyField("catalog.Category", blank=True, related_name="homepage_sections")
    vendors = models.ManyToManyField("vendors.Vendor", blank=True, related_name="homepage_sections")
    products = models.ManyToManyField(
        "catalog.Product", blank=True, related_name="homepage_sections",
        help_text="Hand-picked products. When any are chosen they replace the automatic rule.",
    )

    class Meta:
        verbose_name = "Homepage section"
        verbose_name_plural = "Homepage sections"
        ordering = ["display_order", "id"]
        indexes = [
            models.Index(
                fields=["is_active", "display_order"],
                name="cms_hp_section_active_ord_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.get_section_type_display()} (#{self.display_order})"


class HeroSlide(TimeStampedModel):
    """A single hero banner slide backed by an uploaded photo or video file."""

    title = models.CharField(
        max_length=200,
        blank=True,
        verbose_name="Title",
        help_text="Shown over the banner when set. Also used as media alt text.",
    )
    title_ar = models.CharField(max_length=200, blank=True, default="", verbose_name="Title (Arabic)")
    image = models.ImageField(
        upload_to="cms/hero/images/",
        blank=True,
        verbose_name="Photo",
        help_text="Photo slide. Ignored when a video is uploaded. Note: All banners should have the same resolution.",
    )
    video = models.FileField(
        upload_to="cms/hero/videos/",
        blank=True,
        verbose_name="Video",
        validators=[FileExtensionValidator(["mp4", "webm", "ogg", "mov"])],
        help_text="Video slide (mp4/webm). Takes priority over the photo.",
    )
    poster = models.ImageField(
        upload_to="cms/hero/posters/",
        blank=True,
        verbose_name="Video poster",
        help_text="Still image shown while the video loads.",
    )
    display_order = models.PositiveIntegerField(
        default=0, db_index=True, verbose_name="Display order"
    )
    is_active = models.BooleanField(default=True, db_index=True, verbose_name="Is active")

    class Meta:
        ordering = ["display_order", "id"]
        verbose_name = "Hero slide"
        verbose_name_plural = "Hero slides"
        indexes = [
            models.Index(fields=["is_active", "display_order"], name="cms_hero_active_order_idx"),
        ]

    def __str__(self) -> str:
        return self.title or f"Hero slide #{self.pk}"

    @property
    def media_type(self) -> str:
        return "video" if self.video else "image"

    @property
    def media_src(self) -> str:
        if self.video:
            return self.video.url
        if self.image:
            return self.image.url
        return ""

    @property
    def poster_src(self) -> str:
        return self.poster.url if self.poster else ""


class BlogPost(TimeStampedModel, SEOModel, PublishableModel):
    """CMS blog article."""

    title = models.CharField(max_length=255)
    title_ar = models.CharField(max_length=255, blank=True, default="", verbose_name="Title (Arabic)")
    slug = SEOModel.slug_field()
    body = models.TextField()
    body_ar = models.TextField(blank=True, default="", verbose_name="Body (Arabic)")
    excerpt = models.TextField(blank=True)
    excerpt_ar = models.TextField(blank=True, default="", verbose_name="Excerpt (Arabic)")

    class Meta:
        ordering = ["-publish_at", "-created_at"]
        verbose_name = "Blog post"
        verbose_name_plural = "Blog posts"

    def __str__(self) -> str:
        return self.title

    def save(self, *args, **kwargs):
        self.body = clean_html(self.body)
        super().save(*args, **kwargs)

    def get_absolute_url(self) -> str:
        from django.urls import reverse

        return reverse("core:blog-detail", kwargs={"slug": self.slug})


class Page(TimeStampedModel, SEOModel, PublishableModel):
    """Static CMS page (About, Contact, etc.)."""

    title = models.CharField(max_length=255)
    title_ar = models.CharField(max_length=255, blank=True, default="", verbose_name="Title (Arabic)")
    slug = SEOModel.slug_field()
    body = models.TextField()
    body_ar = models.TextField(blank=True, default="", verbose_name="Body (Arabic)")

    class Meta:
        ordering = ["title"]
        verbose_name = "Page"
        verbose_name_plural = "Pages"

    def __str__(self) -> str:
        return self.title

    def save(self, *args, **kwargs):
        self.body = clean_html(self.body)
        super().save(*args, **kwargs)

    def get_absolute_url(self) -> str:
        from django.urls import reverse

        return reverse("core:page", kwargs={"slug": self.slug})


class FAQItem(TimeStampedModel, PublishableModel):
    """Frequently asked question."""

    question = models.CharField(max_length=255)
    question_ar = models.CharField(max_length=255, blank=True, default="", verbose_name="Question (Arabic)")
    answer = models.TextField()
    answer_ar = models.TextField(blank=True, default="", verbose_name="Answer (Arabic)")
    display_order = models.PositiveIntegerField(default=0, db_index=True)

    class Meta:
        ordering = ["display_order", "id"]
        verbose_name = "FAQ item"
        verbose_name_plural = "FAQ items"

    def save(self, *args, **kwargs):
        self.answer = clean_html(self.answer)
        super().save(*args, **kwargs)


class PolicyDocument(TimeStampedModel, SEOModel, PublishableModel):
    """Legal/policy document (privacy, terms, etc.)."""

    title = models.CharField(max_length=255)
    title_ar = models.CharField(max_length=255, blank=True, default="", verbose_name="Title (Arabic)")
    slug = SEOModel.slug_field()
    body = models.TextField()
    body_ar = models.TextField(blank=True, default="", verbose_name="Body (Arabic)")
    policy_type = models.CharField(max_length=40, db_index=True, default="general")
    version = models.CharField(max_length=20, default="1.0")
    effective_date = models.DateField(default=timezone.localdate)

    class Meta:
        ordering = ["title"]
        verbose_name = "Policy document"
        verbose_name_plural = "Policy documents"

    def save(self, *args, **kwargs):
        self.body = clean_html(self.body)
        super().save(*args, **kwargs)

    def get_absolute_url(self) -> str:
        from django.urls import reverse

        return reverse("core:policy", kwargs={"slug": self.slug})
