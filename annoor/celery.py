"""Celery application instance for annoor."""

from __future__ import annotations

import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "annoor.settings.dev")

app = Celery("annoor")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
#the periodic schedule (stock-reservation expiry, reports, ...) lives in settings.CELERY_BEAT_SCHEDULE
