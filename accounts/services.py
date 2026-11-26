"""Write operations and business rules for the accounts app."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import timedelta
from typing import Optional

from django.conf import settings
from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone
from django.utils.translation import gettext as _

from accounts.exceptions import (
    GoogleAuthError,
    OTPMaxAttemptsError,
    OTPMismatchError,
    OTPRateLimitError,
    OTPVerificationError,
    PrivilegedAccountError,
)
from accounts.models import (
    Address,
    CustomerProfile,
    OTPPurpose,
    EmailOTPRequest,
)
from core import throttle
from core.selectors import get_default_currency

UserModel = get_user_model()

OTP_LENGTH = 6
OTP_RATE_LIMIT_MAX = 3           # codes per email per window
OTP_RATE_LIMIT_WINDOW = 600
OTP_VERIFY_EMAIL_LIMIT = 10      # failed verifications per email per window
OTP_VERIFY_IP_LIMIT = 20         # failed verifications per client IP per window
OTP_VERIFY_WINDOW = 900


def is_privileged_user(user) -> bool:
    """Staff, superusers, dashboard-role holders and vendors never sign in through the customer flows."""
    if user.is_staff or user.is_superuser or hasattr(user, "vendor"):
        return True
    return user.groups.exists() or user.user_permissions.exists()


@transaction.atomic
def register_customer_email(*, email: str, password: str, name: str) -> CustomerProfile:
    """
    Create a NEW customer with a password (service-level helper; there is no public view for it).

    An existing user is never modified: customer sign-in is by emailed code, and a registration form
    that could set the password of an address someone else owns is an account takeover.
    """
    currency = get_default_currency()
    if currency is None:
        raise ValueError("No default currency configured.")

    name_parts = name.strip().split(" ", 1)
    normalized_email = email.strip().lower()
    if UserModel.objects.filter(Q(email__iexact=normalized_email) | Q(username__iexact=normalized_email)).exists():
        raise ValueError("Email is already registered.")
    user = UserModel.objects.create_user(
        username=normalized_email,
        email=normalized_email,
        password=password,
        first_name=name_parts[0],
        last_name=name_parts[1] if len(name_parts) > 1 else "",
    )
    return CustomerProfile.objects.create(user=user, preferred_currency=currency)


def ensure_customer_profile_for_user(*, user: User) -> CustomerProfile:
    """
    Return or create a CustomerProfile for any authenticated user.

    Used when corporate users place retail orders via the shared checkout path.
    """
    profile = getattr(user, "customer_profile", None)
    if profile is not None:
        return profile
    currency = get_default_currency()
    if currency is None:
        raise ValueError("No default currency configured.")

    return CustomerProfile.objects.create(user=user, preferred_currency=currency, phone="")


def authenticate_email(*, email: str, password: str) -> Optional[User]:
    """
    Authenticate a user by email and password.

    Params:
        email: Registered email address.
        password: Raw password.
    Returns:
        User instance on success, None on failure.
    """
    user = authenticate(username=email, password=password)
    return user


@transaction.atomic
def authenticate_google(*, google_id_token: str) -> CustomerProfile:
    """
    Verify a Google ID token and return or create the customer profile.

    Params:
        google_id_token: Google Sign-In JWT from the client.
    Returns:
        CustomerProfile for the authenticated Google user.
    Raises:
        GoogleAuthError: Token verification failed.
    """
    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token

    if not settings.GOOGLE_CLIENT_ID:
        raise GoogleAuthError("Google sign-in is not configured.")
    try:
        id_info = id_token.verify_oauth2_token(
            google_id_token,
            google_requests.Request(),
            settings.GOOGLE_CLIENT_ID,
        )
    except Exception as exc:
        raise GoogleAuthError("Invalid Google ID token.") from exc

    # An unverified address proves nothing: anyone can create a Google account claiming it.
    if id_info.get("email_verified") is not True:
        raise GoogleAuthError("Google account email is not verified.")
    email = (id_info.get("email") or "").strip().lower()
    if not email:
        raise GoogleAuthError("Google account has no email address.")

    given_name = id_info.get("given_name", "")
    family_name = id_info.get("family_name", "")

    user = UserModel.objects.filter(Q(email__iexact=email) | Q(username__iexact=email)).order_by("id").first()
    if user is None:
        user = UserModel(username=email, email=email, first_name=given_name, last_name=family_name)
        user.set_unusable_password()
        user.save()
    elif is_privileged_user(user) or not user.is_active:
        raise GoogleAuthError("This account cannot sign in with Google.")

    profile, profile_created = CustomerProfile.objects.get_or_create(
        user=user,
        defaults={"preferred_currency": get_default_currency()},
    )
    if profile_created and profile.preferred_currency is None:
        profile.preferred_currency = get_default_currency()
        profile.save(update_fields=["preferred_currency", "updated_at"])

    return profile


@transaction.atomic
def set_default_address(*, customer_profile: CustomerProfile, address_id: int) -> Address:
    """
    Atomically set one address as the customer's default.

    Uses select_for_update to prevent concurrent calls leaving two defaults.
    Params:
        customer_profile: Owner profile.
        address_id: Primary key of the address to promote.
    Returns:
        Updated Address instance.
    """
    addresses = Address.objects.select_for_update().filter(customer_profile=customer_profile)
    address = addresses.get(pk=address_id)
    addresses.exclude(pk=address_id).update(is_default=False)
    address.is_default = True
    address.save(update_fields=["is_default", "updated_at"])
    customer_profile.default_address = address
    customer_profile.save(update_fields=["default_address", "updated_at"])
    return address


@transaction.atomic
def update_address(
    *,
    customer_profile: CustomerProfile,
    address_id: int,
    label: str,
    line1: str,
    line2: str,
    city: str,
    state: str = "",
    pincode: str = "",
    is_default: bool = False,
) -> Address:
    """
    Update an existing address and optionally promote it to default.

    Params:
        customer_profile: Owner profile.
        address_id: Primary key of the address to update.
        label: Address label.
        line1: Primary address line.
        line2: Secondary address line.
        city: City name.
        state: State or province.
        pincode: Postal or PIN code.
        is_default: When True, demotes other defaults atomically.
    Returns:
        Updated Address instance.
    """
    address = Address.objects.get(pk=address_id, customer_profile=customer_profile)
    address.label = label
    address.line1 = line1
    address.line2 = line2
    address.city = city
    address.state = state
    address.pincode = pincode
    address.save(update_fields=["label", "line1", "line2", "city", "state", "pincode", "updated_at"])
    if is_default:
        return set_default_address(customer_profile=customer_profile, address_id=address.pk)
    return address


@transaction.atomic
def create_address(
    *,
    customer_profile: CustomerProfile,
    label: str,
    line1: str,
    line2: str,
    city: str,
    state: str = "",
    pincode: str = "",
    is_default: bool = False,
) -> Address:
    """
    Create a new address for a customer, optionally setting it as default.

    Params:
        customer_profile: Owner profile.
        label: Address label.
        line1: Primary address line.
        line2: Secondary address line.
        city: City name.
        state: State or province.
        pincode: Postal or PIN code.
        is_default: When True, demotes other defaults atomically.
    Returns:
        Created Address instance.
    """
    address = Address.objects.create(
        customer_profile=customer_profile,
        label=label,
        line1=line1,
        line2=line2,
        city=city,
        state=state,
        pincode=pincode,
        is_default=False,
    )
    if is_default:
        return set_default_address(customer_profile=customer_profile, address_id=address.pk)
    return address


@transaction.atomic
def delete_address(*, customer_profile: CustomerProfile, address_id: int) -> None:
    """
    Delete an address and clear profile.default_address if it pointed here.

    Params:
        customer_profile: Owner profile.
        address_id: Primary key of the address to remove.
    """
    address = Address.objects.get(pk=address_id, customer_profile=customer_profile)
    if customer_profile.default_address_id == address.pk:
        customer_profile.default_address = None
        customer_profile.save(update_fields=["default_address", "updated_at"])
    address.delete()




# --------------------------------------------------------------------------- email one-time codes


def _generate_email_otp_code() -> str:
    """Return a cryptographically secure ``OTP_LENGTH``-digit code."""
    return f"{secrets.randbelow(10 ** OTP_LENGTH):0{OTP_LENGTH}d}"


def _hash_otp(email: str, purpose: str, code: str) -> str:
    """Keyed hash (HMAC-SHA256 with SECRET_KEY) bound to the address and purpose it was issued for."""
    message = f"{email}\0{purpose}\0{code}".encode("utf-8")
    return hmac.new(settings.SECRET_KEY.encode("utf-8"), message, hashlib.sha256).hexdigest()


def _clean_purpose(purpose: str) -> str:
    if purpose not in OTPPurpose.values:
        raise OTPVerificationError(_("This verification request is not valid."))
    return purpose


def request_email_otp(*, email: str, purpose: str) -> Optional[EmailOTPRequest]:
    """
    Issue a fresh code for ``email`` and email it. Earlier unused codes for the same purpose are voided.

    Returns None (and sends nothing) when the address must not receive a code: a password reset for an
    address with no eligible account, or a customer sign-in for a staff / vendor account. The caller shows
    the same response either way so nobody can probe which addresses are registered.
    Raises ``OTPRateLimitError`` past ``OTP_RATE_LIMIT_MAX`` codes per address per window.
    """
    from notifications.services import send_email

    purpose = _clean_purpose(purpose)
    normalized_email = email.strip().lower()

    if throttle.hit("otp_request:email", f"{normalized_email}:{purpose}", limit=OTP_RATE_LIMIT_MAX, window=OTP_RATE_LIMIT_WINDOW):
        raise OTPRateLimitError(_("Too many verification codes requested. Please try again later."))

    user = UserModel.objects.filter(Q(email__iexact=normalized_email) | Q(username__iexact=normalized_email)).order_by("id").first()
    if user is not None and (is_privileged_user(user) or not user.is_active):
        return None
    if purpose == OTPPurpose.PASSWORD_RESET and user is None:
        return None

    otp_code = _generate_email_otp_code()
    with transaction.atomic():
        EmailOTPRequest.objects.filter(email=normalized_email, purpose=purpose, is_used=False).update(is_used=True)
        otp_request = EmailOTPRequest.objects.create(
            email=normalized_email,
            otp_hash=_hash_otp(normalized_email, purpose, otp_code),
            purpose=purpose,
            expires_at=timezone.now() + timedelta(seconds=settings.ACCOUNTS_OTP_EXPIRY_SECONDS),
        )

    minutes = max(1, settings.ACCOUNTS_OTP_EXPIRY_SECONDS // 60)
    send_email(
        email=normalized_email,
        subject=_("Your Annoor Verification Code"),
        message=_("Your verification code is: %(code)s. It is valid for %(minutes)d minutes. If you did not request it, ignore this email.")
        % {"code": otp_code, "minutes": minutes},
    )
    return otp_request


def verify_email_otp(*, email: str, otp_code: str, purpose: str, ip: str = "") -> EmailOTPRequest:
    """
    Check a submitted code and consume it. A code verifies only for the address and purpose it was issued for.

    Every guess is charged BEFORE it is compared (atomic ``F()`` increment guarded by the attempt cap), so
    concurrent requests cannot exceed ``ACCOUNTS_OTP_MAX_ATTEMPTS``; the code is voided once the cap is hit.
    Consumption is a conditional UPDATE, so a replay or a race can succeed at most once. Failed checks are
    also throttled per address and per client IP.
    """
    purpose = _clean_purpose(purpose)
    normalized_email = email.strip().lower()
    submitted = (otp_code or "").strip()

    if throttle.blocked("otp_verify:email", normalized_email, limit=OTP_VERIFY_EMAIL_LIMIT, window=OTP_VERIFY_WINDOW) or (
        ip and throttle.blocked("otp_verify:ip", ip, limit=OTP_VERIFY_IP_LIMIT, window=OTP_VERIFY_WINDOW)
    ):
        raise OTPMaxAttemptsError(_("Too many incorrect attempts. Please try again later."))

    def fail(error: OTPVerificationError) -> OTPVerificationError:
        throttle.hit("otp_verify:email", normalized_email, limit=OTP_VERIFY_EMAIL_LIMIT, window=OTP_VERIFY_WINDOW)
        if ip:
            throttle.hit("otp_verify:ip", ip, limit=OTP_VERIFY_IP_LIMIT, window=OTP_VERIFY_WINDOW)
        return error

    max_attempts = settings.ACCOUNTS_OTP_MAX_ATTEMPTS
    candidate = (
        EmailOTPRequest.objects.filter(email=normalized_email, purpose=purpose, is_used=False, expires_at__gt=timezone.now())
        .order_by("-created_at")
        .first()
    )
    generic = _("The code is incorrect or has expired.")
    if candidate is None:
        raise fail(OTPMismatchError(generic))

    charged = EmailOTPRequest.objects.filter(pk=candidate.pk, is_used=False, attempt_count__lt=max_attempts).update(
        attempt_count=F("attempt_count") + 1
    )
    if not charged:
        raise fail(OTPMaxAttemptsError(_("Too many incorrect attempts. Request a new code.")))

    expected = _hash_otp(normalized_email, purpose, submitted)
    if not hmac.compare_digest(expected, candidate.otp_hash):
        # void the code once its attempts are used up
        EmailOTPRequest.objects.filter(pk=candidate.pk, attempt_count__gte=max_attempts).update(is_used=True)
        raise fail(OTPMismatchError(generic))

    consumed = EmailOTPRequest.objects.filter(pk=candidate.pk, is_used=False).update(is_used=True)
    if not consumed:
        raise fail(OTPMismatchError(generic))
    throttle.reset("otp_verify:email", normalized_email, window=OTP_VERIFY_WINDOW)
    return candidate


def login_or_create_customer_by_email(*, email: str, name: str = "", for_login: bool = False) -> CustomerProfile:
    """
    Find or create the CustomerProfile for an email.

    ``for_login=True`` (the emailed-code sign-in) refuses privileged accounts with ``PrivilegedAccountError``:
    staff sign in at /dashboard/login/ and vendors at /vendor/login/, both with a password.
    """
    normalized_email = email.strip().lower()
    with transaction.atomic():
        user = UserModel.objects.filter(Q(email__iexact=normalized_email) | Q(username__iexact=normalized_email)).order_by("id").first()
        if for_login and user is not None and (is_privileged_user(user) or not user.is_active):
            raise PrivilegedAccountError("This account cannot sign in with an email code.")

        first_name, last_name = "", ""
        if name:
            parts = name.strip().split(" ", 1)
            first_name, last_name = parts[0], parts[1] if len(parts) > 1 else ""

        if user is None:
            user = UserModel(username=normalized_email, email=normalized_email, first_name=first_name, last_name=last_name)
            user.set_unusable_password()
            user.save()
        elif name and (user.first_name != first_name or user.last_name != last_name):
            user.first_name, user.last_name = first_name, last_name
            user.save(update_fields=["first_name", "last_name"])

        profile = CustomerProfile.objects.filter(user=user).first()
        if profile is None:
            currency = get_default_currency()
            if currency is None:
                raise ValueError("No default currency configured.")
            profile = CustomerProfile.objects.create(user=user, preferred_currency=currency)
        if for_login:
            from orders.models import Order

            Order.objects.filter(
                customer_profile__isnull=True,
                contact_email__iexact=normalized_email,
            ).update(customer_profile=profile)
        return profile
