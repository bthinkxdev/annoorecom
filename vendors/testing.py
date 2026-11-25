"""Small factories shared by test modules."""

from __future__ import annotations

from decimal import Decimal

from django.contrib.auth import get_user_model

_counter = {"n": 0}


def make_vendor(*, slug: str | None = None, status: str = "active", approval_mode: str = "auto", **overrides):
    """Create a vendor with its own login user. ``slug`` defaults to a unique value."""
    from vendors.models import Vendor

    _counter["n"] += 1
    n = _counter["n"]
    slug = slug or f"vendor-{n}"
    User = get_user_model()
    email = overrides.pop("email", f"{slug}@example.com")
    user = User.objects.create_user(username=email, email=email, password="Pass-12345-xyz")
    defaults = dict(
        user=user,
        business_name=f"{slug} LLC",
        contact_name="Test Vendor",
        phone="+971501234567",
        emirate="Dubai",
        city="Al Barsha",
        status=status,
        email_verified=True,
        approval_mode=approval_mode,
        store_name=slug.replace("-", " ").title(),
        slug=slug,
        commission_type="percent",
        commission_rate=Decimal("10"),
        delivery_charge=Decimal("10.00"),
        charges_vat=True,
        prices_include_vat=True,
    )
    defaults.update(overrides)
    return Vendor.objects.create(**defaults)


def house_vendor():
    """One shared vendor, for legacy tests that just need *a* vendor to own products."""
    from vendors.models import Vendor

    vendor = Vendor.objects.filter(slug="test-house").first()
    return vendor or make_vendor(slug="test-house")


def make_category(name: str = "Test Category"):
    from django.utils.text import slugify

    from catalog.models import Category

    obj, _ = Category.objects.get_or_create(slug=slugify(name), defaults={"name": name})
    return obj


def make_product(vendor, *, price="100.00", stock=10, name=None, sku=None, category=None, **overrides):
    """Approved, active product visible in both store and marketplace."""
    from catalog.models import Product

    _counter["n"] += 1
    n = _counter["n"]
    defaults = dict(
        vendor=vendor,
        name=name or f"Product {n}",
        slug=f"product-{n}",
        sku=sku or f"SKU-{n}",
        category=category or make_category(),
        base_price=Decimal(price),
        mrp=Decimal(price),
        purchase_price=Decimal("1.00"),
        stock_quantity=stock,
        approval_status="approved",
        is_active=True,
        is_store_visible=True,
        is_marketplace_visible=True,
    )
    defaults.update(overrides)
    return Product.objects.create(**defaults)


def make_cart(items, *, profile=None, session_key=None):
    """``items`` is a list of ``(product, quantity)``; returns the Cart."""
    from cart.models import Cart, CartItem
    from core.models import Currency

    currency = Currency.objects.get(code="AED")
    if profile is not None:
        cart = Cart.objects.create(customer_profile=profile, currency=currency)
    else:
        _counter["n"] += 1
        cart = Cart.objects.create(session_key=session_key or f"sess-{_counter['n']}", currency=currency)
    for product, qty in items:
        CartItem.objects.create(cart=cart, product=product, quantity=qty, unit_price_at_add=product.base_price)
    return cart


def place_cod_order(cart, *, key=None, profile=None, address=None, contact=None):
    """Create a checkout session for ``cart`` and place a COD order (no notifications).

    ``address`` is a saved ``accounts.Address``; ``contact`` is a dict keyed like ``DELIVERY_CONTACT_FIELDS``
    (name, email, phone, line1, city, state ...) for guests or one-off deliveries.
    """
    from unittest.mock import patch

    from checkout.services import create_checkout_session, place_order, start_checkout_reservation

    _counter["n"] += 1
    session = create_checkout_session(cart=cart, customer_profile=profile, session_key=cart.session_key or "")
    if address is not None or contact:
        from core.models import DELIVERY_CONTACT_FIELDS

        for field, column in DELIVERY_CONTACT_FIELDS.items():
            if contact and field in contact:
                setattr(session, column, contact[field])
        session.address = address
        session.save()
    start_checkout_reservation(session=session)
    with patch("checkout.services._after_order_placed"):
        order = place_order(terms_accepted=True, checkout_session_id=session.pk,
            idempotency_key=key or f"test-key-{_counter['n']}",
            gateway_key="cod",
            customer_profile=profile,
            is_guest_checkout=profile is None,
        )
    return order
