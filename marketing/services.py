"""Newsletter subscription rules (the only marketing feature kept)."""

from __future__ import annotations

from django.db import transaction
from django.utils import timezone

from marketing.models import NewsletterSubscriber


@transaction.atomic
def subscribe_newsletter(*, email: str) -> tuple[NewsletterSubscriber, bool]:
    """Subscribe an email to the newsletter. Returns ``(subscriber, is_new_or_reactivated)``."""
    subscriber, created = NewsletterSubscriber.objects.get_or_create(
        email=email.strip().lower(),
        defaults={"is_active": True, "unsubscribed_at": None},
    )
    is_new = created
    if not created and not subscriber.is_active:
        subscriber.is_active = True
        subscriber.unsubscribed_at = None
        subscriber.save(update_fields=["is_active", "unsubscribed_at", "updated_at"])
        is_new = True
    return subscriber, is_new


@transaction.atomic
def unsubscribe_newsletter(*, email: str) -> None:
    """Unsubscribe an email from the newsletter."""
    NewsletterSubscriber.objects.filter(email=email.strip().lower()).update(
        is_active=False, unsubscribed_at=timezone.now()
    )
