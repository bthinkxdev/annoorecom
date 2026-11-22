"""Read-only query functions for the notifications app; views must not call the ORM directly."""

from __future__ import annotations

from django.contrib.auth.models import User


def get_unread_notification_count(*, user: User) -> int:
    """
    Return the count of unread notifications for a user.

    Query guarantee: exactly 1 SELECT COUNT on notifications_notification.
    Params:
        user: Django User instance.
    Returns:
        Integer count of unread notifications.
    """
    from notifications.models import Notification

    return Notification.objects.filter(user=user, is_read=False).count()


def get_notifications_page(*, user: User, page: int = 1, page_size: int = 20) -> dict:
    """
    Return one page of a user's notifications, newest first.

    Query guarantee: 2 queries — COUNT + page SELECT, always filtered to ``user``.
    """
    from django.core.paginator import Paginator

    from notifications.models import Notification

    paginator = Paginator(Notification.objects.filter(user=user).order_by("-created_at", "-pk"), page_size)
    page_obj = paginator.get_page(page)
    return {
        "results": list(page_obj.object_list),
        "page": page_obj.number,
        "total_count": paginator.count,
        "total_pages": paginator.num_pages,
        "has_next": page_obj.has_next(),
        "has_previous": page_obj.has_previous(),
    }
