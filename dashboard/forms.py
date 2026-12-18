"""ModelForms used by the admin dashboard CRUD screens."""

from __future__ import annotations

from decimal import Decimal
from urllib.parse import urlparse

from django import forms
from django.db.models import Q
from django.utils.text import slugify

from accounts.models import CustomerProfile
from catalog.models import (
    Brand,
    Category,
    Product,
    ProductImage,
    ProductSpecification,
    ProductVariant,
    Review,
    SizeChart,
)
from cms.homepage_registry import PRODUCT_RULES
from cms.models import (
    BlogPost,
    FAQItem,
    HeroSlide,
    HomepageSection,
    HomepageSectionType,
    Page,
    PolicyDocument,
    SectionLayout,
)
from core.forms import ArabicFieldsMixin
from core.models import SiteSettings, Currency

from marketing.models import NewsletterSubscriber
from vendors.models import Vendor
from vendors.selectors import listed_vendors

_DATE = forms.DateInput(attrs={"type": "date"})
_DATETIME = forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M")
_TIME = forms.TimeInput(attrs={"type": "time"})


class SlugAutoMixin(forms.ModelForm):
    """Auto-populate an empty ``slug`` from ``name``/``title`` on save."""

    def clean(self):
        cleaned = super().clean()
        if "slug" in self.fields and not cleaned.get("slug"):
            source = cleaned.get("name") or cleaned.get("title")
            if source:
                cleaned["slug"] = slugify(source)
        return cleaned


def _sku_taken(sku: str, *, product_pk=None, variant_pk=None) -> bool:
    """Return True if ``sku`` is already used by another product or variant."""
    return (
        Product.objects.filter(sku__iexact=sku).exclude(pk=product_pk).exists()
        or ProductVariant.objects.filter(sku_suffix__iexact=sku).exclude(pk=variant_pk).exists()
    )


class ProductForm(ArabicFieldsMixin, SlugAutoMixin):
    class Meta:
        model = Product
        fields = [
            "vendor",
            "is_store_visible",
            "is_marketplace_visible",
            "approval_status",
            "name",
            "name_ar",
            "slug",
            "sku",
            "hsn_code",
            "category",
            "brand",
            "size_chart",
            "base_price",
            "mrp",
            "purchase_price",

            "color",
            "stock_quantity",
            "low_stock_threshold",
            "is_active",
            "is_featured",
            "is_bestseller",
            "is_new_arrival",
            "meta_title",
            "meta_title_ar",
            "meta_description",
            "meta_description_ar",
            "og_image",
            "weight",
            "length",
            "width",
            "height",
        ]
        error_messages = {
            "name": {"required": "Product name is required."},
            "sku": {"required": "SKU is required."},
            "category": {"required": "Category is required."},
            "base_price": {"required": "Base price is required."},
            "mrp": {"required": "MRP is required."},
            "purchase_price": {"required": "Purchase price is required."},
            "stock_quantity": {"required": "Stock quantity is required."},
        }

    #fields a vendor must not control: ownership, approval, and homepage curation
    VENDOR_HIDDEN_FIELDS = ("vendor", "approval_status", "is_featured", "is_bestseller", "is_new_arrival")

    def __init__(self, *args, vendor_mode: bool = False, vendor=None, **kwargs):
        super().__init__(*args, **kwargs)
        from vendors.models import Vendor

        if vendor_mode:
            for name in self.VENDOR_HIDDEN_FIELDS:
                self.fields.pop(name, None)
            #vendors place their product into their own collections (never anyone else's)
            from catalog.models import Collection

            self.fields["collections"] = forms.ModelMultipleChoiceField(
                queryset=Collection.objects.filter(vendor=vendor) if vendor is not None else Collection.objects.none(),
                required=False,
                widget=forms.CheckboxSelectMultiple,
                label="Store collections",
                initial=list(self.instance.collections.values_list("pk", flat=True)) if self.instance.pk else [],
            )
        else:
            self.fields["vendor"].queryset = Vendor.objects.order_by("store_name")
            self.fields["vendor"].empty_label = "Select vendor"
            self.fields["approval_status"].required = False
        from django.db.models import Q
        qs = SizeChart.objects.filter(is_active=True)
        if self.instance and self.instance.pk and self.instance.size_chart_id:
            qs = SizeChart.objects.filter(Q(is_active=True) | Q(pk=self.instance.size_chart_id))
        self.fields["size_chart"].queryset = qs.order_by("name")
        self.fields["size_chart"].empty_label = "No Size Chart"
        self.fields["slug"].required = False
        self.fields["hsn_code"].required = False
        self.fields["base_price"].required = False
        self.fields["mrp"].required = False
        self.fields["purchase_price"].required = False
        self.fields["stock_quantity"].required = False
        self.fields["low_stock_threshold"].required = False

    def clean_sku(self):
        sku = (self.cleaned_data.get("sku") or "").strip()
        if sku and _sku_taken(sku, product_pk=self.instance.pk):
            raise forms.ValidationError("This SKU is not available. Please enter a different SKU.")
        return sku

    def clean(self):
        cleaned = super().clean()
        for field in ["base_price", "mrp", "purchase_price", "stock_quantity", "low_stock_threshold"]:
            if cleaned.get(field) is None:
                cleaned[field] = 0
        return cleaned


class CategoryForm(ArabicFieldsMixin, SlugAutoMixin):
    class Meta:
        model = Category
        fields = [
            "name",
            "name_ar",
            "slug",
            "parent",
            "description",
            "description_ar",
            "icon_image",
            "banner_image",
            "display_order",
            "is_active",
            "meta_title",
            "meta_description",
            "og_image",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["slug"].required = False
        self.fields["description"].widget.attrs["rows"] = 3



class BrandForm(ArabicFieldsMixin, SlugAutoMixin):
    class Meta:
        model = Brand
        fields = ["name", "name_ar", "slug", "logo", "is_featured"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["slug"].required = False


class SizeChartForm(forms.ModelForm):
    class Meta:
        model = SizeChart
        fields = ["name", "content_html", "image", "is_active"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["content_html"].widget.attrs["class"] = "tinymce-editor"
        self.fields["content_html"].widget.attrs["style"] = "visibility: hidden; height: 300px;"


class ReviewForm(forms.ModelForm):
    class Meta:
        model = Review
        fields = ["moderation_status"]


class ProductVariantForm(ArabicFieldsMixin, forms.ModelForm):
    class Meta:
        model = ProductVariant
        fields = ["variant_type", "name", "name_ar", "base_price", "mrp", "purchase_price", "sku_suffix", "stock_quantity", "low_stock_threshold", "is_default"]
        widgets = {
            "variant_type": forms.TextInput(attrs={
                "list": "variant-type-list",
                "class": "form-control",
                "placeholder": "e.g. Size, Packaging, Color"
            }),
        }
        error_messages = {
            "variant_type": {"required": "Variant type is required."},
            "name": {"required": "Name is required."},
            "base_price": {"required": "Base price is required."},
            "mrp": {"required": "MRP is required."},
            "purchase_price": {"required": "Purchase price is required."},
            "stock_quantity": {"required": "Stock quantity is required."},
            "low_stock_threshold": {"required": "Low stock threshold is required."},
        }

    def has_changed(self):
        """
        A row counts as "touched" if any field was submitted with a non-blank
        value — deliberately not deferring to the default has_changed(), which
        compares against the new instance's own field defaults (stock_quantity
        0, low_stock_threshold 5) and so would call an explicitly-filled-in row
        matching those defaults "unchanged", silently dropping it.
        """
        for name in self.fields:
            prefixed_name = self.add_prefix(name)
            val = self.data.get(prefixed_name)
            if val not in (None, ""):
                return True
        return False

class ProductVariantInlineFormSet(forms.BaseInlineFormSet):
    """
    Cross-row validation that a single form can't do on its own: dedupe
    variant_type casing within a product, reject SKU-suffix collisions, and
    enforce at most one default variant. Deliberately application-level only
    (no DB constraint/migration) so it can't fail against any duplicate/blank
    data already sitting in production.
    """

    def clean(self):
        super().clean()
        if any(self.errors):
            return

        #a product being created is unsaved and has no existing variants to
        #collide with; filtering by it would raise ValueError.
        existing_variants = (
            ProductVariant.objects.filter(product=self.instance)
            if self.instance.pk
            else ProductVariant.objects.none()
        )
        seen_types: dict[str, str] = {}
        seen_skus: dict[str, int] = {}
        main_sku = (self.data.get("sku") or getattr(self.instance, "sku", "") or "").strip().lower()
        default_count = 0

        for form in self.forms:
            if not getattr(form, "cleaned_data", None) or form.cleaned_data.get("DELETE"):
                continue

            variant_type = (form.cleaned_data.get("variant_type") or "").strip()
            if variant_type:
                key = variant_type.lower()
                canonical = seen_types.get(key)
                if canonical is None:
                    existing = existing_variants.filter(
                        variant_type__iexact=variant_type
                    ).exclude(pk=form.instance.pk).first()
                    canonical = existing.variant_type if existing else variant_type
                    seen_types[key] = canonical
                form.cleaned_data["variant_type"] = canonical
                form.instance.variant_type = canonical

            sku_suffix = (form.cleaned_data.get("sku_suffix") or "").strip()
            if sku_suffix:
                key = sku_suffix.lower()
                if key == main_sku or key in seen_skus or _sku_taken(
                    sku_suffix, product_pk=self.instance.pk, variant_pk=form.instance.pk
                ):
                    form.add_error("sku_suffix", "This SKU is not available. Please enter a different SKU.")
                else:
                    seen_skus[key] = 1

            if form.cleaned_data.get("is_default"):
                default_count += 1
                if default_count > 1:
                    form.add_error("is_default", "Only one variant can be marked as default.")

ProductVariantFormSet = forms.inlineformset_factory(
    Product,
    ProductVariant,
    form=ProductVariantForm,
    formset=ProductVariantInlineFormSet,
    extra=0,
    can_delete=True,
)

class ProductImageForm(ArabicFieldsMixin, forms.ModelForm):
    class Meta:
        model = ProductImage
        fields = ["image", "alt_text", "alt_text_ar", "display_order", "is_primary"]
        error_messages = {
            "image": {"required": "Image file is required."},
            "alt_text": {"required": "Alt text is required."},
            "display_order": {"required": "Display order is required."},
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        #phones offer the camera or the gallery; the server still validates the real image content
        self.fields["image"].widget.attrs["accept"] = "image/*"

ProductImageFormSet = forms.inlineformset_factory(
    Product,
    ProductImage,
    form=ProductImageForm,
    extra=0,
    can_delete=True,
)
class ProductSpecificationForm(ArabicFieldsMixin, forms.ModelForm):
    class Meta:
        model = ProductSpecification
        fields = ["name", "name_ar", "value", "value_ar", "display_order"]
        error_messages = {
            "name": {"required": "Specification name is required."},
            "value": {"required": "Value is required."},
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["display_order"].required = False
        if not self.instance.pk:
            self.initial["display_order"] = None

    def clean_display_order(self):
        val = self.cleaned_data.get("display_order")
        return val if val is not None else 0


ProductSpecificationFormSet = forms.inlineformset_factory(
    Product,
    ProductSpecification,
    form=ProductSpecificationForm,
    extra=0,
    can_delete=True,
)


class CustomerProfileForm(forms.ModelForm):
    class Meta:
        model = CustomerProfile
        fields = [
            "phone",
            "phone_verified",
            "notify_via_email",
            "notify_via_sms",
            "notify_via_whatsapp",
        ]








class NewsletterSubscriberForm(forms.ModelForm):
    class Meta:
        model = NewsletterSubscriber
        fields = ["email", "is_active"]


_BANNER_MAX_BYTES = 3 * 1024 * 1024
_BANNER_TYPES = {"image/jpeg", "image/png", "image/webp"}
_MAX_FEATURE_CARDS = 12


def clean_site_link(value: str, label: str = "Link") -> str:
    """A site path ('/shop/?deals=1') or an https:// URL; anything else (javascript:, data:, //host, http:) is rejected."""
    value = (value or "").strip()
    if not value:
        return ""
    if any(ch.isspace() for ch in value) or "\\" in value:
        raise forms.ValidationError(f"{label} must not contain spaces or backslashes.")
    if value.startswith("/") and not value.startswith("//"):
        return value
    if value.startswith("https://") and urlparse(value).netloc:
        return value
    raise forms.ValidationError(f"{label} must be a site path starting with '/' (for example /shop/) or a full https:// address.")


class HomepageSectionForm(ArabicFieldsMixin, forms.ModelForm):
    """
    Create/edit one homepage section. Only the controls the section type supports (see
    ``cms.homepage_registry``) are present; everything else keeps the instance's stored value.
    """

    layout = forms.ChoiceField(choices=SectionLayout.choices, label="Layout", initial=SectionLayout.GRID)
    item_limit = forms.IntegerField(
        min_value=1, max_value=24, required=False, label="Items to show", help_text="1 to 24. Blank uses the section default.",
    )
    rule = forms.ChoiceField(
        required=False, label="Automatic selection rule",
        help_text="Used to pick products automatically. Hand-picked products below override this rule.",
    )
    categories = forms.ModelMultipleChoiceField(queryset=Category.objects.none(), required=False, label="Categories")
    vendors = forms.ModelMultipleChoiceField(queryset=Vendor.objects.none(), required=False, label="Stores")
    products = forms.ModelMultipleChoiceField(
        queryset=Product.objects.none(), required=False, widget=forms.MultipleHiddenInput, label="Hand-picked products",
        help_text="When any product is chosen it replaces the automatic rule.",
    )
    cards_text = forms.CharField(
        required=False, widget=forms.Textarea(attrs={"rows": 6}), label="Feature cards",
        help_text="One card per line: Title | Text | Link (the text and link are optional). Up to 12 cards.",
    )

    class Meta:
        model = HomepageSection
        fields = [
            "title", "title_ar", "subtitle", "subtitle_ar", "is_active", "starts_at", "ends_at", "view_all_url", "dedupe",
            "categories", "vendors", "products", "desktop_banner", "mobile_banner", "layout", "item_limit", "rule",
        ]
        widgets = {
            "starts_at": _DATETIME,
            "ends_at": _DATETIME,
            "desktop_banner": forms.ClearableFileInput(attrs={"accept": "image/jpeg,image/png,image/webp"}),
            "mobile_banner": forms.ClearableFileInput(attrs={"accept": "image/jpeg,image/png,image/webp"}),
        }

    def __init__(self, *args, spec, **kwargs):
        super().__init__(*args, **kwargs)
        self.spec = spec
        supports = spec.supports
        self.fields["title"].widget.attrs["placeholder"] = spec.default_title
        self.fields["view_all_url"].widget.attrs["placeholder"] = spec.default_view_all
        self.fields["starts_at"].input_formats = self.fields["ends_at"].input_formats = ["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"]

        if "categories" in supports:
            qs = Category.objects.filter(is_active=True)
            if spec.type == HomepageSectionType.SHOP_BY_SUBCATEGORY:
                qs = qs.filter(parent__isnull=False)
            self.fields["categories"].queryset = qs.order_by("name")
        if "vendors" in supports:
            self.fields["vendors"].queryset = listed_vendors().order_by("store_name")
        if "products" in supports:
            current = list(self.instance.products.values_list("pk", flat=True)) if self.instance.pk else []
            self.fields["products"].queryset = Product.objects.filter(
                Q(pk__in=Product.objects.marketplace().values("pk")) | Q(pk__in=current)
            )
        if "rule" in supports:
            default = PRODUCT_RULES.get(spec.default_rule, spec.default_rule)
            self.fields["rule"].choices = [("", f"Section default: {default}")] + [(r, PRODUCT_RULES[r]) for r in spec.rules]
        if "limit" in supports and spec.default_limit:
            self.fields["item_limit"].widget.attrs["placeholder"] = str(spec.default_limit)
        if spec.type == HomepageSectionType.MARKETING_FEATURES:
            lines = [
                " | ".join(c.get(k, "") for k in ("title", "text", "url"))
                for c in (self.instance.config or {}).get("cards", [])
                if isinstance(c, dict)
            ]
            self.initial.setdefault("cards_text", "\n".join(lines))

        keep = {"title", "title_ar", "subtitle", "subtitle_ar", "is_active", "starts_at", "ends_at", "view_all_url", "dedupe"}
        if spec.kind not in ("products", "tabs", "category_blocks"):
            keep.discard("dedupe")
        if spec.type == HomepageSectionType.HERO_SLIDER or (spec.kind in ("reviews", "static") and spec.type != HomepageSectionType.MARKETING_FEATURES):
            keep.discard("view_all_url")
        for key, names in (
            ("categories", {"categories"}), ("vendors", {"vendors"}), ("products", {"products"}),
            ("banners", {"desktop_banner", "mobile_banner"}), ("layout", {"layout"}), ("limit", {"item_limit"}), ("rule", {"rule"}),
        ):
            if key in supports:
                keep |= names
        if spec.type == HomepageSectionType.MARKETING_FEATURES:
            keep.add("cards_text")
        for name in [n for n in self.fields if n not in keep]:
            del self.fields[name]

        for name, field in self.fields.items():
            widget = field.widget
            if widget.is_hidden:
                continue
            kind = widget.__class__.__name__.lower()
            css = "form-check-input" if "checkbox" in kind else "form-select" if "select" in kind else "form-control"
            widget.attrs["class"] = f"{widget.attrs.get('class', '')} {css}".strip()
        if "categories" in self.fields:
            self.fields["categories"].widget.attrs["size"] = 8
        if "vendors" in self.fields:
            self.fields["vendors"].widget.attrs["size"] = 8

    # ---- validation
    def clean_view_all_url(self):
        return clean_site_link(self.cleaned_data.get("view_all_url"), "The view-all link")

    def clean_rule(self):
        rule = self.cleaned_data.get("rule") or ""
        if rule and rule not in self.spec.rules:
            raise forms.ValidationError("This rule is not available for this section type.")
        return rule

    def _clean_banner(self, name):
        image = self.cleaned_data.get(name)
        if image and hasattr(image, "content_type"):  # a fresh upload (not the stored file or a clear)
            if image.size > _BANNER_MAX_BYTES:
                raise forms.ValidationError("The banner must be 3 MB or smaller.")
            if image.content_type not in _BANNER_TYPES:
                raise forms.ValidationError("Upload a JPEG, PNG or WebP image.")
        return image

    def clean_desktop_banner(self):
        return self._clean_banner("desktop_banner")

    def clean_mobile_banner(self):
        return self._clean_banner("mobile_banner")

    def clean_cards_text(self):
        cards = []
        for raw in (self.cleaned_data.get("cards_text") or "").splitlines():
            if not raw.strip():
                continue
            parts = [p.strip() for p in raw.split("|")]
            if len(parts) > 3 or not parts[0]:
                raise forms.ValidationError(f"Use the format Title | Text | Link on every line (check: {raw.strip()[:60]}).")
            title, text, url = (parts + ["", ""])[:3]
            cards.append({"title": title[:120], "text": text[:300], "url": clean_site_link(url, f"The link for '{title[:30]}'")})
        if len(cards) > _MAX_FEATURE_CARDS:
            raise forms.ValidationError(f"At most {_MAX_FEATURE_CARDS} cards.")
        self.cards = cards
        return self.cleaned_data.get("cards_text")

    def clean(self):
        cleaned = super().clean()
        start, end = cleaned.get("starts_at"), cleaned.get("ends_at")
        if start and end and end <= start:
            self.add_error("ends_at", "The end date must be after the start date.")
        if self.spec.type in ("deals_under_50", "deals_under_100") and cleaned.get("products"):
            cap = 50 if self.spec.type == "deals_under_50" else 100
            if cleaned["products"].filter(base_price__gt=cap).exists():
                self.add_error("products", f"Only products priced at or below AED {cap} can be selected.")
        return cleaned

    # ---- helpers
    def selected_products(self):
        """Chosen products for the chips: posted order when bound, otherwise the stored ones."""
        if "products" not in self.fields:
            return []
        if self.is_bound:
            ids = [int(v) for v in self.data.getlist("products") if str(v).isdigit()]
        else:
            ids = list(self.instance.products.values_list("pk", flat=True)) if self.instance.pk else []
        found = {p.pk: p for p in Product.objects.filter(pk__in=ids).only("pk", "name", "sku")}
        return [found[i] for i in dict.fromkeys(ids) if i in found]

    def save(self, commit=True):
        instance = super().save(commit=False)
        if "cards_text" in self.fields:
            config = dict(instance.config or {})
            if self.cards:
                config["cards"] = self.cards
            else:
                config.pop("cards", None)
            instance.config = config
        if commit:
            instance.save()
            self.save_m2m()
        return instance


class HeroSlideForm(ArabicFieldsMixin, forms.ModelForm):
    class Meta:
        model = HeroSlide
        fields = ["title", "title_ar", "image", "video", "poster", "display_order", "is_active"]

    def clean_image(self):
        image = self.cleaned_data.get("image")
        if image:
            from django.core.files.images import get_image_dimensions
            width, height = get_image_dimensions(image)
            
            # Enforce approximately 2:1 aspect ratio, allowing a small tolerance limit
            aspect_ratio = width / height
            if not (1.95 <= aspect_ratio <= 2.05):
                raise forms.ValidationError(
                    f"Banner image must have approximately a 2:1 aspect ratio. "
                    f"Uploaded image is {width}x{height}."
                )
            
            #enforce a minimum resolution for quality
            if width < 1000:
                raise forms.ValidationError(
                    f"Banner image must be at least 1000px wide for good quality. Uploaded image is {width}px wide."
                )
                
        return image

    def clean_poster(self):
        poster = self.cleaned_data.get("poster")
        if poster:
            from django.core.files.images import get_image_dimensions
            width, height = get_image_dimensions(poster)
            
            if width != height * 2:
                raise forms.ValidationError(
                    f"Poster image must have exactly a 2:1 aspect ratio. Uploaded image is {width}x{height}."
                )
            
            if width < 1200:
                raise forms.ValidationError(
                    f"Poster image must be at least 1200px wide. Uploaded image is {width}px wide."
                )
                
        return poster


class BlogPostForm(ArabicFieldsMixin, SlugAutoMixin):
    class Meta:
        model = BlogPost
        fields = [
            "title",
            "title_ar",
            "slug",
            "excerpt",
            "excerpt_ar",
            "body",
            "body_ar",
            "is_published",
            "publish_at",
            "meta_title",
            "meta_description",
            "og_image",
        ]
        widgets = {"publish_at": _DATETIME}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["slug"].required = False


class PageForm(ArabicFieldsMixin, SlugAutoMixin):
    class Meta:
        model = Page
        fields = [
            "title",
            "title_ar",
            "slug",
            "body",
            "body_ar",
            "is_published",
            "publish_at",
            "meta_title",
            "meta_description",
            "og_image",
        ]
        widgets = {"publish_at": _DATETIME}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["slug"].required = False


class FAQItemForm(ArabicFieldsMixin, forms.ModelForm):
    class Meta:
        model = FAQItem
        fields = ["question", "question_ar", "answer", "answer_ar", "display_order", "is_published", "publish_at"]
        widgets = {"publish_at": _DATETIME}


class PolicyDocumentForm(ArabicFieldsMixin, SlugAutoMixin):
    class Meta:
        model = PolicyDocument
        fields = [
            "title",
            "title_ar",
            "slug",
            "policy_type",
            "version",
            "effective_date",
            "body",
            "body_ar",
            "is_published",
            "publish_at",
            "meta_title",
            "meta_description",
            "og_image",
        ]
        widgets = {
            "publish_at": _DATETIME,
            "effective_date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "body": forms.Textarea(attrs={"rows": 22}),
        }
        help_texts = {
            "body": "HTML. Each <h2> heading becomes a numbered section on the policy page.",
            "version": "Shown on the policy page, e.g. 1.0 or 2.1.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["slug"].required = False








class SiteSettingsForm(forms.ModelForm):
    default_currency = forms.ModelChoiceField(
        queryset=Currency.objects.all(),
        required=False,
        empty_label="--- Select Default Currency ---",
        help_text="Select the store's default currency."
    )

    field_order = [
        "site_name",
        "logo",
        "primary_color",
        "secondary_color",
        "font_family",
        "facebook_url",
        "instagram_url",
        "twitter_url",
        "contact_phone",
        "whatsapp_number",
        "contact_email",
        "order_notification_email",
        "default_currency",
        "legal_name",
        "trade_license_no",
        "business_address",
        "vat_rate_percent",
        "vat_trn",
        "cod_enabled",
        "card_enabled",
        "reservation_minutes",
        "vendor_registration_open",
        "meta_pixel_id",
        "meta_capi_access_token",
        "clear_meta_capi_access_token",
    ]

    clear_meta_capi_access_token = forms.BooleanField(
        required=False,
        label="Remove the saved access token",
    )

    class Meta:
        model = SiteSettings
        fields = [
            "site_name",
            "logo",
            "primary_color",
            "secondary_color",
            "font_family",
            "facebook_url",
            "instagram_url",
            "twitter_url",
            "contact_phone",
            "whatsapp_number",
            "contact_email",
            "order_notification_email",
            "legal_name",
            "trade_license_no",
            "business_address",
            "vat_rate_percent",
            "vat_trn",
            "cod_enabled",
            "card_enabled",
            "reservation_minutes",
            "vendor_registration_open",
                "meta_pixel_id",
            "meta_capi_access_token",
        ]
        labels = {
            "contact_email": "Email",
            "vat_rate_percent": "VAT rate (%)",
            "order_notification_email": "New Order Notification Email",
            "whatsapp_number": "WhatsApp number",
        }
        widgets = {
            #never echo the stored token back into the page source
            "meta_capi_access_token": forms.PasswordInput(render_value=False, attrs={"autocomplete": "off"}),
        }

    def clean_meta_pixel_id(self):
        value = self.cleaned_data.get("meta_pixel_id", "").strip()
        if value and not value.isdigit():
            raise forms.ValidationError("Pixel ID must contain digits only.")
        return value

    def clean(self):
        cleaned = super().clean()
        #runs after every field is cleaned (the clear checkbox is declared after the token).
        #A blank token means "unchanged" — the field is a write-only password input.
        token = (cleaned.get("meta_capi_access_token") or "").strip()
        if cleaned.get("clear_meta_capi_access_token"):
            token = ""
        elif not token:
            token = self.instance.meta_capi_access_token
        cleaned["meta_capi_access_token"] = token
        return cleaned

    @staticmethod
    def _clean_phone(value: str) -> str:
        value = (value or "").strip()
        digits = [ch for ch in value if ch.isdigit()]
        if value and (
            not 7 <= len(digits) <= 15
            or any(not (ch.isdigit() or ch in "+ -()") for ch in value)
            or "+" in value[1:]
        ):
            raise forms.ValidationError("Enter a valid phone number with country code, e.g. +971501234567.")
        return value

    def clean_contact_phone(self):
        return self._clean_phone(self.cleaned_data.get("contact_phone"))

    def clean_whatsapp_number(self):
        return self._clean_phone(self.cleaned_data.get("whatsapp_number"))

    def clean_vat_rate_percent(self):
        rate = self.cleaned_data.get("vat_rate_percent")
        if rate is None or rate < 0 or rate > 100:
            raise forms.ValidationError("VAT rate must be between 0 and 100.")
        return rate

    def clean_reservation_minutes(self):
        minutes = self.cleaned_data.get("reservation_minutes")
        if not minutes or minutes < 1 or minutes > 120:
            raise forms.ValidationError("Enter between 1 and 120 minutes.")
        return minutes

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.meta_capi_access_token:
            self.fields["meta_capi_access_token"].help_text = (
                "A token is saved. Leave blank to keep it, or enter a new one to replace it."
            )
        default_curr = Currency.objects.filter(is_default=True).first()
        if default_curr:
            self.fields["default_currency"].initial = default_curr.pk
        for field_name, field in self.fields.items():
            if field_name != "logo":
                if "class" in field.widget.attrs:
                    field.widget.attrs["class"] += " form-control"
                else:
                    field.widget.attrs["class"] = "form-control"

    def save(self, commit=True):
        instance = super().save(commit)
        new_default = self.cleaned_data.get("default_currency")
        if new_default:
            Currency.objects.update(is_default=False)
            new_default.is_default = True
            new_default.save()
            from core.selectors import invalidate_default_currency_cache
            invalidate_default_currency_cache()
        return instance


class OrderStatusForm(forms.Form):
    """Free-standing form for applying an order status transition."""

    new_status = forms.ChoiceField(choices=[])
    note = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 2}))

    def __init__(self, *args, allowed_choices=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["new_status"].choices = allowed_choices or []


# ===================================================================== marketplace


class SettlementForm(forms.Form):
    from finance.models import SettlementMethod as _Method

    amount = forms.DecimalField(max_digits=14, decimal_places=2, min_value=Decimal("0.01"))
    payment_method = forms.ChoiceField(choices=_Method.choices)
    payment_date = forms.DateField(widget=_DATE, initial=lambda: __import__("django.utils.timezone", fromlist=["x"]).localdate())
    transaction_reference = forms.CharField(max_length=120, required=False)
    notes = forms.CharField(widget=forms.Textarea(attrs={"rows": 2}), required=False, label="Internal notes")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for f in self.fields.values():
            f.widget.attrs["class"] = "form-select" if isinstance(f.widget, forms.Select) else "form-control"


class AdjustmentForm(forms.Form):
    amount = forms.DecimalField(max_digits=14, decimal_places=2, help_text="Positive credits the vendor; negative debits.")
    note = forms.CharField(max_length=255, label="Reason")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for f in self.fields.values():
            f.widget.attrs["class"] = "form-control"


class StaffForm(forms.ModelForm):
    """Create / edit a staff member: role(s) plus individual permission overrides."""

    roles = forms.MultipleChoiceField(required=False, widget=forms.CheckboxSelectMultiple, help_text="Roles bundle the usual permissions.")
    permissions = forms.MultipleChoiceField(required=False, widget=forms.CheckboxSelectMultiple, help_text="Individual permissions on top of the role.")

    class Meta:
        from django.contrib.auth import get_user_model as _gum

        model = _gum()
        fields = ["first_name", "last_name", "email"]

    def __init__(self, *args, permission_choices=(), role_choices=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["roles"].choices = role_choices
        self.fields["permissions"].choices = permission_choices
        self.fields["email"].required = True
        if self.instance and self.instance.pk:
            self.fields["roles"].initial = list(self.instance.groups.values_list("name", flat=True))
            self.fields["permissions"].initial = list(
                self.instance.user_permissions.filter(content_type__app_label="core").values_list("codename", flat=True)
            )
            self.fields["email"].disabled = True
        for name in ("first_name", "last_name", "email"):
            self.fields[name].widget.attrs["class"] = "form-control"

    def clean_email(self):
        email = self.cleaned_data["email"].lower()
        if not (self.instance and self.instance.pk):
            from django.contrib.auth import get_user_model

            User = get_user_model()
            if User.objects.filter(Q(email__iexact=email) | Q(username__iexact=email)).exists():
                raise forms.ValidationError("A user with this email already exists.")
        return email


class StaffCustomerForm(forms.Form):
    """Staff-created customer account."""

    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(max_length=150, required=False)
    email = forms.EmailField()
    phone = forms.CharField(max_length=20, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for f in self.fields.values():
            f.widget.attrs["class"] = "form-control"

    def clean_phone(self):
        from core.validators import format_uae_mobile

        raw = self.cleaned_data.get("phone", "")
        if not raw:
            return ""
        formatted = format_uae_mobile(raw)
        if not formatted:
            raise forms.ValidationError("Enter a valid UAE mobile number.")
        return formatted
