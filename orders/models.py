"""Data layer for the orders app — models only, no business logic.

Structure (PRD §9): one parent ``Order`` per checkout, split into one ``VendorOrder``
per vendor. Each vendor fulfils and is paid for its own ``VendorOrder``; the customer
sees one order whose status is derived from the vendor orders.
"""

from __future__ import annotations

from django.conf import settings
from django.db import models
from django.db.models.functions import Round
from django.db.models.lookups import Exact

from core.models import DeliveryContact, TimeStampedModel


class OrderStatus(models.TextChoices):
    """
    Lifecycle states. The first seven are the PRD §9.6 statuses used by vendor orders;
    the two ``partially_*`` values exist only on the derived parent order.
    """

    PENDING = "pending", "Pending"
    CONFIRMED = "confirmed", "Confirmed"
    PROCESSING = "processing", "Processing"
    READY_FOR_DISPATCH = "ready_for_dispatch", "Ready for Dispatch"
    DISPATCHED = "dispatched", "Dispatched"
    DELIVERED = "delivered", "Delivered"
    CANCELLED = "cancelled", "Cancelled"
    PARTIALLY_DELIVERED = "partially_delivered", "Partially Delivered"
    PARTIALLY_CANCELLED = "partially_cancelled", "Partially Cancelled"
    AWAITING_PAYMENT = "awaiting_payment", "Awaiting payment"
    PAYMENT_FAILED = "payment_failed", "Payment not completed"


#An online checkout that has not been paid. It is not an order yet: customers, vendors and
#counts never see it (see ``placed()``).
UNPLACED_STATUSES: frozenset[str] = frozenset({OrderStatus.AWAITING_PAYMENT, OrderStatus.PAYMENT_FAILED})
PLACED_STATUS_CHOICES = [(value, label) for value, label in OrderStatus.choices if value not in UNPLACED_STATUSES]


class OrderQuerySet(models.QuerySet):
    def placed(self):
        return self.exclude(order_status__in=UNPLACED_STATUSES)


class VendorOrderQuerySet(models.QuerySet):
    def placed(self):
        return self.exclude(status__in=UNPLACED_STATUSES)


class OrderSource(models.TextChoices):
    MARKETPLACE = "marketplace", "Central marketplace"
    STOREFRONT = "storefront", "Vendor storefront"


class Order(DeliveryContact, TimeStampedModel):
    """
    Customer order header (parent order).

    ``idempotency_key`` guarantees ``place_order`` is safe under double-submit and
    concurrent requests — a duplicate key returns the existing order.
    ``public_reference`` is the unguessable code customers use to track guest orders.
    """

    customer_profile = models.ForeignKey(
        "accounts.CustomerProfile",
        on_delete=models.CASCADE,
        related_name="orders",
        null=True,
        blank=True,
        verbose_name="Customer profile",
        help_text="Owner of this order; created automatically for guest checkout.",
    )
    cart = models.ForeignKey(
        "cart.Cart",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="orders",
        verbose_name="Source cart",
    )
    order_number = models.CharField(
        max_length=32,
        unique=True,
        db_index=True,
        verbose_name="Order number",
        help_text="Human-readable sequential reference for staff and invoices.",
    )
    public_reference = models.CharField(
        max_length=24,
        unique=True,
        null=True,
        blank=True,
        db_index=True,
        verbose_name="Tracking reference",
        help_text="Random, unguessable code the customer uses to track the order.",
    )
    idempotency_key = models.CharField(
        max_length=64,
        unique=True,
        null=True,
        blank=True,
        db_index=True,
        verbose_name="Idempotency key",
    )
    source = models.CharField(
        max_length=12,
        choices=OrderSource.choices,
        default=OrderSource.MARKETPLACE,
        db_index=True,
        verbose_name="Order source",
    )
    source_vendor = models.ForeignKey(
        "vendors.Vendor",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="source_orders",
        verbose_name="Source storefront",
        help_text="The storefront the customer was browsing when ordering (storefront orders only).",
    )
    order_status = models.CharField(
        max_length=24,
        choices=OrderStatus.choices,
        default=OrderStatus.PENDING,
        db_index=True,
        verbose_name="Order status",
        help_text="Derived from the vendor orders — do not edit directly.",
    )
    delivery_date = models.DateField(null=True, blank=True, verbose_name="Delivery date", db_index=True)

    # money (all AED, Decimal)
    subtotal = models.DecimalField(
        max_digits=12, decimal_places=2, default=0, help_text="Products total excluding VAT."
    )
    delivery_charge = models.DecimalField(
        max_digits=12, decimal_places=2, default=0, help_text="Delivery total excluding VAT (all vendors)."
    )
    vat_total = models.DecimalField(
        max_digits=12, decimal_places=2, default=0, help_text="VAT on products and delivery."
    )
    discount_total = models.DecimalField(
        max_digits=12, decimal_places=2, default=0,
        help_text="Vendor-funded coupon discount (VAT included). Already deducted from the subtotal and VAT.",
    )
    coupon_code = models.CharField(max_length=32, blank=True, default="")
    total_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        verbose_name="Total amount",
        help_text="Total payable by the customer, VAT included.",
    )
    currency = models.ForeignKey(
        "core.Currency",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="orders",
        verbose_name="Currency",
    )
    is_guest_checkout = models.BooleanField(default=True, help_text="Placed without being signed in.")
    terms_accepted_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the customer accepted the terms (incl. that each vendor is responsible for delivering its products).",
    )
    meta_tracking = models.JSONField(default=dict, blank=True, help_text="Browser / ad-click identifiers for conversion tracking.")
    success_at = models.DateTimeField(
        null=True,
        blank=True,
        db_index=True,
        verbose_name="Order success at",
        help_text="When the order became a sale: placement for COD, confirmed payment for online orders.",
    )

    objects = OrderQuerySet.as_manager()

    class Meta:
        verbose_name = "Order"
        verbose_name_plural = "Orders"
        indexes = [
            models.Index(fields=["customer_profile", "-success_at"], name="ord_customer_success_idx"),
            models.Index(fields=["order_status"], name="orders_order_status_idx"),
            models.Index(fields=["idempotency_key"], name="orders_idempotency_key_idx"),
            models.Index(fields=["source", "-created_at"], name="orders_source_created_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(subtotal__gte=0, delivery_charge__gte=0, vat_total__gte=0, total_amount__gte=0, discount_total__gte=0),
                name="order_amounts_non_negative",
            ),
            models.CheckConstraint(
                condition=(
                    Exact(Round(models.F("subtotal") + models.F("delivery_charge") + models.F("vat_total"), 2), models.F("total_amount"))
                    | Exact(Round(models.F("subtotal") + models.F("delivery_charge") + models.F("vat_total") - models.F("discount_total"), 2), models.F("total_amount"))
                ),
                name="order_total_is_sum_of_parts",
            ),
        ]
        ordering = [models.F("success_at").desc(nulls_last=True), "-created_at"]

    def __str__(self) -> str:
        return self.order_number

    @property
    def is_guest_order(self) -> bool:
        """True if the order wasn't placed by a signed-in customer (captured at checkout)."""
        return self.is_guest_checkout

    @property
    def customer_display_name(self) -> str:
        """Best-effort customer name: guests show the name typed at checkout."""
        if self.contact_name:
            return self.contact_name
        if self.customer_profile_id:
            return str(self.customer_profile)
        return "Guest"

    @property
    def payment_method_display(self) -> str:
        tx = self.payment_transactions.order_by("-pk").first()
        if not tx:
            return "Unknown"
        try:
            from payments.registry import get_payment_adapter

            return get_payment_adapter(gateway_key=tx.gateway_key).display_name
        except KeyError:
            return tx.gateway_key.replace("_", " ").title()

    @property
    def is_cash_on_delivery(self) -> bool:
        return not any(tx.gateway_key != "cod" for tx in self.payment_transactions.all())

    @property
    def payment_status_display(self) -> str:
        tx = self.payment_transactions.order_by("-pk").first()
        return tx.get_status_display() if tx else "Unknown"

    @property
    def confirmed_at(self):
        history = self.status_history.filter(to_status=OrderStatus.CONFIRMED).last()
        return history.changed_at if history else None

    @property
    def vat_inclusive_subtotal(self):
        return self.subtotal + self.vat_total


class VendorOrder(TimeStampedModel):
    """The slice of a parent order fulfilled (and paid out) by one vendor."""

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="vendor_orders")
    vendor = models.ForeignKey("vendors.Vendor", on_delete=models.PROTECT, related_name="vendor_orders")
    reference = models.CharField(max_length=40, unique=True, db_index=True)
    status = models.CharField(
        max_length=24, choices=OrderStatus.choices, default=OrderStatus.PENDING, db_index=True
    )

    items_net = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    items_vat = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    delivery_net = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    delivery_vat = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    discount_total = models.DecimalField(
        max_digits=12, decimal_places=2, default=0, help_text="Vendor-funded coupon discount (VAT included); items_* are net of it."
    )
    coupon_code = models.CharField(max_length=32, blank=True, default="")
    platform_discount = models.DecimalField(
        max_digits=12, decimal_places=2, default=0,
        help_text="This vendor order's share of a marketplace coupon (VAT included). Paid by the marketplace: it lowers the cash to collect, not total.",
    )
    total = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    tracking_reference = models.CharField(max_length=120, blank=True, help_text="Manual courier tracking reference.")
    courier_name = models.CharField(max_length=80, blank=True)
    dispatched_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField(max_length=255, blank=True)

    objects = VendorOrderQuerySet.as_manager()

    class Meta:
        verbose_name = "Vendor order"
        verbose_name_plural = "Vendor orders"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["order", "vendor"], name="vendor_order_unique_per_vendor"),
            models.CheckConstraint(
                condition=models.Q(items_net__gte=0, items_vat__gte=0, delivery_net__gte=0, delivery_vat__gte=0, discount_total__gte=0),
                name="vendor_order_amounts_non_negative",
            ),
            models.CheckConstraint(
                condition=Exact(
                    Round(models.F("items_net") + models.F("items_vat") + models.F("delivery_net") + models.F("delivery_vat"), 2),
                    models.F("total"),
                ),
                name="vendor_order_total_is_sum_of_parts",
            ),
            models.CheckConstraint(
                condition=models.Q(platform_discount__gte=0, platform_discount__lte=models.F("items_net") + models.F("items_vat")),
                name="vendor_order_platform_discount_within_items",
            ),
        ]
        indexes = [
            models.Index(fields=["vendor", "status", "-created_at"], name="vorder_vendor_status_idx"),
        ]

    def __str__(self) -> str:
        return self.reference

    @property
    def amount_due(self):
        """What the customer pays for this vendor order."""
        return self.total - self.platform_discount

    @property
    def vat_amount(self):
        return self.items_vat + self.delivery_vat

    @property
    def delivery_gross(self):
        return self.delivery_net + self.delivery_vat

    @property
    def items_gross(self):
        return self.items_net + self.items_vat

    @property
    def is_closed(self) -> bool:
        return self.status in (OrderStatus.DELIVERED, OrderStatus.CANCELLED)


class OrderItem(TimeStampedModel):
    """Immutable purchased line on an order, with the VAT and vendor captured at purchase time."""

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="items", verbose_name="Order")
    vendor_order = models.ForeignKey(VendorOrder, on_delete=models.CASCADE, related_name="items")
    product = models.ForeignKey(
        "catalog.Product", on_delete=models.PROTECT, related_name="order_items", verbose_name="Product"
    )
    variant = models.ForeignKey(
        "catalog.ProductVariant",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="order_items",
        verbose_name="Variant",
    )
    product_name = models.CharField(max_length=255, blank=True, default="")
    product_name_ar = models.CharField(max_length=255, blank=True, default="", verbose_name="Product name (snapshot) (Arabic)")
    variant_name = models.CharField(max_length=120, blank=True, default="", verbose_name="Variant name (snapshot)")
    variant_name_ar = models.CharField(max_length=120, blank=True, default="", verbose_name="Variant name (snapshot) (Arabic)")
    variant_sku = models.CharField(max_length=96, blank=True, default="", verbose_name="Variant SKU (snapshot)")
    quantity = models.PositiveIntegerField(verbose_name="Quantity")
    unit_price = models.DecimalField(
        max_digits=12, decimal_places=2, verbose_name="Unit price", help_text="Listed price (VAT-inclusive or not, per vendor setting)."
    )
    prices_include_vat = models.BooleanField(default=True)
    vat_rate = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    discount_amount = models.DecimalField(
        max_digits=12, decimal_places=2, default=0, help_text="This line's share of the vendor coupon (VAT included); line_* are net of it."
    )
    line_net = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    vat_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    line_total = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    class Meta:
        verbose_name = "Order item"
        verbose_name_plural = "Order items"
        indexes = [models.Index(fields=["order"], name="order_line_item_order_idx")]
        constraints = [
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="order_item_quantity_positive"),
            models.CheckConstraint(
                condition=models.Q(unit_price__gte=0, line_net__gte=0, vat_amount__gte=0, discount_amount__gte=0),
                name="order_item_amounts_non_negative",
            ),
            models.CheckConstraint(
                condition=Exact(Round(models.F("line_net") + models.F("vat_amount"), 2), models.F("line_total")),
                name="order_item_total_is_net_plus_vat",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.product_id} x{self.quantity}"

    @property
    def display_name(self) -> str:
        """The product's name as the customer should read it: the Arabic one while browsing in Arabic, if known."""
        from core.i18n import is_arabic, localized

        if is_arabic():
            arabic = self.product_name_ar or getattr(self.product, "name_ar", "")
            if arabic:
                return arabic
        return self.product_name or localized(self.product, "name")



class OrderStatusHistory(TimeStampedModel):
    """Audit trail of order status transitions (vendor-order level and parent level)."""

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="status_history")
    vendor_order = models.ForeignKey(
        VendorOrder, on_delete=models.CASCADE, null=True, blank=True, related_name="status_history"
    )
    from_status = models.CharField(max_length=24, verbose_name="From status")
    to_status = models.CharField(max_length=24, verbose_name="To status")
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="order_status_changes",
        verbose_name="Changed by",
    )
    changed_at = models.DateTimeField(auto_now_add=True, db_index=True, verbose_name="Changed at")
    note = models.TextField(blank=True, verbose_name="Note")

    class Meta:
        verbose_name = "Order status history"
        verbose_name_plural = "Order status history"
        ordering = ["changed_at", "id"]
        indexes = [models.Index(fields=["order", "changed_at"], name="order_status_hist_order_idx")]

    def __str__(self) -> str:
        return f"{self.order_id}: {self.from_status} → {self.to_status}"
