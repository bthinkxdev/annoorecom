"""Data layer for the marketing app — models only, no business logic."""

from __future__ import annotations

from django.db import models

from core.models import TimeStampedModel













class NewsletterSubscriber(TimeStampedModel):
    """Newsletter email subscription."""

    email = models.EmailField(unique=True, db_index=True)
    is_active = models.BooleanField(default=True, db_index=True)
    unsubscribed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Newsletter subscriber"
        verbose_name_plural = "Newsletter subscribers"

    def __str__(self) -> str:
        return self.email
