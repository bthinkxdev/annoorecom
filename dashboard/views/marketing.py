"""Newsletter subscriber management."""

from __future__ import annotations

from dashboard import forms
from dashboard.views.base import (
    DashboardCreateView,
    DashboardDeleteView,
    DashboardListView,
    DashboardUpdateView,
)
from marketing.models import NewsletterSubscriber


















class NewsletterListView(DashboardListView):
    model = NewsletterSubscriber
    nav_section = "newsletter"
    url_basename = "newsletter"
    singular_name = "Subscriber"
    plural_name = "Newsletter Subscribers"
    search_fields = ["email"]
    columns = [
        {"label": "Email", "name": "email"},
        {"label": "Active", "name": "is_active", "type": "bool"},
        {"label": "Subscribed", "name": "created_at", "type": "datetime"},
    ]


class NewsletterCreateView(DashboardCreateView):
    model = NewsletterSubscriber
    form_class = forms.NewsletterSubscriberForm
    nav_section = "newsletter"
    url_basename = "newsletter"
    singular_name = "Subscriber"


class NewsletterUpdateView(DashboardUpdateView):
    model = NewsletterSubscriber
    form_class = forms.NewsletterSubscriberForm
    nav_section = "newsletter"
    url_basename = "newsletter"
    singular_name = "Subscriber"


class NewsletterDeleteView(DashboardDeleteView):
    model = NewsletterSubscriber
    nav_section = "newsletter"
    url_basename = "newsletter"
    singular_name = "Subscriber"
