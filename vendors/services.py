"""Vendor onboarding, approval and store-management business rules.

Verification is by email only (SMS/OTP is out of scope). Links are signed with
Django's ``signing`` and time-limited; no password is ever emailed or shown to staff.
"""

from __future__ import annotations

import logging
import re
import secrets
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Optional

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import signing
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify

from core import audit
from core.validators import format_uae_mobile
from finance.models import CommissionType
from vendors.models import ApprovalMode, Vendor, VendorStatus

logger = logging.getLogger(__name__)
User = get_user_model()

_VERIFY_SALT = "vendors.verify-email"
_INVITE_SALT = "vendors.invitation"
RESERVED_SLUGS = {"new", "register", "login", "logout", "admin", "dashboard", "static", "media"}


class VendorError(Exception):
    """A vendor operation was rejected."""


# ---------------------------------------------------------------------------- slugs


def generate_unique_slug(name: str, *, exclude_pk: Optional[int] = None) -> str:
    base = slugify(name)[:60] or "store"
    if base in RESERVED_SLUGS:
        base = f"{base}-store"
    slug, n = base, 2
    while Vendor.objects.filter(slug=slug).exclude(pk=exclude_pk).exists():
        slug = f"{base}-{n}"
        n += 1
    return slug


# -------------------------------------------------------------------- signed tokens


def make_token(vendor: Vendor, salt: str) -> str:
    return signing.dumps({"v": vendor.pk, "e": vendor.user.email}, salt=salt)


def read_token(token: str, salt: str, max_age: int) -> Vendor:
    """Return the vendor for a valid token, or raise VendorError."""
    try:
        data = signing.loads(token, salt=salt, max_age=max_age)
    except signing.SignatureExpired as exc:
        raise VendorError("This link has expired. Please request a new one.") from exc
    except signing.BadSignature as exc:
        raise VendorError("This link is not valid.") from exc
    vendor = Vendor.objects.select_related("user").filter(pk=data.get("v"), user__email=data.get("e")).first()
    if vendor is None:
        raise VendorError("This link is no longer valid.")
    return vendor


def _send(vendor: Vendor, kind: str, *, link: str = "", reason: str = "") -> None:
    from notifications.tasks import dispatch_vendor_account_email

    vendor_id = vendor.pk
    transaction.on_commit(
        lambda: dispatch_vendor_account_email.delay(vendor_id=vendor_id, kind=kind, link=link, reason=reason)
    )


def _staff_alert(permission: str, title: str, body: str = "") -> None:
    from notifications.tasks import dispatch_staff_alert

    transaction.on_commit(lambda: dispatch_staff_alert.delay(permission=permission, title=title, body=body))


def verification_link(vendor: Vendor) -> str:
    token = make_token(vendor, _VERIFY_SALT)
    return f"{settings.SITE_URL}{reverse('vendors:verify-email', kwargs={'token': token})}"


def invitation_link(vendor: Vendor) -> str:
    token = make_token(vendor, _INVITE_SALT)
    return f"{settings.SITE_URL}{reverse('vendors:accept-invite', kwargs={'token': token})}"


def validate_commission(commission_type, rate) -> tuple[str, Decimal]:
    """Validate a vendor's commission terms; returns ``(type, rate)`` or raises VendorError."""
    if commission_type not in CommissionType.values:
        raise VendorError("Choose a commission type.")
    raw = str(rate).strip() if rate is not None else ""
    if raw == "":
        raise VendorError("Enter the commission rate.")
    try:
        value = Decimal(raw)
    except InvalidOperation:
        raise VendorError("Enter a valid commission rate.")
    if not value.is_finite() or value < 0:
        raise VendorError("The commission rate cannot be negative.")
    if commission_type == CommissionType.PERCENT and value > 100:
        raise VendorError("A commission percentage cannot exceed 100.")
    if value >= Decimal("1000000"):
        raise VendorError("The commission rate is too large.")
    return commission_type, value.quantize(Decimal("0.0001"), ROUND_HALF_UP)


def _initial_approval_mode() -> str:
    return ApprovalMode.MANUAL


# ------------------------------------------------------------------ registration


@transaction.atomic
def register_vendor(
    *,
    business_name: str,
    contact_name: str,
    email: str,
    phone: str,
    password: str,
    store_name: str,
    emirate: str = "",
    city: str = "",
    description: str = "",
    logo=None,
    banner=None,
) -> Vendor:
    """
    Self-registration (PRD §5.1, three steps collapsed into one service call).

    Creates the login, the vendor and its storefront. The vendor must verify its email and is
    Pending Approval until a Super Admin approves it and agrees its commission.
    """
    from core.services import get_site_settings

    if not get_site_settings().vendor_registration_open:
        raise VendorError("Vendor registration is currently closed.")
    email = email.strip().lower()
    if User.objects.filter(Q(username__iexact=email) | Q(email__iexact=email)).exists():
        raise VendorError("An account with this email already exists.")
    phone_norm = format_uae_mobile(phone)
    if not phone_norm:
        raise VendorError("Enter a valid UAE mobile number.")

    user = User.objects.create_user(username=email, email=email, password=password, first_name=contact_name[:150])
    vendor = Vendor.objects.create(
        user=user,
        business_name=business_name.strip(),
        contact_name=contact_name.strip(),
        phone=phone_norm,
        status=VendorStatus.PENDING,
        approval_mode=_initial_approval_mode(),
        store_name=store_name.strip(),
        emirate=emirate,
        city=city.strip(),
        slug=generate_unique_slug(store_name),
        description=description,
        logo=logo,
        banner=banner,
        email_verified=False,
    )
    _send(vendor, "verify", link=verification_link(vendor))
    _staff_alert("manage_vendors", f"New vendor application: {vendor.store_name}", f"{vendor.business_name} ({vendor.email})")
    audit.record(category="vendor", action="vendor.registered", obj=vendor, actor=user,
                 changes={"store": vendor.store_name, "via": "self-registration"})
    return vendor


@transaction.atomic
def create_vendor_by_staff(
    *,
    staff_user,
    business_name: str,
    contact_name: str,
    email: str,
    phone: str,
    store_name: str,
    emirate: str = "",
    city: str = "",
    description: str = "",
    logo=None,
    banner=None,
    commission_type: Optional[str] = None,
    commission_rate=None,
) -> Vendor:
    """
    Staff-created vendor: no password is set or shared — the vendor gets a secure invitation link.

    The Super Admin can set the commission here; otherwise it must be set before approval.
    """
    commission = validate_commission(commission_type, commission_rate) if commission_rate not in (None, "") else None
    email = email.strip().lower()
    if User.objects.filter(Q(username__iexact=email) | Q(email__iexact=email)).exists():
        raise VendorError("An account with this email already exists.")
    phone_norm = format_uae_mobile(phone)
    if not phone_norm:
        raise VendorError("Enter a valid UAE mobile number.")

    user = User(username=email, email=email, first_name=contact_name[:150])
    user.set_unusable_password()
    user.save()
    vendor = Vendor.objects.create(
        user=user,
        business_name=business_name.strip(),
        contact_name=contact_name.strip(),
        phone=phone_norm,
        status=VendorStatus.PENDING,
        approval_mode=_initial_approval_mode(),
        store_name=store_name.strip(),
        emirate=emirate,
        city=city.strip(),
        slug=generate_unique_slug(store_name),
        description=description,
        logo=logo,
        banner=banner,
        email_verified=False,
        invitation_pending=True,
        created_by_staff=staff_user,
        **({"commission_type": commission[0], "commission_rate": commission[1]} if commission else {}),
    )
    _send(vendor, "invite", link=invitation_link(vendor))
    audit.record(category="vendor", action="vendor.created_by_staff", obj=vendor, actor=staff_user,
                 changes={"store": vendor.store_name})
    return vendor


@transaction.atomic
def verify_email(*, token: str) -> Vendor:
    vendor = read_token(token, _VERIFY_SALT, settings.VENDOR_EMAIL_VERIFY_MAX_AGE)
    if vendor.email_verified:
        return vendor
    vendor.email_verified = True
    vendor.save(update_fields=["email_verified", "updated_at"])
    audit.record(category="vendor", action="vendor.email_verified", obj=vendor, actor=vendor.user)
    return vendor


def resend_verification(*, email: str) -> None:
    vendor = Vendor.objects.select_related("user").filter(user__email__iexact=email.strip(), email_verified=False, invitation_pending=False).first()
    if vendor:
        _send(vendor, "verify", link=verification_link(vendor))


@transaction.atomic
def accept_invitation(*, token: str, password: str) -> Vendor:
    """Staff-created vendor sets its own password from the secure link (also verifies the email)."""
    vendor = read_token(token, _INVITE_SALT, settings.VENDOR_INVITE_MAX_AGE)
    if not vendor.invitation_pending:
        raise VendorError("This invitation has already been used.")
    user = vendor.user
    user.set_password(password)
    user.save(update_fields=["password"])
    vendor.invitation_pending = False
    vendor.email_verified = True
    vendor.save(update_fields=["invitation_pending", "email_verified", "updated_at"])
    audit.record(category="vendor", action="vendor.invitation_accepted", obj=vendor, actor=user)
    return vendor


def find_vendor_for_login(identifier: str) -> Optional[Vendor]:
    """Vendors may sign in with email or mobile number."""
    identifier = identifier.strip()
    if "@" in identifier:
        return Vendor.objects.select_related("user").filter(user__email__iexact=identifier).first()
    phone = format_uae_mobile(identifier)
    return Vendor.objects.select_related("user").filter(phone=phone).first() if phone else None


# ------------------------------------------------------------- admin status changes


def _require_status(vendor: Vendor, allowed: set[str], action: str) -> None:
    if vendor.status not in allowed:
        raise VendorError(f"Cannot {action} a vendor that is {vendor.get_status_display().lower()}.")


@transaction.atomic
def set_commission(*, vendor: Vendor, commission_type, commission_rate, actor) -> Vendor:
    """Set the vendor's commission (Super Admin). Applies to new orders only; the change is audited by the model hook."""
    vendor.commission_type, vendor.commission_rate = validate_commission(commission_type, commission_rate)
    vendor.save(update_fields=["commission_type", "commission_rate", "updated_at"])
    return vendor


@transaction.atomic
def approve_vendor(*, vendor: Vendor, actor, commission_type=None, commission_rate=None) -> Vendor:
    """Approve a vendor. Its commission must be agreed first: pass it here or have it already set."""
    _require_status(vendor, {VendorStatus.PENDING, VendorStatus.REJECTED}, "approve")
    if commission_rate not in (None, ""):
        vendor.commission_type, vendor.commission_rate = validate_commission(commission_type, commission_rate)
    if vendor.commission_rate is None:
        raise VendorError("Set the vendor's commission before approving.")
    vendor.status = VendorStatus.ACTIVE
    vendor.status_reason = ""
    vendor.approved_at = timezone.now()
    vendor.approved_by = actor
    vendor.save(update_fields=[
        "status", "status_reason", "approved_at", "approved_by", "commission_type", "commission_rate", "updated_at",
    ])
    _send(vendor, "approved")
    audit.record(category="vendor", action="vendor.approved", obj=vendor, actor=actor)
    return vendor


@transaction.atomic
def reject_vendor(*, vendor: Vendor, actor, reason: str = "") -> Vendor:
    _require_status(vendor, {VendorStatus.PENDING}, "reject")
    vendor.status = VendorStatus.REJECTED
    vendor.status_reason = reason[:255]
    vendor.save(update_fields=["status", "status_reason", "updated_at"])
    _send(vendor, "rejected", reason=reason)
    audit.record(category="vendor", action="vendor.rejected", obj=vendor, actor=actor, changes={"reason": reason})
    return vendor


@transaction.atomic
def suspend_vendor(*, vendor: Vendor, actor, reason: str = "") -> Vendor:
    """Storefront closes to new purchases immediately; existing orders stay accessible."""
    _require_status(vendor, {VendorStatus.ACTIVE}, "suspend")
    vendor.status = VendorStatus.SUSPENDED
    vendor.status_reason = reason[:255]
    vendor.save(update_fields=["status", "status_reason", "updated_at"])
    _send(vendor, "suspended", reason=reason)
    audit.record(category="vendor", action="vendor.suspended", obj=vendor, actor=actor, changes={"reason": reason})
    return vendor


@transaction.atomic
def reactivate_vendor(*, vendor: Vendor, actor) -> Vendor:
    _require_status(vendor, {VendorStatus.SUSPENDED}, "reactivate")
    vendor.status = VendorStatus.ACTIVE
    vendor.status_reason = ""
    vendor.save(update_fields=["status", "status_reason", "updated_at"])
    _send(vendor, "reactivated")
    audit.record(category="vendor", action="vendor.reactivated", obj=vendor, actor=actor)
    return vendor


@transaction.atomic
def set_approval_mode(*, vendor: Vendor, mode: str, actor) -> Vendor:
    """Switch a vendor between automatic and manual product approval (audited by the model hook too)."""
    if mode not in ApprovalMode.values:
        raise VendorError("Unknown approval mode.")
    if vendor.approval_mode != mode:
        vendor.approval_mode = mode
        vendor.save(update_fields=["approval_mode", "updated_at"])
        # switching to auto publishes anything that was waiting
        if mode == ApprovalMode.AUTO:
            from catalog.models import ApprovalStatus, Product

            Product.objects.filter(vendor=vendor, approval_status=ApprovalStatus.PENDING).update(
                approval_status=ApprovalStatus.APPROVED
            )
    return vendor


# --------------------------------------------------------------- product approval


def initial_approval_status(*, vendor: Vendor, actor) -> str:
    """
    Approval state for a new/changed product.

    Staff and Super Admin uploads are trusted and auto-approved; a vendor's own uploads follow
    that vendor's approval mode.
    """
    from catalog.models import ApprovalStatus

    is_vendor_actor = (
        actor is not None
        and getattr(actor, "is_authenticated", False)
        and not actor.is_staff
        and Vendor.objects.filter(user=actor, pk=vendor.pk).exists()
    )
    if is_vendor_actor and vendor.requires_manual_product_approval:
        return ApprovalStatus.PENDING
    return ApprovalStatus.APPROVED


def _unique_product_slug(name: str) -> str:
    from catalog.models import Product

    base = slugify(name)[:240] or "product"
    slug = base
    while Product.objects.filter(slug=slug).exists():
        slug = f"{base}-{secrets.token_hex(2)}"
    return slug


def _generate_sku(vendor: Vendor) -> str:
    from catalog.models import Product

    while True:
        sku = f"V{vendor.pk}-{secrets.token_hex(3).upper()}"
        if not Product.objects.filter(sku=sku).exists():
            return sku


def create_quick_product(*, vendor: Vendor, actor, name: str, price, stock_quantity: int, images,
                         mrp=None, category=None, sku: str = "", name_ar: str = ""):
    """
    One-step product creation: photos (the first is the cover), name, price and stock are all that is
    needed. SKU, slug, original price and category are filled in when not given (a product with no
    chosen category goes to 'Uncategorized' until the vendor or staff move it). The vendor's
    approval policy applies exactly as for the full product form.
    """
    from catalog.models import ApprovalStatus, Category, Product, ProductImage

    if category is None:
        category, _ = Category.objects.get_or_create(slug="uncategorized", defaults={"name": "Uncategorized"})
    with transaction.atomic():
        product = Product.objects.create(
            vendor=vendor, name=name, name_ar=name_ar, slug=_unique_product_slug(name), sku=sku or _generate_sku(vendor),
            category=category, base_price=price, mrp=mrp or price, purchase_price=Decimal("0"),
            stock_quantity=stock_quantity, created_by=actor, updated_by=actor,
            approval_status=initial_approval_status(vendor=vendor, actor=actor),
        )
        for position, image in enumerate(images):
            ProductImage.objects.create(
                product=product, image=image, alt_text=name[:255], alt_text_ar=name_ar[:255],
                display_order=position, is_primary=position == 0,
            )
    audit.record(category="product", action="product.created", obj=product, actor=actor,
                 changes={"vendor": vendor.store_name, "price": product.base_price, "stock": product.stock_quantity,
                          "approval": product.approval_status})
    if product.approval_status == ApprovalStatus.PENDING:
        notify_product_submitted(product)
    return product


def save_product_photos(*, product, photos) -> None:
    """Make ``photos`` (kept ProductImage rows and new uploads, in order) the product's photos; the first is the cover."""
    from catalog.models import ProductImage

    kept = [photo.pk for photo in photos if isinstance(photo, ProductImage)]
    product.images.exclude(pk__in=kept).delete()
    for position, photo in enumerate(photos):
        if isinstance(photo, ProductImage):
            photo.display_order, photo.is_primary = position, position == 0
            photo.save(update_fields=["display_order", "is_primary", "updated_at"])
        else:
            ProductImage.objects.create(
                product=product, image=photo, alt_text=product.name[:255], alt_text_ar=product.name_ar[:255],
                display_order=position, is_primary=position == 0,
            )


@transaction.atomic
def approve_product(*, product, actor):
    from catalog.models import ApprovalStatus

    product.approval_status = ApprovalStatus.APPROVED
    product.rejection_reason = ""
    product.updated_by = actor
    product.save(update_fields=["approval_status", "rejection_reason", "updated_by", "updated_at"])
    _send(product.vendor, "product_approved", reason=product.name)
    audit.record(category="product", action="product.approved", obj=product, actor=actor)
    return product


@transaction.atomic
def reject_product(*, product, actor, reason: str = ""):
    from catalog.models import ApprovalStatus

    product.approval_status = ApprovalStatus.REJECTED
    product.rejection_reason = reason[:255]
    product.updated_by = actor
    product.save(update_fields=["approval_status", "rejection_reason", "updated_by", "updated_at"])
    _send(product.vendor, "product_rejected", reason=f"{product.name} — {reason}")
    audit.record(category="product", action="product.rejected", obj=product, actor=actor, changes={"reason": reason})
    return product


def notify_product_submitted(product) -> None:
    _staff_alert("manage_products", f"Product awaiting approval: {product.name}", f"Vendor: {product.vendor.store_name}")


def send_password_setup_email(user) -> None:
    """
    Email a secure password-setup link to an account created without a password (staff).

    Django's PasswordResetForm skips accounts with an unusable password, so the link is built
    directly; it is the same signed, single-use, expiring token the reset flow validates.
    """
    from django.contrib.auth.tokens import default_token_generator
    from django.utils.encoding import force_bytes
    from django.utils.http import urlsafe_base64_encode

    from core.services import get_site_settings
    from notifications.services import send_email

    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    link = f"{settings.SITE_URL}{reverse('vendors:password-reset-confirm', kwargs={'uidb64': uid, 'token': token})}"
    site = get_site_settings().site_name or "Annoor"
    body = (
        f"Hello {user.first_name or ''},\n\n"
        f"An account was created for you on {site}. Set your password here:\n{link}\n\n"
        f"This link expires, and no password was ever shared with anyone.\n\n{site}"
    )
    send_email(email=user.email, subject=f"Set your {site} password", message=body)


# ----------------------------------------------------------------------- store rating

RATING_QUANT = Decimal("0.01")


def compute_vendor_rating(*, initial: Optional[Decimal], review_total: int, review_count: int) -> Optional[Decimal]:
    """
    Blend the admin's starting rating with approved product reviews.

    The starting rating acts as ``VENDOR_RATING_PRIOR_WEIGHT`` imaginary reviews, so a brand-new store
    shows the admin's number and drifts to its customers' verdict as real reviews accumulate. With no
    starting rating the rating is the plain review average; with neither, there is no rating.
    """
    if review_count == 0:
        return initial.quantize(RATING_QUANT, ROUND_HALF_UP) if initial is not None else None
    if initial is None:
        value = Decimal(review_total) / review_count
    else:
        weight = Decimal(getattr(settings, "VENDOR_RATING_PRIOR_WEIGHT", 5))
        value = (initial * weight + review_total) / (weight + review_count)
    return min(Decimal("5"), max(Decimal("0"), value)).quantize(RATING_QUANT, ROUND_HALF_UP)


def recalculate_vendor_ratings(*, vendor_ids: Optional[list[int]] = None) -> int:
    """
    Recompute and store ``rating`` / ``rating_count`` for every vendor (or just ``vendor_ids``).

    Query budget: 1 aggregate over approved reviews + 1 vendor SELECT + 1 bulk UPDATE, however many
    vendors there are. Returns how many vendors changed.
    """
    from catalog.models import ModerationStatus, Review

    reviews = Review.objects.filter(moderation_status=ModerationStatus.APPROVED, product__vendor__isnull=False)
    if vendor_ids is not None:
        reviews = reviews.filter(product__vendor_id__in=vendor_ids)
    stats = {
        row["product__vendor_id"]: (row["total"], row["n"])
        for row in reviews.values("product__vendor_id").annotate(total=Sum("rating"), n=Count("id"))
    }
    vendors = Vendor.objects.all() if vendor_ids is None else Vendor.objects.filter(pk__in=vendor_ids)
    now = timezone.now()
    changed = []
    for vendor in vendors:
        total, count = stats.get(vendor.pk, (0, 0))
        rating = compute_vendor_rating(initial=vendor.initial_rating, review_total=total, review_count=count)
        if rating != vendor.rating or count != vendor.rating_count:
            vendor.rating, vendor.rating_count, vendor.rating_updated_at = rating, count, now
            changed.append(vendor)
    if changed:
        Vendor.objects.bulk_update(changed, ["rating", "rating_count", "rating_updated_at"])
    return len(changed)


@transaction.atomic
def set_initial_rating(*, vendor: Vendor, value: str, actor) -> Vendor:
    """Admin sets (or clears, with an empty value) the starting rating; the displayed rating updates at once."""
    raw = (value or "").strip()
    if raw == "":
        rating = None
    else:
        try:
            rating = Decimal(raw).quantize(RATING_QUANT, ROUND_HALF_UP)
        except InvalidOperation:
            raise VendorError("Enter a rating between 0 and 5.")
        if not Decimal("0") <= rating <= Decimal("5"):
            raise VendorError("The rating must be between 0 and 5.")
    previous = vendor.initial_rating
    vendor.initial_rating = rating
    vendor.save(update_fields=["initial_rating", "updated_at"])
    recalculate_vendor_ratings(vendor_ids=[vendor.pk])
    vendor.refresh_from_db(fields=["rating", "rating_count", "rating_updated_at"])
    audit.record(
        category="vendor", action="vendor.rating_set", obj=vendor, actor=actor,
        changes={"store": vendor.store_name, "from": previous, "to": rating, "displayed": vendor.rating},
    )
    return vendor
