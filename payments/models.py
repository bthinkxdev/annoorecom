"""Data layer for the payments app — models only, no business logic."""

from __future__ import annotations

from django.db import models

from core.models import TimeStampedModel


class PaymentStatus(models.TextChoices):
    """Payment transaction lifecycle."""

    PENDING = "pending", "Pending"
    SUCCESS = "success", "Success"
    FAILED = "failed", "Failed"
    CANCELLED = "cancelled", "Cancelled"
    REFUNDED = "refunded", "Refunded"


class PaymentTransaction(TimeStampedModel):
    """Record of a payment attempt for an order."""

    order = models.ForeignKey(
        "orders.Order",
        on_delete=models.CASCADE,
        related_name="payment_transactions",
        verbose_name="Order",
    )
    gateway_key = models.CharField(max_length=40, db_index=True, verbose_name="Gateway key")
    amount = models.DecimalField(max_digits=12, decimal_places=2, verbose_name="Amount")
    currency = models.ForeignKey(
        "core.Currency",
        on_delete=models.PROTECT,
        related_name="payment_transactions",
        verbose_name="Currency",
    )
    status = models.CharField(
        max_length=20,
        choices=PaymentStatus.choices,
        default=PaymentStatus.PENDING,
        db_index=True,
        verbose_name="Status",
    )
    external_intent_id = models.CharField(
        max_length=120,
        blank=True,
        db_index=True,
        verbose_name="External intent ID",
    )
    external_transaction_id = models.CharField(
        max_length=120,
        blank=True,
        verbose_name="External transaction ID",
    )
    metadata = models.JSONField(default=dict, verbose_name="Metadata")

    class Meta:
        verbose_name = "Payment transaction"
        verbose_name_plural = "Payment transactions"
        indexes = [
            models.Index(fields=["order", "status"], name="pay_tx_order_status_idx"),
            models.Index(fields=["gateway_key", "status"], name="pay_tx_gateway_status_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.gateway_key} {self.amount} ({self.status})"


class RefundStatus(models.TextChoices):
    PENDING = "pending", "Pending"
    SUCCEEDED = "succeeded", "Succeeded"
    FAILED = "failed", "Failed"


class PaymentRefund(TimeStampedModel):
    """Money going back to the customer for an online payment (or made in the gateway's own dashboard)."""

    payment = models.ForeignKey(PaymentTransaction, on_delete=models.PROTECT, related_name="refunds")
    vendor_order = models.OneToOneField(
        "orders.VendorOrder",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="payment_refund",
        help_text="The cancelled vendor order being refunded; empty for full or gateway-side refunds.",
    )
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    status = models.CharField(max_length=20, choices=RefundStatus.choices, default=RefundStatus.PENDING, db_index=True)
    reason = models.CharField(max_length=255)
    external_id = models.CharField(max_length=120, blank=True, db_index=True)
    attempt = models.PositiveSmallIntegerField(
        default=1, help_text="Part of the idempotency key: raised only after the gateway definitively refused."
    )
    failure_message = models.CharField(max_length=255, blank=True)

    class Meta:
        verbose_name = "Payment refund"
        verbose_name_plural = "Payment refunds"
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="pay_refund_amount_positive"),
            models.UniqueConstraint(
                fields=["external_id"], condition=~models.Q(external_id=""), name="pay_refund_external_id_unique"
            ),
        ]

    def __str__(self) -> str:
        return f"Refund {self.amount} ({self.status})"


class WebhookEvent(TimeStampedModel):
    """A gateway event that has been fully processed, so a redelivery is acknowledged without doing anything."""

    gateway_key = models.CharField(max_length=40)
    event_id = models.CharField(max_length=255, unique=True)
    event_type = models.CharField(max_length=120)

    class Meta:
        verbose_name = "Webhook event"
        verbose_name_plural = "Webhook events"

    def __str__(self) -> str:
        return f"{self.event_type} {self.event_id}"
