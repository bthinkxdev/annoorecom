"""Celery tasks for the vendors app."""

from __future__ import annotations

from celery import shared_task


@shared_task(name="vendors.tasks.recalculate_vendor_ratings")
def recalculate_vendor_ratings_task() -> str:
    """Nightly: refresh every store's rating from the admin's starting rating and approved product reviews."""
    from vendors.services import recalculate_vendor_ratings

    return f"Updated ratings for {recalculate_vendor_ratings()} vendors."
