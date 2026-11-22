"""Staff role groups (PRD §8.5) bundling marketplace permissions.

``ensure_role_groups`` is idempotent and runs after every migrate. It only creates a role
group's *initial* permission set; the Super Admin can then tailor each staff account in
the dashboard, and re-running never overwrites a group that already has permissions.
"""

from __future__ import annotations

ALL_CODES = (
    "manage_vendors",
    "manage_customers",
    "manage_products",
    "manage_categories",
    "manage_inventory",
    "manage_orders",
    "view_commission",
    "manage_settlements",
    "view_reports",
    "manage_content",
)

ROLE_DEFINITIONS: dict[str, dict] = {
    "Operations Manager": {
        "label": "Vendor, customer and order operations",
        "perms": ("manage_vendors", "manage_customers", "manage_orders", "manage_inventory", "view_reports"),
    },
    "Vendor Onboarding Staff": {
        "label": "Create and manage vendors and stores",
        "perms": ("manage_vendors",),
    },
    "Product Management Staff": {
        "label": "Upload and manage products",
        "perms": ("manage_products", "manage_categories", "manage_inventory"),
    },
    "Customer Support Staff": {
        "label": "Customer accounts and order support",
        "perms": ("manage_customers", "manage_orders"),
    },
    "Finance Staff": {
        "label": "Transactions, commissions and settlements",
        "perms": ("view_commission", "manage_settlements", "view_reports"),
    },
}
#the Super Admin group carries every marketplace permission; the legacy StoreAdmin group everything operational
SUPER_ADMIN = ("SuperAdmin", ALL_CODES)
LEGACY_STORE_ADMIN = (
    "StoreAdmin",
    ("manage_vendors", "manage_customers", "manage_products", "manage_categories", "manage_inventory", "manage_orders",
     "view_reports", "manage_content"),
)


def ensure_role_groups(**kwargs) -> None:
    from django.contrib.auth.models import Group, Permission

    perms = {p.codename: p for p in Permission.objects.filter(content_type__app_label="core", codename__in=ALL_CODES)}
    if len(perms) < len(ALL_CODES):  # permissions not created yet (first migrate ordering)
        return

    def seed(name: str, codes) -> None:
        group, _ = Group.objects.get_or_create(name=name)
        if not group.permissions.filter(content_type__app_label="core", codename__in=ALL_CODES).exists():
            group.permissions.add(*[perms[c] for c in codes])

    for name, definition in ROLE_DEFINITIONS.items():
        seed(name, definition["perms"])
    seed(*SUPER_ADMIN)
    seed(*LEGACY_STORE_ADMIN)
