"""Data layer for finance: commission records, the vendor ledger and settlements.

Everything here is Decimal / AED. The ledger and settlements are append-only.
"""

from __future__ import annotations

from decimal import Decimal

from django.conf import settings
from django.db import models

from core.models import TimeStampedModel


class CommissionType(models.TextChoices):
    PERCENT = "percent", "Percentage of net sales"
    FIXED_PER_UNIT = "fixed_per_unit", "Fixed amount per unit"


class CommissionStatus(models.TextChoices):
    PENDING = "pending", "Pending (awaiting delivery)"
    EARNED = "earned", "Earned"
    VOID = "void", "Void (cancelled)"


class CommissionEntry(TimeStampedModel):
    """Commission on one order item, snapshotting the vendor's commission type and rate at order time."""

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
