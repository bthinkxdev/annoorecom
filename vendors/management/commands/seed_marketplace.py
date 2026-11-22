"""Create demo vendors, products and role-based staff accounts for local development / QA.

    python manage.py seed_marketplace

Safe to re-run (idempotent). Refuses to run with DEBUG off unless --force is given, because
it creates accounts with a known password.
"""

from __future__ import annotations

from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand, CommandError

from django.utils.text import slugify

from catalog.models import Category, Collection, Product
from core.roles import ROLE_DEFINITIONS, ensure_role_groups
from vendors.models import Vendor
from vendors.testing import make_vendor

PASSWORD = "Demo-Pass-2026!"

VENDORS = [
    ("al-noor-fashion", "Al Noor Fashion", "active", "auto", dict(emirate="Dubai", city="Deira", prices_include_vat=True, delivery_charge=Decimal("12.00"))),
    ("dubai-home-decor", "Dubai Home Decor", "active", "manual", dict(emirate="Dubai", city="Al Quoz", prices_include_vat=False, delivery_charge=Decimal("0.00"))),
    ("sharjah-beauty-hub", "Sharjah Beauty Hub", "pending", "manual", dict(emirate="Sharjah", city="Al Majaz")),
]
CATEGORIES = {"fashion": "Fashion", "home-living": "Home & Living", "beauty": "Beauty & Fragrance"}
PRODUCTS = {
    "al-noor-fashion": [("Classic Cotton Kandura", "185.00", 40, "fashion"), ("Embroidered Abaya", "320.00", 25, "fashion"), ("Linen Scarf", "55.00", 60, "fashion")],
    "dubai-home-decor": [("Arabic Coffee Dallah Set", "240.00", 20, "home-living"), ("Ceramic Vase", "95.00", 35, "home-living")],
}
COLLECTIONS = {
    "al-noor-fashion": [("New Arrivals", ["Embroidered Abaya", "Linen Scarf"]), ("Everyday Essentials", ["Classic Cotton Kandura"])],
    "dubai-home-decor": [("Majlis Collection", ["Arabic Coffee Dallah Set", "Ceramic Vase"])],
}
#demo vendors from earlier builds are removed when they have no orders
OLD_DEMO_SLUGS = ["sunrise-yarns", "dubai-craft-hub", "new-wool-co"]


class Command(BaseCommand):
    help = "Seed demo vendors, products and staff accounts."

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true", help="Allow running with DEBUG off.")

    def handle(self, *args, **opts):
        if not settings.DEBUG and not opts["force"]:
            raise CommandError("Refusing to create demo accounts with DEBUG off (use --force to override).")
        User = get_user_model()
        ensure_role_groups()
        categories = {slug: Category.objects.get_or_create(slug=slug, defaults={"name": name})[0] for slug, name in CATEGORIES.items()}
        for old in Vendor.objects.filter(slug__in=OLD_DEMO_SLUGS):
            if not old.vendor_orders.exists():
                Product.objects.filter(vendor=old).delete()
                user = old.user
                old.delete()
                user.delete()

        for slug, name, status, mode, extra in VENDORS:
            vendor = Vendor.objects.filter(slug=slug).first() or make_vendor(slug=slug, status=status, approval_mode=mode, store_name=name, **extra)
            made = {}
            for n, (title, price, stock, cat) in enumerate(PRODUCTS.get(slug, []), start=1):
                made[title], _ = Product.objects.get_or_create(
                    sku=f"{slug[:3].upper()}-{n:03d}",
                    defaults=dict(
                        vendor=vendor, name=title, slug=f"{slug}-{n}", category=categories[cat], base_price=Decimal(price),
                        mrp=Decimal(price), purchase_price=Decimal(price) / 2, stock_quantity=stock,
                        approval_status="approved", is_store_visible=True, is_marketplace_visible=True,
                    ),
                )
            for order, (cname, titles) in enumerate(COLLECTIONS.get(slug, []), start=1):
                collection, _ = Collection.objects.get_or_create(vendor=vendor, slug=slugify(cname), defaults={"name": cname, "display_order": order})
                collection.products.add(*[made[t] for t in titles if t in made])
            vendor.user.set_password(PASSWORD)
            vendor.user.save()
            self.stdout.write(f"vendor {vendor.email} ({vendor.status}, approval={vendor.approval_mode})")

        admin, _ = User.objects.get_or_create(username="admin@annoor.ae", defaults={"email": "admin@annoor.ae", "is_superuser": True, "is_staff": True})
        admin.set_password(PASSWORD)
        admin.save()
        self.stdout.write("super admin admin@annoor.ae")
        for role in ROLE_DEFINITIONS:
            email = role.lower().replace(" ", ".") + "@annoor.ae"
            user, _ = User.objects.get_or_create(username=email, defaults={"email": email, "first_name": role})
            user.set_password(PASSWORD)
            user.save()
            user.groups.add(Group.objects.get(name=role))
            self.stdout.write(f"staff {email} -> {role}")
        self.stdout.write(self.style.SUCCESS(f"Done. All demo accounts use the password: {PASSWORD}"))
