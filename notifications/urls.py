"""URL routing for the notifications app."""

from __future__ import annotations

from django.urls import path

from notifications import views

app_name = "notifications"

urlpatterns = [
    path("", views.notification_list_view, name="list"),
    path("read-all/", views.mark_all_read_view, name="mark-all-read"),
    path("<int:notification_id>/read/", views.mark_read_view, name="mark-read"),
]
