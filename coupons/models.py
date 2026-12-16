"""Vendor-funded coupons.

A coupon belongs to exactly one vendor and only ever discounts that vendor's own items
(never delivery, never another vendor's goods): the vendor funds the discount, so the
vendor's earnings fall by it and the platform's commission is taken on the discounted
amount. Codes are globally unique so a code alone identifies the vendor.
"""

from __future__ import annotations

from django.db import models

from core.models import TimeStampedModel


class DiscountType(models.TextChoices):
    PERCENT = "percent", "Percentage off"
    FIXED = "fixed", "Fixed amount off (AED)"


class Coupon(TimeStampedModel):
    vendor = models.ForeignKey("vendors.Vendor", on_delete=models.CASCADE, null=True, blank=True, related_name="coupons")
    code = models.CharField(max_length=32, unique=True, help_text="Stored upper-case; customers type it in any case.")
    discount_type = models.CharField(max_length=10, choices=DiscountType.choices, default=DiscountType.PERCENT)
    value = models.DecimalField(max_digits=10, decimal_places=2, help_text="Percent (1-100) or AED amount, VAT included.")
    min_order_amount = models.DecimalField(
        max_digits=12, decimal_places=2, default=0,
        help_text="Minimum value of this vendor's items in the cart (AED, before the discount).",
    )
    max_discount_amount = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True, help_text="Optional cap for percentage coupons (AED)."
    )
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)
    usage_limit = models.PositiveIntegerField(null=True, blank=True, help_text="Total redemptions allowed; blank = unlimited.")
    per_customer_limit = models.PositiveIntegerField(
        null=True, blank=True, default=1, help_text="Redemptions per customer (or guest email); blank = unlimited."
    )
    times_used = models.PositiveIntegerField(default=0, editable=False)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["vendor", "is_active"], name="coupon_vendor_active_idx")]
        constraints = [
            models.CheckConstraint(condition=models.Q(value__gt=0), name="coupon_value_positive"),
            models.CheckConstraint(
                condition=models.Q(discount_type="fixed") | models.Q(value__lte=100), name="coupon_percent_max_100"
            ),
            models.CheckConstraint(condition=models.Q(min_order_amount__gte=0), name="coupon_min_order_non_negative"),
        ]

    def __str__(self) -> str:
        return self.code

    def save(self, *args, **kwargs):
        self.code = (self.code or "").strip().upper()
        super().save(*args, **kwargs)


class CouponRedemption(TimeStampedModel):
    """One row per order that used a coupon (an order can carry at most one coupon)."""

    coupon = models.ForeignKey(Coupon, on_delete=models.PROTECT, related_name="redemptions")
    order = models.OneToOneField("orders.Order", on_delete=models.CASCADE, related_name="coupon_redemption")
    vendor_order = models.OneToOneField("orders.VendorOrder", on_delete=models.CASCADE, null=True, blank=True, related_name="coupon_redemption")
    customer_key = models.CharField(max_length=255, db_index=True, help_text="'u:<profile id>' or 'e:<email>' for guests.")
    amount = models.DecimalField(max_digits=12, decimal_places=2)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["coupon", "customer_key"], name="redemption_coupon_customer_idx")]
        constraints = [models.CheckConstraint(condition=models.Q(amount__gt=0), name="redemption_amount_positive")]
