"""Data layer for the catalog app — models only, no business logic."""

from __future__ import annotations

import json
from decimal import Decimal
from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from core.models import TimeStampedModel
from core.sanitize import clean_html


class Category(TimeStampedModel):
    """Hierarchical product category tree."""

    name = models.CharField(
        max_length=120,
        verbose_name="Name",
        help_text="Display name of the category.",
    )
    name_ar = models.CharField(max_length=120, blank=True, default="", verbose_name="Name (Arabic)")
    slug = models.SlugField(
        max_length=120,
        unique=True,
        db_index=True,
        verbose_name="Slug",
        help_text="URL-friendly category identifier.",
    )
    meta_title = models.CharField(max_length=70, blank=True, verbose_name="Meta title")
    meta_description = models.CharField(max_length=160, blank=True, verbose_name="Meta description")
    og_image = models.ImageField(
        upload_to="seo/categories/",
        blank=True,
        null=True,
        verbose_name="Open Graph image",
    )
    description = models.TextField(
        blank=True,
        verbose_name="Description",
        help_text="Short intro shown under the category title on its listing page.",
    )
    description_ar = models.TextField(blank=True, default="", verbose_name="Description (Arabic)")
    icon_image = models.ImageField(
        upload_to="categories/icons/",
        blank=True,
        verbose_name="Tile image",
        help_text="Small transparent image shown on the homepage category tile (optional; a letter is shown without it).",
    )
    banner_image = models.ImageField(
        upload_to="categories/banners/",
        blank=True,
        verbose_name="Banner image",
        help_text="Wide promo banner shown at the top of the category page (optional).",
    )
    parent = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="children",
        verbose_name="Parent category",
        help_text="Parent node in the category tree; null for top-level.",
    )
    display_order = models.PositiveIntegerField(
        default=0,
        verbose_name="Display order",
        help_text="Lower values appear first in navigation.",
    )
    is_active = models.BooleanField(
        default=True,
        db_index=True,
        verbose_name="Is active",
        help_text="When False, category is hidden from the storefront.",
    )

    class Meta:
        verbose_name = "Category"
        verbose_name_plural = "Categories"
        ordering = ["display_order", "name"]
        indexes = [
            models.Index(fields=["is_active"], name="cat_category_is_active_idx"),
        ]

    def __str__(self) -> str:
        return self.name



class Brand(TimeStampedModel):
    """Product brand for filtering and brand pages."""

    name = models.CharField(max_length=120, verbose_name="Name")
    name_ar = models.CharField(max_length=120, blank=True, default="", verbose_name="Name (Arabic)")
    slug = models.SlugField(
        max_length=120,
        unique=True,
        db_index=True,
        verbose_name="Slug",
    )
    logo = models.ImageField(
        upload_to="brands/logos/",
        blank=True,
        verbose_name="Logo",
    )
    is_featured = models.BooleanField(
        default=False,
        db_index=True,
        verbose_name="Is featured",
        help_text="Featured brands appear on the homepage.",
    )

    class Meta:
        verbose_name = "Brand"
        verbose_name_plural = "Brands"
        indexes = [
            models.Index(fields=["is_featured"], name="cat_brand_is_featured_idx"),
        ]

    def __str__(self) -> str:
        return self.name



class SizeChart(TimeStampedModel):
    """Reusable size chart that can be assigned to multiple products."""

    name = models.CharField(
        max_length=120,
        verbose_name="Name",
        help_text="Internal name to identify the size chart (e.g., 'Men T-Shirts').",
    )
    content_html = models.TextField(
        blank=True,
        verbose_name="Content",
        help_text="Use the table tool to create your size chart grid.",
    )
    image = models.ImageField(
        upload_to="size_charts/",
        blank=True,
        null=True,
        verbose_name="Fallback Image",
        help_text="Optional fallback image. Used if no rich text content is provided.",
    )
    is_active = models.BooleanField(
        default=True,
        db_index=True,
        verbose_name="Is active",
        help_text="When False, size chart is hidden from the product selection dropdown.",
    )

    class Meta:
        verbose_name = "Size Chart"
        verbose_name_plural = "Size Charts"
        ordering = ["-created_at"]

    def save(self, *args, **kwargs):
        self.content_html = clean_html(self.content_html)
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return self.name



class Collection(TimeStampedModel):
    """
    A vendor-created grouping of that vendor's own products, shown on the vendor's storefront
    (e.g. "Summer sale", "New arrivals"). Categories, in contrast, are managed by the Super Admin
    and drive the central marketplace.
    """

    vendor = models.ForeignKey(
        "vendors.Vendor", on_delete=models.CASCADE, related_name="collections", verbose_name="Vendor"
    )
    name = models.CharField(max_length=120, verbose_name="Collection name")
    name_ar = models.CharField(max_length=120, blank=True, default="", verbose_name="Collection name (Arabic)")
    slug = models.SlugField(max_length=140, verbose_name="Slug")
    description = models.TextField(blank=True)
    description_ar = models.TextField(blank=True, default="", verbose_name="Description (Arabic)")
    image = models.ImageField(upload_to="collections/", blank=True, null=True)
    is_active = models.BooleanField(default=True, db_index=True)
    display_order = models.PositiveIntegerField(default=0)
    products = models.ManyToManyField("catalog.Product", related_name="collections", blank=True)

    class Meta:
        verbose_name = "Collection"
        verbose_name_plural = "Collections"
        ordering = ["display_order", "name"]
        constraints = [models.UniqueConstraint(fields=["vendor", "slug"], name="collection_unique_slug_per_vendor")]

    def __str__(self) -> str:
        return f"{self.vendor_id}:{self.name}"


class ApprovalStatus(models.TextChoices):
    PENDING = "pending", "Pending approval"
    APPROVED = "approved", "Approved"
    REJECTED = "rejected", "Rejected"


class ProductQuerySet(models.QuerySet):
    """Visibility-aware product queries shared by storefront, store pages and search."""

    def _sellable(self):
        return self.filter(
            models.Q(category__parent__isnull=True) | models.Q(category__parent__is_active=True),
            is_active=True,
            category__is_active=True,
            approval_status=ApprovalStatus.APPROVED,
            vendor__status="active",
            vendor__store_visible=True,
        )

    def marketplace(self):
        """Products shown in the central marketplace: the product flag, the vendor's own opt-in and the admin switch."""
        return self._sellable().filter(
            is_marketplace_visible=True,
            vendor__allow_marketplace_listing=True,
            vendor__marketplace_enabled=True,
        )

    def for_store(self, vendor):
        """Products shown on one vendor's own storefront."""
        return self._sellable().filter(is_store_visible=True, vendor=vendor)

    def publicly_visible(self):
        """Anything a customer may open directly (store-only products still have a PDP)."""
        return self._sellable().filter(models.Q(is_marketplace_visible=True) | models.Q(is_store_visible=True))


class Product(TimeStampedModel):
    """Core sellable product — highest read volume entity in the platform."""

    objects = ProductQuerySet.as_manager()

    vendor = models.ForeignKey(
        "vendors.Vendor",
        on_delete=models.PROTECT,
        related_name="products",
        verbose_name="Vendor",
        help_text="The vendor that owns this product. Staff uploads keep the vendor as owner.",
    )
    is_store_visible = models.BooleanField(
        default=True,
        db_index=True,
        verbose_name="Show in vendor storefront",
    )
    is_marketplace_visible = models.BooleanField(
        default=True,
        db_index=True,
        verbose_name="Show in central marketplace",
    )
    approval_status = models.CharField(
        max_length=10,
        choices=ApprovalStatus.choices,
        default=ApprovalStatus.APPROVED,
        db_index=True,
        verbose_name="Approval status",
    )
    rejection_reason = models.CharField(max_length=255, blank=True, verbose_name="Rejection reason")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="products_created",
        verbose_name="Created by",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="products_updated",
        verbose_name="Last updated by",
    )

    name = models.CharField(max_length=255, verbose_name="Name")
    name_ar = models.CharField(max_length=255, blank=True, default="", verbose_name="Name (Arabic)")
    slug = models.SlugField(
        max_length=255,
        unique=True,
        db_index=True,
        verbose_name="Slug",
    )
    sku = models.CharField(
        max_length=64,
        unique=True,
        db_index=True,
        verbose_name="SKU",
        help_text="Stock keeping unit identifier.",
    )
    hsn_code = models.CharField(
        max_length=255,
        blank=True,
        null=True,
        verbose_name="HSN Code",
        help_text="Harmonized System of Nomenclature code.",
    )
    category = models.ForeignKey(
        Category,
        on_delete=models.PROTECT,
        related_name="products",
        verbose_name="Category",
    )
    brand = models.ForeignKey(
        Brand,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="products",
        verbose_name="Brand",
    )
    size_chart = models.ForeignKey(
        SizeChart,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="products",
        verbose_name="Size Chart",
    )
    base_price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        verbose_name="Base price",
        help_text="Default price before variant deltas.",
    )
    mrp = models.DecimalField(max_digits=12, decimal_places=2, verbose_name="MRP")
    purchase_price = models.DecimalField(max_digits=12, decimal_places=2, verbose_name="Purchase Price")
    color = models.CharField(
        max_length=50,
        blank=True,
        db_index=True,
        verbose_name="Color",
        help_text="Primary color for PLP color-filter chips.",
    )
    is_active = models.BooleanField(
        default=True,
        db_index=True,
        verbose_name="Is active",
    )
    is_featured = models.BooleanField(
        default=False,
        db_index=True,
        verbose_name="Is featured",
    )
    is_bestseller = models.BooleanField(
        default=False,
        db_index=True,
        verbose_name="Is bestseller",
    )
    is_new_arrival = models.BooleanField(
        default=False,
        db_index=True,
        verbose_name="Is new arrival",
    )

    stock_quantity = models.PositiveIntegerField(
        default=0,
        verbose_name="Stock quantity",
    )
    meta_title = models.CharField(max_length=70, blank=True, verbose_name="Meta title")
    meta_title_ar = models.CharField(max_length=70, blank=True, default="", verbose_name="Meta title (Arabic)")
    meta_description = models.CharField(max_length=160, blank=True, verbose_name="Meta description")
    meta_description_ar = models.CharField(max_length=160, blank=True, default="", verbose_name="Meta description (Arabic)")
    og_image = models.ImageField(
        upload_to="seo/products/",
        blank=True,
        null=True,
        verbose_name="Open Graph image",
    )
    low_stock_threshold = models.PositiveIntegerField(
        default=5,
        verbose_name="Low stock threshold",
        help_text="Triggers low-stock alerts when stock falls at or below this value.",
    )

    #shipping dimensions
    weight = models.DecimalField(max_digits=8, decimal_places=3, null=True, blank=True, verbose_name="Weight (kg)", help_text="Weight in kilograms, used for courier booking.")
    length = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True, verbose_name="Length (cm)", help_text="Length in centimeters.")
    width = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True, verbose_name="Width (cm)", help_text="Width (breadth) in centimeters.")
    height = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True, verbose_name="Height (cm)", help_text="Height in centimeters.")

    class Meta:
        verbose_name = "Product"
        verbose_name_plural = "Products"
        indexes = [
            models.Index(
                fields=["is_active", "category_id"],
                name="cat_prod_active_category_idx",
            ),
            models.Index(
                fields=["is_active", "is_bestseller"],
                name="cat_prod_active_bestseller_idx",
            ),
            models.Index(fields=["is_active", "is_new_arrival"], name="cat_prod_active_new_idx"),
            models.Index(
                fields=["is_active", "is_featured"], name="cat_prod_featured_idx"
            ),
            models.Index(
                fields=["vendor", "is_active", "is_store_visible"],
                name="cat_prod_vendor_store_idx",
            ),
            models.Index(
                fields=["is_active", "is_marketplace_visible", "approval_status"],
                name="cat_prod_mkt_idx",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(base_price__gte=0, mrp__gte=0, purchase_price__gte=0),
                name="product_prices_non_negative",
            ),
        ]

    def __str__(self) -> str:
        return self.name

    def get_absolute_url(self) -> str:
        from django.urls import reverse

        return reverse("catalog:pdp", kwargs={"slug": self.slug})

    @property
    def is_in_stock(self) -> bool:
        """True when aggregate product stock is available."""
        return self.stock_quantity > 0

    @property
    def price(self):
        return self.base_price

    @price.setter
    def price(self, value):
        self.base_price = value

    @property
    def display_variant(self):
        """
        Return the admin-marked default variant when set. Otherwise, the first
        in-stock variant, for display on product cards (PLP/Home) and initial
        PDP loading. If all variants are out of stock, fallback to the first
        variant.
        """
        variants = self.variant_list if hasattr(self, "variant_list") else list(self.variants.all())
        if not variants:
            return None
        for v in variants:
            if v.is_default:
                return v
        for v in variants:
            if v.stock_quantity > 0:
                return v
        return variants[0]

    @property
    def effective_base_price(self):
        v = self.display_variant
        return v.base_price if (v and v.base_price is not None and v.base_price > 0) else self.base_price

    @property
    def effective_mrp(self):
        v = self.display_variant
        return v.mrp if (v and v.mrp is not None and v.mrp > 0) else self.mrp

    @property
    def effective_stock(self) -> int:
        """Stock of the variant shown on cards (or the product's own stock when it has no variants)."""
        variant = self.display_variant
        return variant.stock_quantity if variant is not None else self.stock_quantity

    @property
    def effective_low_stock_threshold(self) -> int:
        variant = self.display_variant
        threshold = getattr(variant, "low_stock_threshold", None) if variant is not None else None
        return threshold if threshold is not None else self.low_stock_threshold

    @property
    def discount_percent(self) -> int:
        """Whole-number % off the MRP (0 when the product is not discounted)."""
        mrp, price = self.effective_mrp, self.effective_base_price
        if not mrp or price is None:
            return 0
        mrp, price = Decimal(str(mrp)), Decimal(str(price))  # tolerate unsaved instances holding strings
        return int((mrp - price) / mrp * 100) if mrp > price else 0

    @property
    def quick_view_variants_json(self):
        variants = self.variant_list if hasattr(self, "variant_list") else list(self.variants.all())
        if not variants:
            return ""
        data = []
        for v in variants:
            eff_price = v.base_price if (v.base_price is not None and v.base_price > 0) else self.effective_base_price
            eff_mrp = v.mrp if (v.mrp is not None and v.mrp > 0) else self.effective_mrp
            discount = 0
            if eff_mrp and eff_mrp > eff_price:
                discount = int(((eff_mrp - eff_price) / eff_mrp) * 100)
            data.append({
                "id": str(v.pk),
                "name": v.name,
                "stock": v.stock_quantity,
                "thresh": getattr(v, "low_stock_threshold", self.low_stock_threshold),
                "price": str(eff_price),
                "mrp": str(eff_mrp) if (eff_mrp and eff_mrp > eff_price) else "",
                "discount": discount,
            })
        return json.dumps(data)


class VariantType(models.TextChoices):
    """Allowed product variant dimensions."""

    SIZE = "size", "Size"
    PACKAGING = "packaging", "Packaging"


class ProductVariant(TimeStampedModel):
    """Purchasable variant altering price and/or stock."""

    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name="variants",
        verbose_name="Product",
    )
    variant_type = models.CharField(
        max_length=50,
        verbose_name="Variant type",
    )
    name = models.CharField(max_length=120, verbose_name="Variant Name")
    name_ar = models.CharField(max_length=120, blank=True, default="", verbose_name="Variant name (Arabic)")
    base_price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
        verbose_name="Base price",
    )
    mrp = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
        verbose_name="MRP",
    )
    purchase_price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
        verbose_name="Purchase Price",
    )
    sku_suffix = models.CharField(
        max_length=32,
        blank=True,
        verbose_name="SKU suffix",
        help_text="Appended to the parent product SKU.",
    )
    stock_quantity = models.PositiveIntegerField(
        default=0,
        verbose_name="Stock quantity",
    )
    low_stock_threshold = models.PositiveIntegerField(
        default=5,
        verbose_name="Low stock threshold",
    )
    is_default = models.BooleanField(
        default=False,
        verbose_name="Default variant",
        help_text="Drives the product's displayed price/stock when variants exist.",
    )

    class Meta:
        verbose_name = "Product variant"
        verbose_name_plural = "Product variants"
        constraints = [
            models.UniqueConstraint(fields=["product", "variant_type", "name"], name="variant_unique_option_per_product"),
            models.UniqueConstraint(
                fields=["product", "sku_suffix"], condition=~models.Q(sku_suffix=""), name="variant_unique_sku_suffix_per_product"
            ),
            models.CheckConstraint(
                condition=models.Q(base_price__gte=0, mrp__gte=0, purchase_price__gte=0),
                name="variant_prices_non_negative",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.product.sku}-{self.sku_suffix}"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if self.product_id:
            total = self.product.variants.aggregate(total=models.Sum("stock_quantity"))["total"] or 0
            Product.objects.filter(pk=self.product_id).update(stock_quantity=total)

    def delete(self, *args, **kwargs):
        product_id = self.product_id
        res = super().delete(*args, **kwargs)
        if product_id:
            total = ProductVariant.objects.filter(product_id=product_id).aggregate(total=models.Sum("stock_quantity"))["total"] or 0
            Product.objects.filter(pk=product_id).update(stock_quantity=total)
        return res


class ProductImage(TimeStampedModel):
    """Gallery image for a product."""

    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name="images",
        verbose_name="Product",
    )
    image = models.ImageField(
        upload_to="products/images/",
        verbose_name="Image",
    )
    alt_text = models.CharField(
        max_length=255,
        blank=True,
        verbose_name="Alt text",
    )
    alt_text_ar = models.CharField(max_length=255, blank=True, default="", verbose_name="Alt text (Arabic)")
    display_order = models.PositiveIntegerField(
        default=0,
        verbose_name="Display order",
    )
    is_primary = models.BooleanField(
        default=False,
        db_index=True,
        verbose_name="Is primary",
        help_text="Primary image shown on PLP cards and homepage rails.",
    )

    class Meta:
        verbose_name = "Product image"
        verbose_name_plural = "Product images"
        ordering = ["display_order"]
        indexes = [
            models.Index(
                fields=["product", "is_primary"],
                name="cat_img_product_primary_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"Image for {self.product.slug}"


class ProductVideo(TimeStampedModel):
    """Hosted or external video for a product detail page."""

    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name="videos",
        verbose_name="Product",
    )
    video_url = models.URLField(verbose_name="Video URL")
    thumbnail = models.ImageField(
        upload_to="products/video_thumbs/",
        blank=True,
        verbose_name="Thumbnail",
    )

    class Meta:
        verbose_name = "Product video"
        verbose_name_plural = "Product videos"

    def __str__(self) -> str:
        return f"Video for {self.product.slug}"


class RelationType(models.TextChoices):
    """Types of product-to-product relationships."""

    RELATED = "related", "Related"
    FREQUENTLY_BOUGHT_TOGETHER = "fbt", "Frequently Bought Together"


class ProductRelation(TimeStampedModel):
    """Directed relationship between two products."""

    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name="relations",
        verbose_name="Product",
    )
    related_product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name="related_from",
        verbose_name="Related product",
    )
    relation_type = models.CharField(
        max_length=20,
        choices=RelationType.choices,
        verbose_name="Relation type",
    )

    class Meta:
        verbose_name = "Product relation"
        verbose_name_plural = "Product relations"
        unique_together = [("product", "related_product", "relation_type")]

    def __str__(self) -> str:
        return f"{self.product.slug} -> {self.related_product.slug} ({self.relation_type})"


class ModerationStatus(models.TextChoices):
    """Review moderation workflow states."""

    PENDING = "pending", "Pending"
    APPROVED = "approved", "Approved"
    REJECTED = "rejected", "Rejected"


class Review(TimeStampedModel):
    """Customer product review subject to moderation."""

    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name="reviews",
        verbose_name="Product",
    )
    customer = models.ForeignKey(
        "accounts.CustomerProfile",
        on_delete=models.CASCADE,
        related_name="reviews",
        verbose_name="Customer",
    )
    rating = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(5)],
        verbose_name="Rating",
    )
    title = models.CharField(max_length=200, verbose_name="Title")
    body = models.TextField(verbose_name="Body")
    is_verified_purchase = models.BooleanField(
        default=False,
        verbose_name="Verified purchase",
    )
    moderation_status = models.CharField(
        max_length=20,
        choices=ModerationStatus.choices,
        default=ModerationStatus.PENDING,
        db_index=True,
        verbose_name="Moderation status",
    )
    moderated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="moderated_reviews",
        verbose_name="Moderated by",
    )

    class Meta:
        verbose_name = "Review"
        verbose_name_plural = "Reviews"
        indexes = [
            models.Index(
                fields=["product", "moderation_status"],
                name="cat_review_product_mod_idx",
            ),
        ]
        constraints = [
            #one live (pending or approved) review per customer and product; a rejected one may be replaced
            models.UniqueConstraint(
                fields=["customer", "product"],
                condition=~models.Q(moderation_status="rejected"),
                name="cat_review_one_live_per_customer_product",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.rating}★ — {self.product.slug}"


class ReviewPhoto(TimeStampedModel):
    """Photo attached to a customer review."""

    review = models.ForeignKey(
        Review,
        on_delete=models.CASCADE,
        related_name="photos",
        verbose_name="Review",
    )
    image = models.ImageField(
        upload_to="reviews/photos/",
        verbose_name="Image",
    )

    class Meta:
        verbose_name = "Review photo"
        verbose_name_plural = "Review photos"

    def __str__(self) -> str:
        return f"Photo for review {self.review_id}"


class ProductSpecification(TimeStampedModel):
    """Specification key-value pair for a product."""

    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name="specifications",
        verbose_name="Product",
    )
    name = models.CharField(
        max_length=120,
        verbose_name="Specification Name",
        help_text="e.g., Weight, Dimensions, Battery Life, Voltage",
    )
    name_ar = models.CharField(max_length=120, blank=True, default="", verbose_name="Specification name (Arabic)")
    value = models.CharField(
        max_length=1024,
        verbose_name="Specification Value",
        help_text="e.g., 2.5 kg, 12V, Lithium-Ion",
    )
    value_ar = models.CharField(max_length=1024, blank=True, default="", verbose_name="Specification value (Arabic)")
    display_order = models.PositiveIntegerField(
        default=0,
        verbose_name="Display order",
        help_text="Lower values appear first.",
    )

    class Meta:
        verbose_name = "Product Specification"
        verbose_name_plural = "Product Specifications"
        ordering = ["display_order", "name"]
        unique_together = [("product", "name")]

    def __str__(self) -> str:
        return f"{self.product.name} - {self.name}: {self.value}"


class ProductDocument(TimeStampedModel):
    """Downloadable document/manual for a product."""

    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name="documents",
        verbose_name="Product",
    )
    title = models.CharField(
        max_length=150,
        verbose_name="Document Title",
        help_text="e.g., User Manual, Installation Guide, Warranty Details",
    )
    document_file = models.FileField(
        upload_to="products/documents/",
        verbose_name="Document File",
        help_text="PDF format manuals or brochures.",
    )
    display_order = models.PositiveIntegerField(
        default=0,
        verbose_name="Display order",
        help_text="Lower values appear first.",
    )

    class Meta:
        verbose_name = "Product Document"
        verbose_name_plural = "Product Documents"
        ordering = ["display_order", "title"]

    @property
    def filename(self) -> str:
        import os
        return os.path.basename(self.document_file.name) if self.document_file else ""

    def __str__(self) -> str:
        return f"{self.product.name} - {self.title}"


class HomePageProduct(TimeStampedModel):
    """Tracks products toggled to appear on the homepage."""

    product = models.OneToOneField(
        Product,
        on_delete=models.CASCADE,
        related_name="homepage_featured",
        verbose_name="Product",
    )
    is_shown = models.BooleanField(
        default=False,
        db_index=True,
        verbose_name="Is shown on home",
    )

    class Meta:
        verbose_name = "Home Page Product"
        verbose_name_plural = "Home Page Products"
        ordering = ["-updated_at"]

    def __str__(self) -> str:
        return f"{self.product.name} (Shown: {self.is_shown})"


class ReservationStatus(models.TextChoices):
    RESERVED = "reserved", "Reserved"
    COMMITTED = "committed", "Committed"
    RELEASED = "released", "Released"
    EXPIRED = "expired", "Expired"


class StockReservation(TimeStampedModel):
    """
    Temporary hold on inventory while a customer is in checkout (default 15 minutes).

    A reservation belongs to a checkout session until the order is placed, when it
    is committed and linked to the order. Expired rows stop counting immediately
    (availability ignores them) and are tidied by the periodic expiry task.
    """

    checkout_session = models.ForeignKey(
        "checkout.CheckoutSession",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="stock_reservations",
    )
    order = models.ForeignKey(
        "orders.Order",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="stock_reservations",
    )
    product = models.ForeignKey(
        "catalog.Product",
        on_delete=models.CASCADE,
        related_name="reservations",
    )
    variant = models.ForeignKey(
        "catalog.ProductVariant",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="reservations",
    )
    quantity = models.PositiveIntegerField(default=1)
    status = models.CharField(
        max_length=20,
        choices=ReservationStatus.choices,
        default=ReservationStatus.RESERVED,
        db_index=True,
    )
    expires_at = models.DateTimeField(db_index=True)

    class Meta:
        indexes = [
            models.Index(fields=["status", "expires_at"], name="res_status_exp_idx"),
            models.Index(fields=["product", "variant", "status"], name="res_target_status_idx"),
        ]
        constraints = [
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="reservation_quantity_positive"),
        ]
