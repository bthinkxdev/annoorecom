"""Celery tasks for the notifications app (email + in-app; SMS / WhatsApp automation are out of scope)."""

from __future__ import annotations

import logging

from celery import shared_task
from django.conf import settings
from django.contrib.auth import get_user_model
from django.urls import reverse

from core.money import format_aed
from notifications.services import create_notification, send_email, send_sms

logger = logging.getLogger(__name__)
User = get_user_model()


def _abs(path: str) -> str:
    return f"{settings.SITE_URL}{path}"


def _site_name() -> str:
    from core.services import get_site_settings

    return get_site_settings().site_name or "Annoor"


def staff_with_permission(codename: str):
    """Active users who hold a marketplace permission (directly, via a group, or as superuser)."""
    from django.contrib.auth.models import Permission
    from django.db.models import Q

    perm = Permission.objects.filter(codename=codename, content_type__app_label="core").first()
    q = Q(is_superuser=True)
    if perm:
        q |= Q(user_permissions=perm) | Q(groups__permissions=perm)
    return User.objects.filter(q, is_active=True).distinct()


@shared_task(name="notifications.tasks.dispatch_sms")
def dispatch_sms(*, phone: str, message: str) -> None:
    """Kept for compatibility; SMS gateway integration is outside the agreed scope (logs only)."""
    send_sms(phone=phone, message=message)


# ------------------------------------------------------------------ customers


@shared_task(name="notifications.tasks.dispatch_order_confirmation_notification")
def dispatch_order_confirmation_notification(*, order_id: int) -> None:
    """Order confirmation email with the per-vendor breakdown and the tracking reference."""
    from orders.models import Order

    order = (
        Order.objects.select_related("customer_profile__user", "currency")
        .prefetch_related("vendor_orders__vendor", "vendor_orders__items")
        .filter(pk=order_id)
        .first()
    )
    if order is None:
        return
    snapshot = order.delivery_address_snapshot or {}
    email = snapshot.get("email") or (order.customer_profile.user.email if order.customer_profile else "")
    name = snapshot.get("name") or "there"
    if not email:
        return

    lines = []
    for vo in order.vendor_orders.all():
        lines.append(f"\n{vo.vendor.store_name} ({vo.reference})")
        for item in vo.items.all():
            lines.append(f"  - {item.display_name}{' / ' + item.variant_name if item.variant_name else ''} x{item.quantity}")
        lines.append(
            f"  Delivery: AED {format_aed(vo.delivery_gross)}   VAT: AED {format_aed(vo.vat_amount)}   "
            f"Subtotal: AED {format_aed(vo.total)}"
        )
        if vo.platform_discount:
            lines.append(f"  Marketplace coupon: -AED {format_aed(vo.platform_discount)}   To pay: AED {format_aed(vo.amount_due)}")
    track = _abs(reverse("orders:track-result", kwargs={"reference": order.public_reference}))
    if order.is_cash_on_delivery:
        payment_line = f"Payment: Cash on Delivery — please keep AED {format_aed(order.total_amount)} ready."
    else:
        payment_line = f"Payment: AED {format_aed(order.total_amount)} paid by card. You have nothing to pay on delivery."
    body = (
        f"Hi {name},\n\n"
        f"Thank you for your order with {_site_name()}.\n\n"
        f"Order: {order.order_number}\n"
        f"Tracking reference: {order.public_reference}\n"
        f"{payment_line}\n"
        f"{chr(10).join(lines)}\n\n"
        f"Total (VAT included): AED {format_aed(order.total_amount)}\n\n"
        f"Track your order any time: {track}\n\n"
        f"Best regards,\n{_site_name()}"
    )
    send_email(email=email, subject=f"Order received — {order.order_number}", message=body)


@shared_task(name="notifications.tasks.dispatch_order_status_notification")
def dispatch_order_status_notification(*, order_id: int, old_status: str, new_status: str) -> None:
    """Email the customer when the (derived) parent order status changes."""
    from orders.models import Order, OrderStatus

    order = Order.objects.select_related("customer_profile__user").filter(pk=order_id).first()
    if order is None or new_status == OrderStatus.PENDING:
        return
    snapshot = order.delivery_address_snapshot or {}
    email = snapshot.get("email") or (order.customer_profile.user.email if order.customer_profile else "")
    if not email:
        return
    label = dict(OrderStatus.choices).get(new_status, new_status)
    track = _abs(reverse("orders:track-result", kwargs={"reference": order.public_reference}))
    body = (
        f"Hi {snapshot.get('name') or 'there'},\n\n"
        f"Your order {order.order_number} is now: {label}.\n\n"
        f"Track it here: {track}\n\nBest regards,\n{_site_name()}"
    )
    send_email(email=email, subject=f"Order {order.order_number} — {label}", message=body)
    if order.customer_profile_id:
        create_notification(user=order.customer_profile.user, title=f"Order {order.order_number}: {label}")


# -------------------------------------------------------------------- vendors


@shared_task(name="notifications.tasks.dispatch_vendor_new_order_notification")
def dispatch_vendor_new_order_notification(*, order_id: int) -> None:
    """Tell each vendor it has a new order to fulfil (only its own items and the delivery details)."""
    from orders.models import VendorOrder

    for vo in VendorOrder.objects.select_related("vendor__user", "order").prefetch_related("items").filter(order_id=order_id):
        items = "\n".join(f"- {i.display_name} x{i.quantity}" for i in vo.items.all())
        portal = _abs(reverse("vendors:portal-order-detail", kwargs={"pk": vo.pk}))
        if vo.order.is_cash_on_delivery:
            intro, payment_line = "You have a new Cash on Delivery order.", f"Cash to collect: AED {format_aed(vo.amount_due)}"
        else:
            intro, payment_line = "You have a new order, paid online.", "Paid by card: do not collect any money on delivery."
        send_email(
            email=vo.vendor.email,
            subject=f"New order {vo.reference}",
            message=(
                f"Hello {vo.vendor.contact_name},\n\n{intro}\n\n"
                f"Order: {vo.reference}\n{items}\n\nOrder value: AED {format_aed(vo.total)}\n"
                f"{payment_line}\n\n"
                f"Open it in your vendor portal to accept and fulfil it:\n{portal}\n\n{_site_name()}"
            ),
        )
        create_notification(user=vo.vendor.user, title=f"New order {vo.reference}", body=f"AED {format_aed(vo.total)}")


@shared_task(name="notifications.tasks.dispatch_vendor_settlement_notification")
def dispatch_vendor_settlement_notification(*, settlement_id: int) -> None:
    from finance.models import Settlement

    s = Settlement.objects.select_related("vendor__user").filter(pk=settlement_id).first()
    if s is None:
        return
    send_email(
        email=s.vendor.email,
        subject=f"Settlement recorded — AED {format_aed(s.amount)}",
        message=(
            f"Hello {s.vendor.contact_name},\n\nA settlement of AED {format_aed(s.amount)} was recorded "
            f"on {s.payment_date:%d %b %Y} ({s.get_payment_method_display()}).\n"
            f"Reference: {s.transaction_reference or '-'}\n\n{_site_name()}"
        ),
    )
    create_notification(user=s.vendor.user, title="Settlement recorded", body=f"AED {format_aed(s.amount)}")


@shared_task(name="notifications.tasks.dispatch_vendor_account_email")
def dispatch_vendor_account_email(*, vendor_id: int, kind: str, link: str = "", reason: str = "") -> None:
    """Account lifecycle emails: verify, invite, approved, rejected, suspended, reactivated, product_*."""
    from vendors.models import Vendor

    vendor = Vendor.objects.filter(pk=vendor_id).first()
    if vendor is None:
        return
    name, site = vendor.contact_name, _site_name()
    subjects_bodies = {
        "verify": (
            f"Verify your email — {site}",
            f"Hello {name},\n\nPlease verify your email address to finish setting up {vendor.store_name}:\n{link}\n\n"
            f"The link is valid for 48 hours.",
        ),
        "invite": (
            f"Your {site} vendor account is ready",
            f"Hello {name},\n\nOur team created a vendor account for {vendor.store_name}. "
            f"Set your password to get started:\n{link}\n\nThis secure link expires in 7 days.",
        ),
        "approved": (
            f"Your store is approved — {site}",
            f"Hello {name},\n\n{vendor.store_name} has been approved. You can now publish products and sell.\n"
            f"Sign in: {_abs(reverse('vendors:login'))}",
        ),
        "rejected": (
            f"Update on your vendor application — {site}",
            f"Hello {name},\n\nWe are unable to approve {vendor.store_name} at this time.\n"
            f"{('Reason: ' + reason) if reason else ''}",
        ),
        "suspended": (
            f"Your store has been suspended — {site}",
            f"Hello {name},\n\n{vendor.store_name} has been suspended and is closed to new orders."
            f"{(chr(10) + 'Reason: ' + reason) if reason else ''}",
        ),
        "reactivated": (
            f"Your store is active again — {site}",
            f"Hello {name},\n\n{vendor.store_name} has been reactivated.",
        ),
        "product_approved": (
            f"Product approved — {site}",
            f"Hello {name},\n\nA product was approved and is now live: {reason}",
        ),
        "product_rejected": (
            f"Product not approved — {site}",
            f"Hello {name},\n\nA product was not approved: {reason}",
        ),
    }
    if kind not in subjects_bodies:
        return
    subject, body = subjects_bodies[kind]
    send_email(email=vendor.email, subject=subject, message=body + f"\n\n{site}")
    if kind in ("approved", "rejected", "suspended", "reactivated", "product_approved", "product_rejected"):
        create_notification(user=vendor.user, title=subject)


# ---------------------------------------------------------------- staff / admin


@shared_task(name="notifications.tasks.dispatch_new_order_admin_notification")
def dispatch_new_order_admin_notification(*, order_id: int) -> None:
    """Alert the configured address and every staff member who manages orders."""
    from core.services import get_site_settings
    from orders.models import Order

    order = (
        Order.objects.select_related("currency")
        .prefetch_related("vendor_orders__vendor")
        .filter(pk=order_id)
        .first()
    )
    if order is None:
        return
    vendors = ", ".join(vo.vendor.store_name for vo in order.vendor_orders.all())
    for user in staff_with_permission("manage_orders"):
        create_notification(
            user=user,
            title=f"New order {order.order_number}",
            body=f"AED {format_aed(order.total_amount)} — {vendors}",
        )
    site = get_site_settings()
    if site.order_notification_email:
        send_email(
            email=site.order_notification_email,
            subject=f"New order {order.order_number} — {order.get_source_display()}",
            message=(
                f"Order {order.order_number} ({order.public_reference})\n"
                f"Source: {order.get_source_display()}\nVendors: {vendors}\n"
                f"Customer: {order.customer_display_name}\n"
                f"Total: AED {format_aed(order.total_amount)} ({order.payment_method_display})"
            ),
        )


@shared_task(name="notifications.tasks.dispatch_staff_alert")
def dispatch_staff_alert(*, permission: str, title: str, body: str = "", email: bool = True) -> None:
    """In-app (and optionally admin email) alert for staff holding ``permission``."""
    from core.services import get_site_settings

    for user in staff_with_permission(permission):
        create_notification(user=user, title=title, body=body)
    site = get_site_settings()
    address = site.order_notification_email or site.contact_email
    if email and address:
        send_email(email=address, subject=title, message=body or title)


@shared_task(name="notifications.tasks.dispatch_email")
def dispatch_email(*, email: str, subject: str, message: str) -> None:
    """Send an email asynchronously via Celery."""
    send_email(email=email, subject=subject, message=message)
