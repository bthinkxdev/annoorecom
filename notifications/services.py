"""Write operations and business rules for the notifications app."""

from __future__ import annotations

import logging

from django.contrib.auth.models import User
from django.utils import timezone

from notifications.models import Notification

logger = logging.getLogger(__name__)


def send_sms(*, phone: str, message: str) -> None:
    """Dispatch an SMS — provider-agnostic stub. Never log the body: it may carry codes or secret links."""
    logger.info("SMS to %s (%d chars)", phone, len(message))


def send_email(*, email: str, subject: str, message: str) -> None:
    """Dispatch an email via Django's configured backend (console in dev, SMTP in production)."""
    from django.core.mail import send_mail
    from django.conf import settings
    from core.services import get_site_settings
    
    # recipient + subject only: bodies carry one-time codes, verification/invite tokens and password links
    logger.info("Email to %s [%s]", email, subject)

    site_settings = get_site_settings()
    if site_settings.site_name:
        from_email = f'"{site_settings.site_name}" <{settings.DEFAULT_FROM_EMAIL}>'
    else:
        from_email = settings.DEFAULT_FROM_EMAIL
    
    send_mail(
        subject=subject,
        message=message,
        from_email=from_email,
        recipient_list=[email],
        fail_silently=False,
    )


def send_whatsapp(*, phone: str, message: str) -> None:
    """Dispatch a WhatsApp message — provider-agnostic stub. Never log the body."""
    logger.info("WhatsApp to %s (%d chars)", phone, len(message))


def create_notification(*, user: User, title: str, body: str = "") -> Notification:
    """
    Persist an in-app notification for a user.

    Params:
        user: Recipient Django User.
        title: Notification headline.
        body: Optional full message body.
    Returns:
        Created Notification instance.
    """
    return Notification.objects.create(user=user, title=title, body=body)


def mark_notification_read(*, user: User, notification_id: int) -> bool:
    """
    Mark one of ``user``'s own notifications as read.

    Returns False when no such notification belongs to ``user`` (a missing id and
    someone else's notification are indistinguishable by design).
    """
    return (
        Notification.objects.filter(pk=notification_id, user=user).update(is_read=True, updated_at=timezone.now())
        > 0
    )


def mark_all_notifications_read(*, user: User) -> int:
    """Mark every unread notification of ``user`` as read; returns how many changed."""
    return Notification.objects.filter(user=user, is_read=False).update(is_read=True, updated_at=timezone.now())
