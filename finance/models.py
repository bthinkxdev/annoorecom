"""Data layer for finance: commission rules, commission records, the vendor ledger and settlements.

Everything here is Decimal / AED. The ledger and settlements are append-only.
"""

from __future__ import annotations

from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from core.models import TimeStampedModel


class CommissionType(models.TextChoices):
    PERCENT = "percent", "Percentage of net sales"
    FIXED_PER_UNIT = "fixed_per_unit", "Fixed amount per unit"


class CommissionScope(models.TextChoices):
    GLOBAL = "global", "Global default"
    CATEGORY = "category", "Product category"
    VENDOR = "vendor", "Vendor"
    VENDOR_CATEGORY = "vendor_category", "Vendor + category"


class CommissionRule(TimeStampedModel):
    """
    Super-Admin-configured commission rule.

    Resolution precedence (most specific wins):
    vendor+category → vendor → category → global.
    Rule edits only affect *new* orders: every order item snapshots the rate used.
    """

    scope = models.CharField(max_length=20, choices=CommissionScope.choices, db_index=True)
    vendor = models.ForeignKey(
        "vendors.Vendor",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="commission_rules",
    )
    category = models.ForeignKey(
        "catalog.Category",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="commission_rules",
    )
    commission_type = models.CharField(
        max_length=20, choices=CommissionType.choices, default=CommissionType.PERCENT
    )
    rate = models.DecimalField(
        max_digits=10,
        decimal_places=4,
        help_text="Percent (e.g. 10 = 10%) or AED per unit, depending on the type.",
    )
    is_active = models.BooleanField(default=True, db_index=True)
    notes = models.CharField(max_length=255, blank=True)

    class Meta:
        verbose_name = "Commission rule"
        verbose_name_plural = "Commission rules"
        ordering = ["scope", "vendor__store_name", "category__name"]
        constraints = [
            models.CheckConstraint(condition=models.Q(rate__gte=0), name="commission_rule_rate_non_negative"),
            models.CheckConstraint(
                condition=~models.Q(commission_type="percent") | models.Q(rate__lte=100),
                name="commission_rule_percent_max_100",
            ),
            # a rule targets exactly what its scope says
            models.CheckConstraint(
                condition=(
                    models.Q(scope="global", vendor__isnull=True, category__isnull=True)
                    | models.Q(scope="category", vendor__isnull=True, category__isnull=False)
                    | models.Q(scope="vendor", vendor__isnull=False, category__isnull=True)
                    | models.Q(scope="vendor_category", vendor__isnull=False, category__isnull=False)
                ),
                name="commission_rule_scope_matches_target",
            ),
            # only one active rule per target (portable partial unique indexes)
            models.UniqueConstraint(fields=["scope"], condition=models.Q(scope="global", is_active=True), name="commission_rule_one_active_global"),
            models.UniqueConstraint(fields=["category"], condition=models.Q(scope="category", is_active=True), name="commission_rule_one_active_category"),
            models.UniqueConstraint(fields=["vendor"], condition=models.Q(scope="vendor", is_active=True), name="commission_rule_one_active_vendor"),
            models.UniqueConstraint(fields=["vendor", "category"], condition=models.Q(scope="vendor_category", is_active=True), name="commission_rule_one_active_vendor_category"),
        ]

    def __str__(self) -> str:
        target = {
            CommissionScope.GLOBAL: "Global",
            CommissionScope.CATEGORY: f"Category {self.category}",
            CommissionScope.VENDOR: f"Vendor {self.vendor}",
            CommissionScope.VENDOR_CATEGORY: f"{self.vendor} / {self.category}",
        }.get(self.scope, self.scope)
        unit = "%" if self.commission_type == CommissionType.PERCENT else " AED/unit"
        return f"{target}: {self.rate.normalize()}{unit}"

    def clean(self) -> None:
        errors = {}
        needs_vendor = self.scope in (CommissionScope.VENDOR, CommissionScope.VENDOR_CATEGORY)
        needs_category = self.scope in (CommissionScope.CATEGORY, CommissionScope.VENDOR_CATEGORY)
        if needs_vendor and not self.vendor_id:
            errors["vendor"] = "A vendor is required for this scope."
        if not needs_vendor and self.vendor_id:
            errors["vendor"] = "Leave vendor empty for this scope."
        if needs_category and not self.category_id:
            errors["category"] = "A category is required for this scope."
        if not needs_category and self.category_id:
            errors["category"] = "Leave category empty for this scope."
        if self.rate is not None and self.rate < 0:
            errors["rate"] = "Rate cannot be negative."
        if self.commission_type == CommissionType.PERCENT and self.rate is not None and self.rate > 100:
            errors["rate"] = "A percentage cannot exceed 100."
        if self.is_active and not errors:
            clash = CommissionRule.objects.filter(
                scope=self.scope,
                vendor_id=self.vendor_id,
                category_id=self.category_id,
                is_active=True,
            ).exclude(pk=self.pk)
            if clash.exists():
                errors["scope"] = "An active rule already exists for this target. Edit or deactivate it first."
        if errors:
            raise ValidationError(errors)


class CommissionStatus(models.TextChoices):
    PENDING = "pending", "Pending (awaiting delivery)"
    EARNED = "earned", "Earned"
    VOID = "void", "Void (cancelled)"


class CommissionEntry(TimeStampedModel):
    """Commission on one order item, snapshotting the rule that applied at order time."""

    order_item = models.OneToOneField(
        "orders.OrderItem",
        on_delete=models.PROTECT,
        related_name="commission",
    )
    vendor_order = models.ForeignKey(
        "orders.VendorOrder",
        on_delete=models.PROTECT,
        related_name="commission_entries",
    )
    rule = models.ForeignKey(
        CommissionRule,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="entries",
    )
    commission_type = models.CharField(max_length=20, choices=CommissionType.choices)
    rate = models.DecimalField(max_digits=10, decimal_places=4)
    amount = models.DecimalField(
        max_digits=12, decimal_places=2,
        help_text="Commission calculated at order time from the item's net amount (or quantity) and the snapshotted rate.",
    )
    status = models.CharField(
        max_length=10, choices=CommissionStatus.choices, default=CommissionStatus.PENDING, db_index=True
    )
    earned_at = models.DateTimeField(null=True, blank=True)
    voided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Commission entry"
        verbose_name_plural = "Commission entries"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["vendor_order", "status"], name="comm_vorder_status_idx"),
            models.Index(fields=["status", "-created_at"], name="comm_status_created_idx"),
        ]
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gte=0, rate__gte=0), name="commission_non_negative"),
        ]

    def __str__(self) -> str:
        return f"{self.vendor} {self.amount} ({self.status})"


class LedgerEntryType(models.TextChoices):
    SALE = "sale", "Sale (cash collected for vendor)"
    COMMISSION = "commission", "Marketplace commission"
    ADJUSTMENT = "adjustment", "Adjustment"
    SETTLEMENT = "settlement", "Settlement paid to vendor"


class LedgerEntry(models.Model):
    """
    Append-only vendor balance ledger. Positive = marketplace owes the vendor,
    negative = reduces what is owed. Outstanding balance = sum of ``amount``.
    """

    vendor = models.ForeignKey("vendors.Vendor", on_delete=models.PROTECT, related_name="ledger_entries")
    entry_type = models.CharField(max_length=12, choices=LedgerEntryType.choices, db_index=True)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    vendor_order = models.ForeignKey(
        "orders.VendorOrder", on_delete=models.PROTECT, null=True, blank=True, related_name="ledger_entries"
    )
    settlement = models.ForeignKey(
        "finance.Settlement", on_delete=models.PROTECT, null=True, blank=True, related_name="ledger_entries"
    )
    note = models.CharField(max_length=255, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "Ledger entry"
        verbose_name_plural = "Ledger entries"
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["vendor", "-created_at"], name="ledger_vendor_created_idx")]
        constraints = [
            models.CheckConstraint(condition=~models.Q(amount=0), name="ledger_amount_non_zero"),
            # a vendor order can be credited / charged only once
            models.UniqueConstraint(
                fields=["vendor_order", "entry_type"],
                condition=models.Q(entry_type__in=["sale", "commission"]),
                name="ledger_one_sale_commission_per_vendor_order",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.vendor} {self.entry_type} {self.amount}"

    def save(self, *args, **kwargs) -> None:
        if self.pk and not self._state.adding:
            raise RuntimeError("Ledger entries are immutable; post a correcting adjustment instead.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise RuntimeError("Ledger entries cannot be deleted.")


class SettlementMethod(models.TextChoices):
    BANK_TRANSFER = "bank_transfer", "Bank transfer"
    CASH = "cash", "Cash"
    CHEQUE = "cheque", "Cheque"
    OTHER = "other", "Other"


class Settlement(TimeStampedModel):
    """A manual payment from the marketplace to a vendor."""

    vendor = models.ForeignKey("vendors.Vendor", on_delete=models.PROTECT, related_name="settlements")
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    payment_method = models.CharField(max_length=20, choices=SettlementMethod.choices)
    payment_date = models.DateField()
    transaction_reference = models.CharField(max_length=120, blank=True)
    notes = models.TextField(blank=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="settlements_recorded"
    )

    class Meta:
        verbose_name = "Settlement"
        verbose_name_plural = "Settlements"
        ordering = ["-payment_date", "-id"]
        indexes = [models.Index(fields=["vendor", "-payment_date"], name="settlement_vendor_date_idx")]
        constraints = [models.CheckConstraint(condition=models.Q(amount__gt=0), name="settlement_amount_positive")]

    def __str__(self) -> str:
        return f"{self.vendor} paid {self.amount} on {self.payment_date}"

    def save(self, *args, **kwargs) -> None:
        if self.pk and not self._state.adding:
            raise RuntimeError("Settlements are immutable; post an adjustment to correct one.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise RuntimeError("Settlements cannot be deleted.")
