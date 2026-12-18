"""Data layer for the vendors app — a vendor and its storefront (one store per vendor)."""

from __future__ import annotations

from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.urls import reverse

from core.models import Emirate, TimeStampedModel
from finance.models import CommissionType


class VendorStatus(models.TextChoices):
    PENDING = "pending", "Pending approval"
    ACTIVE = "active", "Active"
    SUSPENDED = "suspended", "Suspended"
    REJECTED = "rejected", "Rejected"


class ApprovalMode(models.TextChoices):
    AUTO = "auto", "Automatic — vendor products publish immediately"
    MANUAL = "manual", "Manual — Super Admin reviews every vendor product"


class Vendor(TimeStampedModel):
    """
    A marketplace vendor and its dedicated storefront.

    The PRD lists "Vendor Profiles" and "Vendor Stores" as separate entities; they
    are strictly one-to-one, so they share a row here. Store identity fields
    (``store_name``, ``slug``, logo, banner...) are independent of the business
    identity (``business_name``).
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="vendor",
        verbose_name="Login account",
    )

    # --- business identity
    business_name = models.CharField(max_length=200, verbose_name="Vendor / business name")
    contact_name = models.CharField(max_length=150, verbose_name="Contact person")
    phone = models.CharField(max_length=20, db_index=True, verbose_name="Mobile number")
    emirate = models.CharField(max_length=20, choices=Emirate.choices, blank=True, verbose_name="Emirate")
    city = models.CharField(max_length=120, blank=True, verbose_name="City / area")
    trn = models.CharField(
        max_length=32,
        blank=True,
        verbose_name="VAT registration number (TRN)",
    )

    # --- lifecycle
    status = models.CharField(
        max_length=12,
        choices=VendorStatus.choices,
        default=VendorStatus.PENDING,
        db_index=True,
    )
    status_reason = models.CharField(max_length=255, blank=True)
    email_verified = models.BooleanField(default=False)
    invitation_pending = models.BooleanField(
        default=False,
        help_text="Staff-created vendor that has not yet set its password.",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="vendors_approved",
    )
    created_by_staff = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="vendors_created",
        help_text="Set when a staff member created this vendor.",
    )

    # --- super-admin controlled policy
    approval_mode = models.CharField(
        max_length=10,
        choices=ApprovalMode.choices,
        default=ApprovalMode.MANUAL,
        verbose_name="Product approval mode",
    )
    commission_type = models.CharField(
        max_length=20,
        choices=CommissionType.choices,
        default=CommissionType.PERCENT,
        verbose_name="Commission type",
    )
    commission_rate = models.DecimalField(
        max_digits=10,
        decimal_places=4,
        null=True,
        blank=True,
        verbose_name="Commission rate",
        help_text="Percent (e.g. 10 = 10%) or AED per unit, depending on the type. Set by the Super Admin; applies to new orders only.",
    )
    is_featured = models.BooleanField(
        default=False,
        db_index=True,
        verbose_name="Featured store",
        help_text="Featured stores are shown first on the marketplace homepage.",
    )
    initial_rating = models.DecimalField(
        max_digits=3, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(Decimal("0")), MaxValueValidator(Decimal("5"))],
        verbose_name="Starting rating",
        help_text="Set by the admin (0-5). It is blended with real product reviews and counts for less as reviews arrive.",
    )
    rating = models.DecimalField(
        max_digits=3, decimal_places=2, null=True, blank=True, editable=False,
        verbose_name="Store rating", help_text="Recalculated every night from the starting rating and approved product reviews.",
    )
    rating_count = models.PositiveIntegerField(default=0, editable=False, help_text="Approved reviews behind the rating.")
    rating_updated_at = models.DateTimeField(null=True, blank=True, editable=False)
    store_visible = models.BooleanField(
        default=True,
        db_index=True,
        verbose_name="Storefront link enabled",
        help_text="Admin switch: turn this vendor's own storefront (/store/<slug>/) on or off.",
    )
    allow_marketplace_listing = models.BooleanField(
        default=True,
        db_index=True,
        verbose_name="List my products on the Annoor marketplace",
        help_text="Vendor choice: when off, products appear only on this vendor's own storefront.",
    )
    marketplace_enabled = models.BooleanField(
        default=True,
        db_index=True,
        verbose_name="Marketplace listing allowed by admin",
        help_text="Admin switch: when off, none of this vendor's products appear in the central marketplace.",
    )

    # --- store
    store_name = models.CharField(max_length=150, verbose_name="Store name")
    store_name_ar = models.CharField(max_length=150, blank=True, default="", verbose_name="Store name (Arabic)")
    slug = models.SlugField(max_length=80, unique=True, verbose_name="Store URL slug")
    description = models.TextField(blank=True, verbose_name="Store description")
    description_ar = models.TextField(blank=True, default="", verbose_name="Store description (Arabic)")
    logo = models.ImageField(upload_to="vendors/logos/", blank=True, null=True)
    banner = models.ImageField(upload_to="vendors/banners/", blank=True, null=True)
    store_email = models.EmailField(blank=True, verbose_name="Store contact email")
    store_phone = models.CharField(max_length=20, blank=True, verbose_name="Store contact phone")
    whatsapp_number = models.CharField(max_length=20, blank=True)

    # --- selling rules set by the vendor
    delivery_charge = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        default=Decimal("15.00"),
        verbose_name="Delivery charge (AED)",
        help_text="Charged once per vendor order. Set to 0 for free delivery.",
    )
    charges_vat = models.BooleanField(
        default=True,
        verbose_name="VAT registered",
        help_text="When off, no VAT is added to this vendor's orders.",
    )
    prices_include_vat = models.BooleanField(
        default=True,
        verbose_name="Prices include VAT",
        help_text="On: listed prices already contain VAT. Off: VAT is added at checkout.",
    )

    class Meta:
        verbose_name = "Vendor"
        verbose_name_plural = "Vendors"
        ordering = ["store_name"]
        indexes = [
            models.Index(fields=["status", "store_visible"], name="vendor_status_visible_idx"),
            models.Index(fields=["is_featured", "status"], name="vendor_featured_idx"),
        ]
        constraints = [
            models.CheckConstraint(condition=models.Q(delivery_charge__gte=0), name="vendor_delivery_charge_non_negative"),
            models.CheckConstraint(
                condition=models.Q(commission_rate__isnull=True) | models.Q(commission_rate__gte=0),
                name="vendor_commission_rate_non_negative",
            ),
            models.CheckConstraint(
                condition=~models.Q(commission_type="percent") | models.Q(commission_rate__isnull=True) | models.Q(commission_rate__lte=100),
                name="vendor_commission_percent_max_100",
            ),
            # an approved vendor always has its commission agreed (pending / rejected applicants may not yet)
            models.CheckConstraint(
                condition=models.Q(status__in=["pending", "rejected"]) | models.Q(commission_rate__isnull=False),
                name="vendor_commission_set_when_approved",
            ),
            models.CheckConstraint(
                condition=models.Q(rating__isnull=True) | models.Q(rating__gte=0, rating__lte=5), name="vendor_rating_0_to_5"
            ),
            models.CheckConstraint(
                condition=models.Q(initial_rating__isnull=True) | models.Q(initial_rating__gte=0, initial_rating__lte=5),
                name="vendor_initial_rating_0_to_5",
            ),
        ]

    def __str__(self) -> str:
        return self.store_name

    def get_absolute_url(self) -> str:
        return reverse("vendors:store-home", kwargs={"slug": self.slug})

    @property
    def email(self) -> str:
        """Login / contact email — stored once, on the user account."""
        return self.user.email

    @property
    def is_active(self) -> bool:
        return self.status == VendorStatus.ACTIVE

    @property
    def place(self) -> str:
        """Where the vendor is based, e.g. ``Al Barsha, Dubai``."""
        return ", ".join(part for part in (self.city, self.emirate) if part)

    @property
    def is_listed_on_marketplace(self) -> bool:
        return self.is_selling and self.allow_marketplace_listing and self.marketplace_enabled

    @property
    def is_selling(self) -> bool:
        """True when the storefront is live for customers."""
        return self.status == VendorStatus.ACTIVE and self.store_visible

    @property
    def requires_manual_product_approval(self) -> bool:
        return self.approval_mode == ApprovalMode.MANUAL

    @property
    def whatsapp_digits(self) -> str:
        raw = self.whatsapp_number or self.store_phone or self.phone
        return "".join(ch for ch in raw if ch.isdigit())
