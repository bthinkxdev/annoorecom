"""Settle card payments and refunds that no webhook or returning customer has settled yet. Run from cron every 10 minutes."""

from django.conf import settings
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Check open Stripe payments and pending refunds against Stripe and apply their outcome."

    def handle(self, *args, **options):
        if not settings.STRIPE_SECRET_KEY:
            self.stdout.write("Stripe is not configured; nothing to do.")
            return
        from payments.stripe_services import reconcile

        counts = reconcile()
        self.stdout.write(", ".join(f"{name}: {count}" for name, count in counts.items()))
