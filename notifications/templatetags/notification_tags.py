"""Template helpers for the notifications app."""

from __future__ import annotations

from django import template

from notifications.selectors import get_unread_notification_count

register = template.Library()


@register.simple_tag
def unread_notification_count(user) -> int:
    """Unread in-app notifications for ``user`` (0 for anonymous users)."""
    if not getattr(user, "is_authenticated", False):
        return 0
    return get_unread_notification_count(user=user)
