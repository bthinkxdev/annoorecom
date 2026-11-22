"""HTTP views for the notifications app; thin request parsing delegating to selectors/services."""

from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from notifications.selectors import get_notifications_page
from notifications.services import mark_all_notifications_read, mark_notification_read


@login_required
@never_cache
@require_GET
def notification_list_view(request: HttpRequest) -> HttpResponse:
    """The signed-in customer's notifications (only ever their own)."""
    raw_page = request.GET.get("page", "1")
    page = get_notifications_page(user=request.user, page=int(raw_page) if raw_page.isdigit() else 1)
    return render(request, "notifications/notification_list.html", {"notifications": page["results"], "pagination": page})


@login_required
@require_POST
def mark_read_view(request: HttpRequest, notification_id: int) -> HttpResponse:
    """Mark one notification as read; 404 unless it belongs to the requesting user."""
    if not mark_notification_read(user=request.user, notification_id=notification_id):
        raise Http404("Notification not found.")
    return redirect("notifications:list")


@login_required
@require_POST
def mark_all_read_view(request: HttpRequest) -> HttpResponse:
    """Mark all of the requesting user's notifications as read."""
    mark_all_notifications_read(user=request.user)
    return redirect("notifications:list")
