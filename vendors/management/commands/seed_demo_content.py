"""Fill a development database with realistic UAE demo content so every storefront page has something to show.

    python manage.py seed_demo_content

Categories, vendors, products (with locally generated illustrations), reviews, customers, COD orders placed through
the real checkout service, coupons and CMS content. Idempotent: every record is looked up by a natural key first, so
re-running adds nothing twice. Refuses to run with DEBUG off unless --force is given. All names are invented.
"""

from __future__ import annotations

import random
from datetime import timedelta
from decimal import Decimal as D

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify

from accounts.models import Address, CustomerProfile, Wishlist, WishlistItem
from cart.models import Cart
from cart.services import add_to_cart
from catalog.models import (
    Brand, Category, Collection, ModerationStatus, Product, ProductImage, ProductSpecification, ProductVariant, Review,
)
from cart.exceptions import CartError
from catalog.exceptions import CatalogError
from checkout.exceptions import CheckoutError
from cms.models import BlogPost, FAQItem, HeroSlide, HomepageSection, Page
from core.models import Currency
from coupons.models import Coupon
from orders.models import Order, OrderStatus, VendorOrder
from orders.services import transition_vendor_order
from vendors.management.commands import _demo_art as art
from vendors.management.commands import _demo_data as data
from vendors.models import Vendor, VendorStatus
from vendors.services import recalculate_vendor_ratings
from vendors.testing import make_vendor, place_cod_order

PASSWORD = "Demo-Pass-2026!"
ORDER_COUNT = 32
# status each demo order is moved to (the plan repeats), weighted towards delivered so best sellers fill
_ORDER_FLOW = {
    "pending": [],
    "confirmed": [OrderStatus.CONFIRMED],
    "dispatched": [OrderStatus.CONFIRMED, OrderStatus.PROCESSING, OrderStatus.READY_FOR_DISPATCH, OrderStatus.DISPATCHED],
    "delivered": [OrderStatus.CONFIRMED, OrderStatus.PROCESSING, OrderStatus.READY_FOR_DISPATCH, OrderStatus.DISPATCHED, OrderStatus.DELIVERED],
    "cancelled": [OrderStatus.CANCELLED],
}
_ORDER_PLAN = ["delivered"] * 14 + ["pending"] * 5 + ["confirmed"] * 5 + ["dispatched"] * 5 + ["cancelled"] * 3


def _save_image(field, name: str, content: bytes) -> None:
    extension = "png" if content.startswith(b"\x89PNG") else "jpg"
    field.save(f"{slugify(name)}.{extension}", ContentFile(content), save=True)


class Command(BaseCommand):
    help = "Seed realistic UAE demo content (categories, vendors, products, orders, CMS)."

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true", help="Allow running with DEBUG off.")

    def handle(self, *args, **opts):
        if not settings.DEBUG and not opts["force"]:
            raise CommandError("Refusing to create demo content with DEBUG off (use --force to override).")
        self.rng = random.Random(2026)
        categories = self._categories()
        brands = self._brands()
        vendors = self._vendors()
        products = self._products(vendors, categories, brands)
        self._collections(vendors, products)
        profiles = self._customers(products)
        self._reviews(products, profiles)
        self._coupons(vendors)
        self._orders(products, profiles)
        self._cms()
        recalculate_vendor_ratings()
        self.stdout.write(self.style.SUCCESS(
            f"Demo content ready: {Category.objects.count()} categories, {Vendor.objects.count()} vendors, "
            f"{Product.objects.count()} products, {Review.objects.count()} reviews, {Order.objects.count()} orders."
        ))

    # ------------------------------------------------------------------ catalog
    def _categories(self) -> dict[str, Category]:
        out: dict[str, Category] = {}
        for order, (slug, (name, kind, subs, description)) in enumerate(data.CATEGORIES.items(), start=1):
            root, _ = Category.objects.get_or_create(slug=slug, defaults={"name": name})
            root.name, root.description, root.display_order, root.is_active, root.parent = name, description, order, True, None
            root.save()
            self._art(root.icon_image, root, name, lambda: art.icon_image(name, kind))
            self._art(root.banner_image, root, name + "-banner", lambda: art.banner_image(slug))
            out[slug] = root
            for n, (sub_slug, sub_name) in enumerate(subs, start=1):
                sub, _ = Category.objects.get_or_create(slug=sub_slug, defaults={"name": sub_name})
                sub.name, sub.parent, sub.display_order, sub.is_active = sub_name, root, n, True
                sub.description = sub.description or f"{sub_name} from UAE stores."
                sub.save()
                self._art(sub.icon_image, sub, sub_name, lambda: art.icon_image(sub_name, kind))
                out[sub_slug] = sub
        return out

    def _art(self, field, obj, name: str, build) -> None:
        """Generate and attach an image only when the field is still empty (keeps re-runs idempotent)."""
        if not field:
            _save_image(field, name, build())
            obj.refresh_from_db()

    def _brands(self) -> dict[str, Brand]:
        brands = {}
        for name in data.BRANDS:
            brand, _ = Brand.objects.get_or_create(slug=slugify(name), defaults={"name": name})
            brand.is_featured = name in {"Najma Tech", "Rimal Beauty", "Khalij Pantry", "Zahra Atelier", "Marsa Sport", "Falaj Home"}
            if not brand.logo:
                _save_image(brand.logo, name, art.logo_image(name))
            brand.save()
            brands[name] = brand
        return brands

    def _vendors(self) -> dict[str, Vendor]:
        vendors = {}
        for slug, name, emirate, city, status, featured, delivery, incl_vat, rating, description in data.VENDORS:
            vendor = Vendor.objects.filter(slug=slug).first()
            if vendor is None:
                vendor = make_vendor(
                    slug=slug, status=status, approval_mode="auto", store_name=name, business_name=f"{name} LLC",
                    contact_name=name.split()[0] + " Manager", emirate=emirate, city=city,
                )
                vendor.user.set_password(PASSWORD)
                vendor.user.save()
            vendor.is_featured, vendor.description, vendor.initial_rating = featured, description, D(rating) if rating else None
            vendor.delivery_charge, vendor.prices_include_vat = D(delivery), incl_vat
            vendor.emirate, vendor.city = vendor.emirate or emirate, vendor.city or city
            vendor.store_email = vendor.store_email or vendor.user.email
            vendor.store_phone = vendor.store_phone or "+97145550100"
            vendor.trn = vendor.trn or f"1002{vendor.pk:011d}"
            if status == "suspended" and vendor.status != VendorStatus.SUSPENDED:
                vendor.status, vendor.status_reason = VendorStatus.SUSPENDED, "Demo: suspended pending a compliance review."
            if vendor.status == VendorStatus.ACTIVE and not vendor.approved_at:
                vendor.approved_at = timezone.now() - timedelta(days=self.rng.randint(20, 400))
            vendor.save()
            self._art(vendor.logo, vendor, name + "-logo", lambda: art.logo_image(name))
            self._art(vendor.banner, vendor, name + "-banner", lambda: art.banner_image(slug))
            vendors[slug] = vendor
        return vendors

    def _products(self, vendors, categories, brands) -> dict[str, Product]:
        made: dict[str, Product] = {}
        kind_of = {sub_slug: kind for _, (_, kind, subs, _) in data.CATEGORIES.items() for sub_slug, _ in subs}
        kind_of.update({slug: kind for slug, (_, kind, _, _) in data.CATEGORIES.items()})
        counters: dict[str, int] = {}
        for idx, (vslug, sub, name, brand, price, mrp, stock, flags, variants, color, blurb, specs) in enumerate(data.P):
            vendor = vendors[vslug]
            product = Product.objects.filter(vendor=vendor, name=name).first()
            if product is None:
                counters[vslug] = counters.get(vslug, 0) + 1
                sku = f"DEMO-{list(vendors).index(vslug) + 1:02d}-{counters[vslug]:03d}"
                product = Product(vendor=vendor, name=name, sku=sku, slug=slugify(name)[:230], stock_quantity=stock)
                if Product.objects.filter(slug=product.slug).exists():
                    product.slug = f"{product.slug}-{sku.lower()}"
            product.category, product.brand, product.color = categories[sub], brands[brand], color
            product.base_price, product.mrp = D(price), D(mrp or price)
            product.purchase_price = (D(price) * D("0.55")).quantize(D("0.01"))
            product.approval_status, product.is_active = "approved", True
            product.is_store_visible = product.is_marketplace_visible = True
            product.is_featured, product.is_bestseller, product.is_new_arrival = "F" in flags, "B" in flags, "N" in flags
            product.meta_description = blurb[:160]
            product.weight = D("0.4") + D(idx % 7) / 5
            product.save()
            for order, (spec, value) in enumerate(specs, start=1):
                ProductSpecification.objects.get_or_create(product=product, name=spec, defaults={"value": value, "display_order": order})
            for n, (vname, vprice, vstock) in enumerate(variants[1] if variants else [], start=1):
                vprice_d = D(vprice)
                ProductVariant.objects.get_or_create(
                    product=product, variant_type=variants[0], name=vname,
                    defaults=dict(
                        base_price=vprice_d, mrp=(vprice_d * product.mrp / product.base_price).quantize(D("1")),
                        purchase_price=(vprice_d * D("0.55")).quantize(D("0.01")), sku_suffix=f"V{n}",
                        stock_quantity=vstock, is_default=n == 1,
                    ),
                )
            if not product.images.exists():
                for n in range(1 + idx % 4):
                    ProductImage.objects.create(product=product, alt_text=name, display_order=n, is_primary=n == 0).image.save(
                        f"{slugify(name)}-{n + 1}.jpg", ContentFile(art.product_image(name, kind_of[sub], n)), save=True
                    )
            made[name] = product
        for product in Product.objects.filter(images__isnull=True).select_related("category"):  # e.g. products from seed_marketplace
            ProductImage.objects.create(product=product, alt_text=product.name, is_primary=True).image.save(
                f"{slugify(product.name)}-1.jpg", ContentFile(art.product_image(product.name, kind_of.get(product.category.slug, "home"))), save=True
            )
        return made

    def _collections(self, vendors, products) -> None:
        for vslug, vendor in vendors.items():
            mine = [p for p in products.values() if p.vendor_id == vendor.pk]
            for order, (name, picks) in enumerate((
                ("Best Sellers", [p for p in mine if p.is_bestseller]),
                ("New Arrivals", [p for p in mine if p.is_new_arrival]),
                ("Under AED 60", [p for p in mine if p.base_price < 60]),
            ), start=1):
                if not picks:
                    continue
                collection, _ = Collection.objects.get_or_create(vendor=vendor, slug=slugify(name), defaults={"name": name, "display_order": order})
                collection.products.add(*picks)
                self._art(collection.image, collection, f"{vslug}-{name}", lambda: art.banner_image(f"{vslug}-{name}", (1200, 600)))

    # ------------------------------------------------------------------ customers
    def _customers(self, products) -> list[CustomerProfile]:
        User = get_user_model()
        aed = Currency.objects.get(code="AED")
        profiles, catalogue = [], list(products.values())
        for n, (first, last, email, phone) in enumerate(data.CUSTOMERS):
            user, created = User.objects.get_or_create(username=email, defaults={"email": email, "first_name": first, "last_name": last})
            if created:
                user.set_password(PASSWORD)
                user.save()
            profile, _ = CustomerProfile.objects.get_or_create(user=user, defaults={"phone": phone, "preferred_currency": aed})
            label, line1, city, emirate = data.ADDRESSES[n]
            address, made = Address.objects.get_or_create(
                customer_profile=profile, label=label, line1=line1,
                defaults={"city": city, "state": emirate, "pincode": "", "is_default": not profile.addresses.exists()},
            )
            if made and not profile.default_address_id:
                profile.default_address = address
                profile.save(update_fields=["default_address"])
            wishlist, _ = Wishlist.objects.get_or_create(customer_profile=profile)
            for product in random.Random(n).sample(catalogue, 6):
                WishlistItem.objects.get_or_create(wishlist=wishlist, product=product)
            profiles.append(profile)
        return profiles

    def _reviews(self, products, profiles) -> None:
        for n, product in enumerate(products.values()):
            if n % 6 == 5:  # leave some products unreviewed
                continue
            rng = random.Random(product.slug)
            for profile in rng.sample(profiles, rng.randint(2, 5)):
                rating = rng.choices([5, 4, 3], weights=[55, 35, 10])[0]
                title, body = rng.choice(data.REVIEW_TEXT[rating])
                Review.objects.get_or_create(
                    product=product, customer=profile,
                    defaults=dict(rating=rating, title=title, body=body, is_verified_purchase=rng.random() < 0.45,
                                  moderation_status=ModerationStatus.APPROVED),
                )

    def _coupons(self, vendors) -> None:
        for vslug, code, kind, value, minimum, cap in data.COUPONS:
            Coupon.objects.get_or_create(
                code=code,
                defaults=dict(vendor=vendors[vslug], discount_type=kind, value=D(value), min_order_amount=D(minimum),
                              max_discount_amount=D(cap) if cap else None, per_customer_limit=1,
                              ends_at=timezone.now() + timedelta(days=90)),
            )

    # ------------------------------------------------------------------ orders
    def _orders(self, products, profiles) -> None:
        aed = Currency.objects.get(code="AED")
        orderable = [p for p in products.values() if p.vendor.status == VendorStatus.ACTIVE and p.effective_stock > 10]
        for i in range(ORDER_COUNT):
            key = f"demo-order-{i:02d}"
            if Order.objects.filter(idempotency_key=key).exists():
                continue
            rng = random.Random(key)
            guest = i % 11 == 10
            profile = None if guest else profiles[i % len(profiles)]
            cart = Cart.objects.create(customer_profile=profile, session_key=f"demo-guest-{i}" if guest else None, currency=aed)
            for product in rng.sample(orderable, rng.randint(1, 4)):
                variants = list(product.variants.filter(stock_quantity__gt=4))
                add_to_cart(cart=cart, product=product, variant=rng.choice(variants) if variants else None, quantity=rng.randint(1, 2))
            if i in (3, 14, 21):  # a couple of coupon redemptions
                coupon = Coupon.objects.get(code="NOOR10")
                promo = next((p for p in orderable if p.vendor_id == coupon.vendor_id and p.base_price >= 100), None)
                if promo and not cart.items.filter(product=promo).exists():
                    add_to_cart(cart=cart, product=promo, variant=promo.variants.filter(stock_quantity__gt=4).first(), quantity=1)
                    Cart.objects.filter(pk=cart.pk).update(coupon_code=coupon.code)
            try:
                with transaction.atomic():
                    if guest:
                        contact = {"name": "Guest Shopper", "email": f"guest{i}@example.com", "phone": "+971509990000", "label": "Home",
                                   "line1": "Villa 9, Al Wasl Road", "city": "Dubai", "state": "Dubai"}
                        order = place_cod_order(cart, key=key, contact=contact)
                    else:
                        order = place_cod_order(cart, key=key, profile=profile, address=profile.default_address)
            except (CheckoutError, CartError, CatalogError) as exc:
                self.stdout.write(self.style.WARNING(f"order {key} skipped: {exc}"))
                continue
            plan = _ORDER_PLAN[i % len(_ORDER_PLAN)]
            for vorder in VendorOrder.objects.filter(order=order):
                for status in _ORDER_FLOW[plan]:
                    transition_vendor_order(vendor_order=vorder, new_status=status, note="Demo order" if status == OrderStatus.CANCELLED else "")
            placed = timezone.now() - timedelta(days=(ORDER_COUNT - i) * 1.1, hours=rng.randint(0, 20))
            Order.objects.filter(pk=order.pk).update(created_at=placed)
            VendorOrder.objects.filter(order=order).update(created_at=placed)

    # ------------------------------------------------------------------ CMS
    def _cms(self) -> None:
        for n, title in enumerate(data.HERO, start=1):
            slide, _ = HeroSlide.objects.get_or_create(title=title, defaults={"display_order": n})
            self._art(slide.image, slide, f"hero-{n}", lambda: art.banner_image(f"hero{n}"))
        for n, (question, answer) in enumerate(data.FAQS, start=1):
            FAQItem.objects.get_or_create(question=question, defaults=dict(answer=answer, display_order=n, is_published=True))
        now = timezone.now()
        for n, (title, excerpt, body) in enumerate(data.BLOGS):
            BlogPost.objects.get_or_create(
                slug=slugify(title), defaults=dict(title=title, excerpt=excerpt, body=body, is_published=True, publish_at=now - timedelta(days=3 + n * 9)),
            )
        title, slug, body = data.PAGE
        Page.objects.get_or_create(slug=slug, defaults=dict(title=title, body=body, is_published=True))
        self._homepage_sections()

    def _homepage_sections(self) -> None:
        """Switch every default section on; with ~70 demo products the late sections would otherwise be emptied by de-duplication."""
        HomepageSection.objects.filter(is_active=False).update(is_active=True)
        HomepageSection.objects.filter(section_type__in=("featured_products", "discover_tabs")).update(dedupe=False)
        cards = [
            {"title": category.name, "url": f"/shop/category/{category.slug}/", "image": category.banner_image.url}
            for category in Category.objects.filter(parent__isnull=True, slug__in=("home-living", "beauty", "groceries", "electronics"))
            if category.banner_image
        ]
        for section in HomepageSection.objects.filter(section_type="marketing_features"):
            if not section.config.get("cards"):
                section.config = {**section.config, "cards": cards}
                section.save(update_fields=["config"])
