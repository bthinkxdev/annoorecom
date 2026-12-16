"""Abstract base model mixins and shared core domain models for annoor."""

from __future__ import annotations

from typing import Any

from django.conf import settings
from django.db import models
from django.utils import timezone


class TimeStampedModel(models.Model):
    """Abstract mixin adding indexed created_at / updated_at audit columns."""

    created_at = models.DateTimeField(
        auto_now_add=True,
        db_index=True,
        verbose_name="Created at",
        help_text="Timestamp when this record was first created.",
    )
    updated_at = models.DateTimeField(
        auto_now=True,
        db_index=True,
        verbose_name="Updated at",
        help_text="Timestamp when this record was last modified.",
    )

    class Meta:
        abstract = True


class SoftDeleteQuerySet(models.QuerySet):
    """QuerySet that performs soft deletes by flagging rows instead of removing them."""

    def delete(self) -> tuple[int, dict[str, int]]:
        """Soft-delete all rows in this queryset."""
        count = self.update(is_deleted=True, deleted_at=timezone.now())
        return count, {self.model._meta.label: count}

    def hard_delete(self) -> tuple[int, dict[str, int]]:
        """Permanently remove rows from the database."""
        return super().delete()


class SoftDeleteManager(models.Manager):
    """Manager excluding soft-deleted rows; exposes all_with_deleted()."""

    def get_queryset(self) -> SoftDeleteQuerySet:
        """Return only active (non-deleted) rows."""
        return SoftDeleteQuerySet(self.model, using=self._db).filter(is_deleted=False)

    def all_with_deleted(self) -> SoftDeleteQuerySet:
        """Return all rows including soft-deleted ones."""
        return SoftDeleteQuerySet(self.model, using=self._db)


class SoftDeleteModel(models.Model):
    """Abstract mixin adding soft-delete flags and a filtering manager."""

    is_deleted = models.BooleanField(
        default=False,
        db_index=True,
        verbose_name="Is deleted",
        help_text="When True, this record is hidden from default queries.",
    )
    deleted_at = models.DateTimeField(
        null=True,
        blank=True,
        db_index=True,
        verbose_name="Deleted at",
        help_text="Timestamp when this record was soft-deleted.",
    )

    objects = SoftDeleteManager()

    class Meta:
        abstract = True

    def delete(
        self,
        using: str | None = None,
        keep_parents: bool = False,
    ) -> tuple[int, dict[str, int]]:
        """Soft-delete this instance."""
        self.is_deleted = True
        self.deleted_at = timezone.now()
        update_fields = ["is_deleted", "deleted_at"]
        if any(field.name == "updated_at" for field in self._meta.fields):
            update_fields.append("updated_at")
        self.save(update_fields=update_fields)
        return 1, {self._meta.label: 1}

    def hard_delete(
        self,
        using: str | None = None,
        keep_parents: bool = False,
    ) -> tuple[int, dict[str, int]]:
        """Permanently remove this instance from the database."""
        return super().delete(using=using, keep_parents=keep_parents)


class SEOModel(models.Model):
    """Abstract mixin for SEO metadata and a reusable slug field factory."""

    meta_title = models.CharField(
        max_length=70,
        blank=True,
        verbose_name="Meta title",
        help_text="HTML <title> tag content (max ~70 characters).",
    )
    meta_description = models.CharField(
        max_length=160,
        blank=True,
        verbose_name="Meta description",
        help_text="HTML meta description for search engines (max ~160 characters).",
    )
    og_image = models.ImageField(
        upload_to="seo/og/",
        blank=True,
        null=True,
        verbose_name="Open Graph image",
        help_text="Image used when this content is shared on social media.",
    )

    class Meta:
        abstract = True

    @staticmethod
    def slug_field(**kwargs: Any) -> models.SlugField:
        """
        Return a pre-configured SlugField for SEO-friendly URLs.

        Pass extra kwargs to override defaults (e.g. unique=False for drafts).
        """
        defaults: dict[str, Any] = {
            "max_length": 255,
            "unique": True,
            "db_index": True,
            "verbose_name": "Slug",
            "help_text": "URL-friendly identifier used in public-facing paths.",
        }
        defaults.update(kwargs)
        return models.SlugField(**defaults)



class Currency(TimeStampedModel):
    """Supported storefront currency with exchange rate relative to the base unit."""

    code = models.CharField(
        max_length=3,
        unique=True,
        db_index=True,
        verbose_name="Currency code",
        help_text="ISO 4217 currency code, e.g. QAR or USD.",
    )
    symbol = models.CharField(
        max_length=8,
        verbose_name="Symbol",
        help_text="Display symbol shown alongside prices, e.g. ر.ق or $.",
    )
    exchange_rate_to_base = models.DecimalField(
        max_digits=18,
        decimal_places=8,
        verbose_name="Exchange rate to base",
        help_text="Multiplier to convert this currency into the platform base currency.",
    )
    is_default = models.BooleanField(
        default=False,
        db_index=True,
        verbose_name="Is default",
        help_text="When True, this currency is the storefront default.",
    )
    is_active = models.BooleanField(
        default=True,
        db_index=True,
        verbose_name="Is active",
        help_text="When False, this currency is hidden/inactive on the storefront.",
    )

    class Meta:
        verbose_name = "Currency"
        verbose_name_plural = "Currencies"
        indexes = [
            models.Index(fields=["is_default"], name="core_currency_is_default_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.code} ({self.symbol})"


class SiteSettings(TimeStampedModel):
    """
    Singleton site configuration (fixed pk=1 via core.services.get_site_settings).

    Secret payment keys stay in environment variables — only public key names
    and template slugs are stored here.
    """

    site_name = models.CharField(max_length=120, default="Annoor")
    logo = models.ImageField(upload_to="site/", blank=True, null=True, verbose_name="Logo")
    primary_color = models.CharField(max_length=7, default="#087E83")
    secondary_color = models.CharField(max_length=7, default="#17324D")
    font_family = models.CharField(max_length=120, default="Inter, sans-serif")
    facebook_url = models.URLField(blank=True)
    instagram_url = models.URLField(blank=True)
    twitter_url = models.URLField(blank=True)
    contact_phone = models.CharField(
        max_length=20,
        blank=True,
        verbose_name="Phone number",
        help_text=(
            "Public contact number shown in the header, footer, contact page and policy pages. "
            "Include the country code, e.g. +971501234567. Falls back to the WhatsApp number if blank."
        ),
    )
    whatsapp_number = models.CharField(
        max_length=20,
        blank=True,
        help_text="Used for the WhatsApp chat button and invoices. Include the country code, e.g. +971501234567.",
    )
    contact_email = models.EmailField(
        blank=True,
        verbose_name="Contact email",
        help_text="Public contact address; also receives contact-form enquiries and staff alerts.",
    )
    order_notification_email = models.EmailField(
        blank=True,
        verbose_name="Order Notification Email",
        help_text="Email address to notify whenever a new order is placed. Leave blank to disable.",
    )
    default_currency = models.ForeignKey(
        Currency,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    legal_name = models.CharField(
        max_length=200,
        default="ANNOOR E-COM CREATIONS TRADING LLC",
        verbose_name="Legal company name",
        help_text="Shown in the footer and on invoices.",
    )
    trade_license_no = models.CharField(
        max_length=40,
        default="2649363.01",
        blank=True,
        verbose_name="Trade licence number",
    )
    business_address = models.CharField(
        max_length=255,
        default="Sharjah Media City (Shams), Sharjah, United Arab Emirates",
        blank=True,
        verbose_name="Registered address",
    )
    vat_rate_percent = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=5,
        verbose_name="VAT rate (%)",
        help_text="UAE standard VAT rate applied to vendor orders (5% by default).",
    )
    vat_trn = models.CharField(
        max_length=32,
        blank=True,
        verbose_name="Marketplace VAT registration number (TRN)",
        help_text="Shown on invoices.",
    )
    reservation_minutes = models.PositiveSmallIntegerField(
        default=15,
        verbose_name="Checkout stock reservation (minutes)",
        help_text="How long stock is held for a customer once they open checkout.",
    )
    cod_enabled = models.BooleanField(
        default=True,
        verbose_name="Cash on Delivery enabled",
        help_text="Turn Cash on Delivery on or off at checkout.",
    )
    card_enabled = models.BooleanField(
        default=False,
        verbose_name="Card payments enabled",
        help_text="Offer card payments (Stripe) at checkout. Needs the Stripe keys in the server environment.",
    )
    vendor_registration_open = models.BooleanField(
        default=True,
        verbose_name="Vendor self-registration open",
        help_text="When off, only staff can create vendor accounts.",
    )

    meta_pixel_id = models.CharField(
        max_length=32,
        blank=True,
        verbose_name="Meta Pixel ID",
        help_text="Numeric Pixel / Dataset ID from Meta Events Manager. Leave blank to disable tracking (falls back to the META_PIXEL_ID env var).",
    )
    meta_capi_access_token = models.CharField(
        max_length=512,
        blank=True,
        verbose_name="Meta Conversions API access token",
        help_text="Enables server-side Purchase events. Falls back to the META_CAPI_ACCESS_TOKEN env var.",
    )

    class Meta:
        verbose_name = "Site settings"
        verbose_name_plural = "Site settings"

    def __str__(self) -> str:
        return self.site_name

    @property
    def primary_phone(self) -> str:
        """Phone number to display storefront-wide (contact phone, else WhatsApp number)."""
        return (self.contact_phone or self.whatsapp_number or "").strip()

    @property
    def primary_phone_tel(self) -> str:
        """``primary_phone`` reduced to what a ``tel:`` link accepts (digits, optional leading +)."""
        phone = self.primary_phone
        return ("+" if phone.startswith("+") else "") + "".join(ch for ch in phone if ch.isdigit())

    @property
    def whatsapp_digits(self) -> str:
        """Digits-only number for ``wa.me`` links (WhatsApp number, else the contact phone)."""
        raw = (self.whatsapp_number or self.contact_phone or "")
        return "".join(ch for ch in raw if ch.isdigit())

    def save(self, *args, **kwargs) -> None:
        self.pk = 1
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs) -> tuple[int, dict[str, int]]:
        raise RuntimeError("SiteSettings singleton cannot be deleted.")


class ContactInquiry(TimeStampedModel):
    """Stores contact form submissions and quote requests."""

    name = models.CharField(max_length=255, verbose_name="Name")
    email = models.EmailField(verbose_name="Email Address")
    message = models.TextField(verbose_name="Message")
    class Meta:
        verbose_name = "Contact Inquiry"
        verbose_name_plural = "Contact Inquiries"

    def __str__(self) -> str:
        return f"Inquiry from {self.name} ({self.email})"


class Emirate(models.TextChoices):
    ABU_DHABI = "Abu Dhabi", "Abu Dhabi"
    DUBAI = "Dubai", "Dubai"
    SHARJAH = "Sharjah", "Sharjah"
    AJMAN = "Ajman", "Ajman"
    UMM_AL_QUWAIN = "Umm Al Quwain", "Umm Al Quwain"
    RAS_AL_KHAIMAH = "Ras Al Khaimah", "Ras Al Khaimah"
    FUJAIRAH = "Fujairah", "Fujairah"


#public key (as used by forms / templates / notifications)  ->  model column
DELIVERY_CONTACT_FIELDS = {
    "name": "contact_name",
    "email": "contact_email",
    "phone": "contact_phone",
    "label": "address_label",
    "line1": "address_line1",
    "line2": "address_line2",
    "city": "address_city",
    "state": "address_emirate",
    "pincode": "address_postal_code",
}
DELIVERY_CONTACT_COLUMNS = tuple(DELIVERY_CONTACT_FIELDS.values())


class DeliveryContact(models.Model):
    """
    Who an order is delivered to and where — one set of real columns shared by the checkout
    session and the order (the order keeps its own copy: an order is a historical record that
    must not change when the customer later edits their address book).
    """

    contact_name = models.CharField(max_length=255, blank=True)
    contact_email = models.EmailField(blank=True)
    contact_phone = models.CharField(max_length=20, blank=True, help_text="Canonical +971XXXXXXXXX.")
    address_label = models.CharField(max_length=50, blank=True)
    address_line1 = models.CharField(max_length=255, blank=True)
    address_line2 = models.CharField(max_length=255, blank=True)
    address_city = models.CharField(max_length=120, blank=True, verbose_name="City / area")
    address_emirate = models.CharField(max_length=20, choices=Emirate.choices, blank=True)
    address_postal_code = models.CharField(max_length=20, blank=True, verbose_name="PO Box / postal code")

    class Meta:
        abstract = True

    @property
    def delivery_address_snapshot(self) -> dict:
        """Dict view (name/email/phone/label/line1/line2/city/state/pincode) for templates and notifications."""
        return {key: getattr(self, column) for key, column in DELIVERY_CONTACT_FIELDS.items()}

    @delivery_address_snapshot.setter
    def delivery_address_snapshot(self, data: dict) -> None:
        for key, column in DELIVERY_CONTACT_FIELDS.items():
            if key in data:
                setattr(self, column, data[key] or "")


class AuditCategory(models.TextChoices):
    FINANCIAL = "financial", "Financial"
    ORDER = "order", "Order"
    CONFIG = "config", "Configuration"
    CMS = "cms", "Content / Homepage"
    VENDOR = "vendor", "Vendor"
    PRODUCT = "product", "Product / Stock"
    STAFF = "staff", "Staff & permissions"
    SECURITY = "security", "Security"


class AuditLog(models.Model):
    """
    Append-only record of every financial operation, order status change and
    Super Admin configuration change.

    Rows can be created but never edited or deleted through the ORM instance API
    (``save`` on an existing row and ``delete`` raise) so the trail stays trustworthy.
    """

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    category = models.CharField(max_length=20, choices=AuditCategory.choices, db_index=True)
    action = models.CharField(max_length=80, db_index=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="audit_entries",
    )
    actor_label = models.CharField(
        max_length=255,
        blank=True,
        help_text="Snapshot of who acted (email/username, or 'system').",
    )
    object_type = models.CharField(max_length=80, blank=True, db_index=True)
    object_id = models.CharField(max_length=64, blank=True, db_index=True)
    object_repr = models.CharField(max_length=255, blank=True)
    changes = models.JSONField(default=dict, blank=True)
    note = models.TextField(blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        verbose_name = "Audit log entry"
        verbose_name_plural = "Audit log"
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["category", "-created_at"], name="audit_cat_created_idx"),
            models.Index(fields=["object_type", "object_id"], name="audit_object_idx"),
        ]

    def __str__(self) -> str:
        return f"[{self.category}] {self.action} {self.object_repr} by {self.actor_label or 'system'}"

    def save(self, *args, **kwargs) -> None:
        if self.pk and not self._state.adding:
            raise RuntimeError("Audit log entries are immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise RuntimeError("Audit log entries cannot be deleted.")


class PlatformPermission(models.Model):
    """
    Unmanaged anchor model carrying the marketplace's staff permission codes.

    Super Admin assigns these (individually or via role groups) from the
    dashboard; they are enforced in ``dashboard.access``.
    """

    class Meta:
        managed = False
        default_permissions = ()
        permissions = [
            ("manage_vendors", "Manage vendors and stores"),
            ("manage_customers", "Manage customers"),
            ("manage_products", "Upload, edit and publish products"),
            ("manage_categories", "Manage categories"),
            ("manage_inventory", "Update product stock"),
            ("manage_orders", "View and update orders"),
            ("view_commission", "View commission records"),
            ("manage_settlements", "View finance and record vendor settlements"),
            ("view_reports", "View operational reports"),
            ("manage_content", "Manage banners and homepage content"),
        ]
