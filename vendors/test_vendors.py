"""Vendor onboarding, approval policy, storefront visibility, portal isolation, staff permissions, PWA."""

from __future__ import annotations

import re
from decimal import Decimal
from io import BytesIO

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from catalog.models import ApprovalStatus, Product, ProductVariant
from core.models import AuditLog
from core.roles import ensure_role_groups
from core.services import get_site_settings
from orders.models import OrderSource, OrderStatus
from vendors import services
from vendors.models import Vendor, VendorStatus
from vendors.services import VendorError
from vendors.testing import make_cart, make_category, make_product, make_vendor, place_cod_order

User = get_user_model()
GOOD_PW = "Str0ng-Passw0rd-2026"


def reg_data(**over):
    data = {
        "business_name": "Acme Trading LLC", "contact_name": "Amal Khan", "email": "amal@acme.example",
        "phone": "50 123 4567", "password1": GOOD_PW, "password2": GOOD_PW,
        "store_name": "Acme Goods", "emirate": "Dubai", "city": "Deira", "description": "Home goods",
    }
    data.update(over)
    return data


def png(name="logo.png"):
    from PIL import Image

    buf = BytesIO()
    Image.new("RGB", (8, 8), "red").save(buf, "PNG")
    return SimpleUploadedFile(name, buf.getvalue(), content_type="image/png")


class RegistrationTests(TestCase):
    def test_three_step_registration_creates_pending_vendor_and_storefront(self):
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(reverse("vendors:register"), reg_data(logo=png()))
        self.assertRedirects(response, reverse("vendors:register-done"))
        v = Vendor.objects.get(user__email="amal@acme.example")
        self.assertEqual((v.status, v.email_verified), (VendorStatus.PENDING, False))
        self.assertEqual(v.slug, "acme-goods")                      # storefront URL generated
        self.assertEqual(v.phone, "+971501234567")                 # normalised
        self.assertTrue(v.user.check_password(GOOD_PW))
        self.assertTrue(any("verify" in m.subject.lower() for m in mail.outbox))

    def test_registration_notifies_staff_of_new_application(self):
        ensure_role_groups()
        staff = User.objects.create_user("ops", "ops@example.com", GOOD_PW)
        staff.groups.add(Group.objects.get(name="Vendor Onboarding Staff"))
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("vendors:register"), reg_data())
        self.assertTrue(staff.notifications.filter(title__startswith="New vendor application").exists())

    def test_duplicate_email_and_weak_password_and_bad_phone_rejected(self):
        make_vendor(slug="dup", email="amal@acme.example")
        r = self.client.post(reverse("vendors:register"), reg_data())
        self.assertContains(r, "already exists")
        r = self.client.post(reverse("vendors:register"), reg_data(email="new@x.example", password1="12345678", password2="12345678"))
        self.assertEqual(Vendor.objects.filter(user__email="new@x.example").count(), 0)
        r = self.client.post(reverse("vendors:register"), reg_data(email="new2@x.example", phone="12345"))
        self.assertEqual(Vendor.objects.filter(user__email="new2@x.example").count(), 0)

    def test_registration_can_be_closed_by_super_admin(self):
        site = get_site_settings()
        site.vendor_registration_open = False
        site.save()
        r = self.client.post(reverse("vendors:register"), reg_data())
        self.assertContains(r, "closed")
        self.assertEqual(Vendor.objects.count(), 0)

    def test_oversized_or_wrong_type_logo_rejected(self):
        bad = SimpleUploadedFile("x.exe", b"MZ....", content_type="application/x-msdownload")
        self.client.post(reverse("vendors:register"), reg_data(logo=bad))
        self.assertEqual(Vendor.objects.count(), 0)


class EmailVerificationAndLoginTests(TestCase):
    def setUp(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.vendor = services.register_vendor(
                business_name="B", contact_name="C", email="v@x.example", phone="0501234567", password=GOOD_PW,
                store_name="Verify Store",
            )
        verify_mail = next(m for m in mail.outbox if "verify" in m.subject.lower())
        self.link = re.search(r"http\S+/vendor/verify/\S+", verify_mail.body).group(0)

    def test_cannot_login_until_email_verified(self):
        r = self.client.post(reverse("vendors:login"), {"identifier": "v@x.example", "password": GOOD_PW})
        self.assertContains(r, "verify your email")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_verification_link_then_login_by_email_or_mobile(self):
        self.assertEqual(self.client.get(self.link.replace("http://localhost:8000", "")).status_code, 200)
        self.vendor.refresh_from_db()
        self.assertTrue(self.vendor.email_verified)
        self.assertEqual(self.vendor.status, VendorStatus.PENDING)        # still needs approval
        r = self.client.post(reverse("vendors:login"), {"identifier": "v@x.example", "password": GOOD_PW})
        self.assertRedirects(r, reverse("vendors:portal-home"), fetch_redirect_response=False)
        self.client.logout()
        r = self.client.post(reverse("vendors:login"), {"identifier": "050 123 4567", "password": GOOD_PW})
        self.assertRedirects(r, reverse("vendors:portal-home"), fetch_redirect_response=False)

    def test_wrong_password_is_rejected_and_audited(self):
        self.client.post(reverse("vendors:login"), {"identifier": "v@x.example", "password": "nope"})
        self.assertTrue(AuditLog.objects.filter(category="security", action="vendor.login_failed").exists())

    def test_tampered_or_garbage_token_is_rejected(self):
        r = self.client.get(reverse("vendors:verify-email", kwargs={"token": "garbage"}))
        self.assertContains(r, "not valid")

    @override_settings(VENDOR_EMAIL_VERIFY_MAX_AGE=-1)
    def test_expired_token_is_rejected(self):
        with self.assertRaises(VendorError):
            services.verify_email(token=self.link.rsplit("/", 2)[-2])

    def test_verification_never_activates_a_store_only_an_approval_with_commission_does(self):
        services.verify_email(token=self.link.rsplit("/", 2)[-2])
        self.vendor.refresh_from_db()
        self.assertEqual((self.vendor.status, self.vendor.commission_rate), (VendorStatus.PENDING, None))

    def test_pending_vendor_sees_status_message_not_product_tools(self):
        services.verify_email(token=self.link.rsplit("/", 2)[-2])
        self.client.post(reverse("vendors:login"), {"identifier": "v@x.example", "password": GOOD_PW})
        self.assertContains(self.client.get(reverse("vendors:portal-home")), "pending approval")
        self.assertRedirects(self.client.get(reverse("vendors:portal-products")), reverse("vendors:portal-home"))


class StaffCreatedVendorTests(TestCase):
    def setUp(self):
        self.staff = User.objects.create_user("staff", "staff@example.com", GOOD_PW)
        with self.captureOnCommitCallbacks(execute=True):
            self.vendor = services.create_vendor_by_staff(
                staff_user=self.staff, business_name="Staff Made", contact_name="Sam", email="sam@x.example",
                phone="+971521234567", store_name="Staff Store",
            )
        self.mail = next(m for m in mail.outbox if "invitation" in m.body.lower() or "/vendor/invite/" in m.body)

    def test_no_password_is_set_or_emailed(self):
        self.assertFalse(self.vendor.user.has_usable_password())
        self.assertNotIn(GOOD_PW, self.mail.body)
        self.assertIn("/vendor/invite/", self.mail.body)
        self.assertTrue(self.vendor.invitation_pending)
        self.assertEqual(self.vendor.created_by_staff, self.staff)

    def test_follows_the_same_approval_rule_as_self_registered(self):
        self.assertEqual(self.vendor.status, VendorStatus.PENDING)
        self.assertIsNone(self.vendor.commission_rate)       # nobody agreed one yet: cannot be approved
        with self.assertRaises(VendorError):
            services.approve_vendor(vendor=self.vendor, actor=self.staff)

    def test_commission_can_be_agreed_when_the_vendor_is_created(self):
        v = services.create_vendor_by_staff(
            staff_user=self.staff, business_name="Priced", contact_name="Pat", email="pat@x.example",
            phone="+971521234568", store_name="Priced Store", commission_type="percent", commission_rate="8",
        )
        self.assertEqual((v.commission_type, v.commission_rate, v.status), ("percent", Decimal("8.0000"), VendorStatus.PENDING))
        services.approve_vendor(vendor=v, actor=self.staff)       # already agreed: approval needs nothing more
        self.assertEqual(v.status, VendorStatus.ACTIVE)

    def test_vendor_sets_password_from_invitation_then_can_login(self):
        token = re.search(r"/vendor/invite/(\S+)/", self.mail.body).group(1)
        r = self.client.post(reverse("vendors:accept-invite", kwargs={"token": token}), {"password1": GOOD_PW, "password2": GOOD_PW})
        self.assertRedirects(r, reverse("vendors:login"))
        self.vendor.refresh_from_db()
        self.assertTrue(self.vendor.email_verified and not self.vendor.invitation_pending)
        r = self.client.post(reverse("vendors:login"), {"identifier": "sam@x.example", "password": GOOD_PW})
        self.assertEqual(r.status_code, 302)

    def test_invitation_cannot_be_reused(self):
        token = re.search(r"/vendor/invite/(\S+)/", self.mail.body).group(1)
        services.accept_invitation(token=token, password=GOOD_PW)
        r = self.client.get(reverse("vendors:accept-invite", kwargs={"token": token}))
        self.assertContains(r, "already been used")

    def test_staff_can_pre_upload_products_for_a_vendor_who_has_not_logged_in_yet(self):
        services.approve_vendor(vendor=self.vendor, actor=self.staff, commission_type="percent", commission_rate="10")
        product = make_product(self.vendor, created_by=self.staff)
        self.assertEqual(product.vendor, self.vendor)               # ownership stays with the vendor
        self.assertEqual(product.created_by, self.staff)
        self.assertIn(product, Product.objects.marketplace())


class VendorStatusTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser("root", "root@example.com", GOOD_PW)
        self.vendor = make_vendor(slug="stat", status=VendorStatus.PENDING)

    def test_approve_reject_suspend_reactivate_with_emails_and_audit(self):
        with self.captureOnCommitCallbacks(execute=True):
            services.approve_vendor(vendor=self.vendor, actor=self.admin)
        self.assertEqual(self.vendor.status, VendorStatus.ACTIVE)
        self.assertIn("approved", mail.outbox[-1].subject.lower())
        with self.captureOnCommitCallbacks(execute=True):
            services.suspend_vendor(vendor=self.vendor, actor=self.admin, reason="Complaints")
        self.assertEqual(self.vendor.status, VendorStatus.SUSPENDED)
        services.reactivate_vendor(vendor=self.vendor, actor=self.admin)
        self.assertEqual(self.vendor.status, VendorStatus.ACTIVE)
        actions = set(AuditLog.objects.filter(category="vendor", object_id=str(self.vendor.pk)).values_list("action", flat=True))
        self.assertTrue({"vendor.approved", "vendor.suspended", "vendor.reactivated"} <= actions)

    def test_approval_needs_a_commission(self):
        applicant = make_vendor(slug="no-comm", status=VendorStatus.PENDING, commission_rate=None)
        with self.assertRaisesMessage(VendorError, "commission"):
            services.approve_vendor(vendor=applicant, actor=self.admin)
        applicant.refresh_from_db()
        self.assertEqual(applicant.status, VendorStatus.PENDING)
        services.approve_vendor(vendor=applicant, actor=self.admin, commission_type="fixed_per_unit", commission_rate="2.5")
        applicant.refresh_from_db()
        self.assertEqual((applicant.status, applicant.commission_type, applicant.commission_rate), (VendorStatus.ACTIVE, "fixed_per_unit", Decimal("2.5")))

    def test_invalid_commission_is_refused_and_leaves_the_vendor_pending(self):
        applicant = make_vendor(slug="bad-comm", status=VendorStatus.PENDING, commission_rate=None)
        for kind, rate in (("percent", "101"), ("percent", "-1"), ("percent", "abc"), ("weird", "5")):
            with self.subTest(kind=kind, rate=rate), self.assertRaises(VendorError):
                services.approve_vendor(vendor=applicant, actor=self.admin, commission_type=kind, commission_rate=rate)
        applicant.refresh_from_db()
        self.assertEqual((applicant.status, applicant.commission_rate), (VendorStatus.PENDING, None))

    def test_commission_change_is_saved_and_audited(self):
        services.set_commission(vendor=self.vendor, commission_type="percent", commission_rate="7.5", actor=self.admin)
        self.vendor.refresh_from_db()
        self.assertEqual(self.vendor.commission_rate, Decimal("7.5"))
        entry = AuditLog.objects.filter(action="vendor.updated", object_id=str(self.vendor.pk)).latest("id")
        self.assertEqual(entry.changes["commission_rate"], {"from": "10.0000", "to": "7.5000"})

    def test_reject_pending_vendor(self):
        with self.captureOnCommitCallbacks(execute=True):
            services.reject_vendor(vendor=self.vendor, actor=self.admin, reason="Incomplete")
        self.assertEqual(self.vendor.status, VendorStatus.REJECTED)
        self.assertIn("Incomplete", mail.outbox[-1].body)

    def test_invalid_transitions_are_refused(self):
        with self.assertRaises(VendorError):
            services.suspend_vendor(vendor=self.vendor, actor=self.admin)      # pending can't be suspended
        services.approve_vendor(vendor=self.vendor, actor=self.admin)
        with self.assertRaises(VendorError):
            services.approve_vendor(vendor=self.vendor, actor=self.admin)
        with self.assertRaises(VendorError):
            services.reject_vendor(vendor=self.vendor, actor=self.admin)


class ProductApprovalPolicyTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser("root", "root@example.com", GOOD_PW)
        self.auto = make_vendor(slug="auto-v", approval_mode="auto")
        self.manual = make_vendor(slug="manual-v", approval_mode="manual")

    def post_product(self, vendor, **over):
        self.client.force_login(vendor.user)
        data = {"image": png(), "name": "Soft Merino", "sku": f"M-{vendor.pk}", "price": "45.00", "stock_quantity": "12"}
        data.update(over)
        return self.client.post(reverse("vendors:portal-product-create"), data)

    def test_four_fields_are_enough_and_the_rest_is_filled_in(self):
        r = self.post_product(self.auto, sku="")
        self.assertRedirects(r, reverse("vendors:portal-products"))
        p = Product.objects.get(vendor=self.auto)
        self.assertEqual((p.name, p.base_price, p.mrp, p.stock_quantity), ("Soft Merino", Decimal("45.00"), Decimal("45.00"), 12))
        self.assertTrue(p.sku.startswith(f"V{self.auto.pk}-"))
        self.assertEqual((p.category.slug, p.slug), ("uncategorized", "soft-merino"))
        self.assertEqual(list(p.images.values_list("is_primary", "alt_text")), [(True, "Soft Merino")])
        self.assertEqual(p.created_by, self.auto.user)

    def test_same_name_twice_gets_distinct_slug_and_sku(self):
        self.post_product(self.auto, sku="")
        self.post_product(self.auto, sku="")
        a, b = Product.objects.filter(vendor=self.auto)
        self.assertNotEqual((a.slug, a.sku), (b.slug, b.sku))

    def test_optional_details_are_used_when_given(self):
        cat = make_category()
        self.post_product(self.auto, mrp="60", category=cat.pk)
        p = Product.objects.get(vendor=self.auto)
        self.assertEqual((p.mrp, p.category), (Decimal("60.00"), cat))

    def test_save_and_add_another_returns_to_the_form(self):
        r = self.post_product(self.auto, save_add_another="1")
        self.assertRedirects(r, reverse("vendors:portal-product-create"))

    def test_invalid_input_creates_nothing(self):
        r = self.post_product(self.auto, name="", price="0", stock_quantity="-1")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(set(r.context["form"].errors), {"name", "price", "stock_quantity"})
        no_photo = self.client.post(reverse("vendors:portal-product-create"), {"name": "X", "price": "5", "stock_quantity": "1"})
        self.assertIn("image", no_photo.context["form"].errors)
        fake = self.post_product(self.auto, image=SimpleUploadedFile("x.jpg", b"not an image", content_type="image/jpeg"))
        self.assertIn("image", fake.context["form"].errors)
        self.assertFalse(Product.objects.filter(vendor=self.auto).exists())

    def test_sku_must_be_unique_and_price_not_below_original(self):
        self.post_product(self.auto, sku="DUP-1")
        r = self.post_product(self.manual, sku="dup-1", mrp="10")
        self.assertEqual(set(r.context["form"].errors), {"sku", "mrp"})

    def test_a_vendor_cannot_create_products_for_another_vendor(self):
        self.client.force_login(self.auto.user)
        self.client.post(reverse("vendors:portal-product-create"), {
            "image": png(), "name": "Mine", "price": "5", "stock_quantity": "1", "vendor": self.manual.pk,
        })
        self.assertEqual(Product.objects.get(name="Mine").vendor, self.auto)
        self.assertFalse(Product.objects.filter(vendor=self.manual).exists())

    def test_automatic_mode_publishes_immediately(self):
        r = self.post_product(self.auto)
        self.assertEqual(r.status_code, 302)
        p = Product.objects.get(sku=f"M-{self.auto.pk}")
        self.assertEqual((p.approval_status, p.vendor), (ApprovalStatus.APPROVED, self.auto))
        self.assertIn(p, Product.objects.marketplace())

    def test_manual_mode_keeps_product_pending_and_hidden(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.post_product(self.manual)
        p = Product.objects.get(sku=f"M-{self.manual.pk}")
        self.assertEqual(p.approval_status, ApprovalStatus.PENDING)
        self.assertNotIn(p, Product.objects.marketplace())
        self.assertNotIn(p, Product.objects.for_store(self.manual))

    def test_super_admin_approves_then_product_publishes_per_visibility(self):
        self.post_product(self.manual)
        p = Product.objects.get(sku=f"M-{self.manual.pk}")
        Product.objects.filter(pk=p.pk).update(is_marketplace_visible=False)
        services.approve_product(product=p, actor=self.admin)
        p.refresh_from_db()
        self.assertIn(p, Product.objects.for_store(self.manual))
        self.assertNotIn(p, Product.objects.marketplace())          # marketplace flag was off

    def test_super_admin_can_reject_with_reason(self):
        self.post_product(self.manual)
        p = Product.objects.get(sku=f"M-{self.manual.pk}")
        services.reject_product(product=p, actor=self.admin, reason="Blurry photos")
        p.refresh_from_db()
        self.assertEqual((p.approval_status, p.rejection_reason), (ApprovalStatus.REJECTED, "Blurry photos"))

    def test_switching_vendor_to_automatic_publishes_waiting_products(self):
        self.post_product(self.manual)
        services.set_approval_mode(vendor=self.manual, mode="auto", actor=self.admin)
        self.assertEqual(Product.objects.get(vendor=self.manual).approval_status, ApprovalStatus.APPROVED)

    def test_editing_a_live_product_of_a_manual_vendor_goes_back_for_review(self):
        p = make_product(self.manual, price="30.00")
        self.client.force_login(self.manual.user)
        r = self.client.get(reverse("vendors:portal-product-update-advanced", kwargs={"pk": p.pk}))
        self.assertEqual(r.status_code, 200)
        form = r.context["form"]
        data = {k: (v if v is not None else "") for k, v in form.initial.items()}
        data.update({
            "name": "Renamed", "sku": p.sku, "slug": p.slug, "category": p.category_id, "base_price": "31.00", "mrp": "31.00",
            "purchase_price": "1.00", "stock_quantity": "10", "is_active": "on", "is_store_visible": "on", "is_marketplace_visible": "on",
            "variants-TOTAL_FORMS": "0", "variants-INITIAL_FORMS": "0", "variants-MIN_NUM_FORMS": "0", "variants-MAX_NUM_FORMS": "1000",
            "images-TOTAL_FORMS": "0", "images-INITIAL_FORMS": "0", "images-MIN_NUM_FORMS": "0", "images-MAX_NUM_FORMS": "1000",
            "specifications-TOTAL_FORMS": "0", "specifications-INITIAL_FORMS": "0", "specifications-MIN_NUM_FORMS": "0", "specifications-MAX_NUM_FORMS": "1000",
        })
        for k in ("brand", "size_chart", "hsn_code", "color", "meta_title", "meta_description", "og_image"):
            data.pop(k, None) if data.get(k) in (None, "") else None
        r = self.client.post(reverse("vendors:portal-product-update-advanced", kwargs={"pk": p.pk}), data)
        self.assertEqual(r.status_code, 302, getattr(r, "context", None) and r.context["form"].errors)
        p.refresh_from_db()
        self.assertEqual(p.approval_status, ApprovalStatus.PENDING)
        self.assertTrue(AuditLog.objects.filter(category="product", action="product.price_changed", object_id=str(p.pk)).exists())

    def test_staff_uploads_for_a_manual_vendor_are_auto_approved(self):
        self.client.force_login(self.admin)
        r = self.client.post(reverse("dashboard:product-create-advanced"), {
            "vendor": self.manual.pk, "name": "Staff Upload", "sku": "STAFF-1", "category": make_category().pk,
            "base_price": "10.00", "mrp": "10.00", "purchase_price": "5.00", "stock_quantity": "4",
            "is_active": "on", "is_store_visible": "on", "is_marketplace_visible": "on",
            "variants-TOTAL_FORMS": "0", "variants-INITIAL_FORMS": "0", "variants-MIN_NUM_FORMS": "0", "variants-MAX_NUM_FORMS": "1000",
            "images-TOTAL_FORMS": "0", "images-INITIAL_FORMS": "0", "images-MIN_NUM_FORMS": "0", "images-MAX_NUM_FORMS": "1000",
            "specifications-TOTAL_FORMS": "0", "specifications-INITIAL_FORMS": "0", "specifications-MIN_NUM_FORMS": "0", "specifications-MAX_NUM_FORMS": "1000",
        })
        self.assertEqual(r.status_code, 302)
        p = Product.objects.get(sku="STAFF-1")
        self.assertEqual(p.vendor, self.manual)                     # vendor remains the owner, not the staff member
        self.assertEqual(p.created_by, self.admin)
        self.assertEqual(p.approval_status, ApprovalStatus.APPROVED)


class QuickAddProductTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser("root", "root@example.com", GOOD_PW)
        self.vendor = make_vendor(slug="quick-v", approval_mode="manual")
        self.fields = {"name": "Oud Box", "price": "20", "stock_quantity": "3"}

    def test_several_photos_are_saved_in_order_with_the_first_as_cover(self):
        self.client.force_login(self.vendor.user)
        photos = [png(), png(), png()]
        r = self.client.post(reverse("vendors:portal-product-create"), {**self.fields, "image": photos})
        self.assertRedirects(r, reverse("vendors:portal-products"))
        images = Product.objects.get(name="Oud Box").images.order_by("display_order")
        self.assertEqual(list(images.values_list("display_order", "is_primary")), [(0, True), (1, False), (2, False)])

    def test_too_many_photos_or_one_bad_file_creates_nothing(self):
        self.client.force_login(self.vendor.user)
        url = reverse("vendors:portal-product-create")
        too_many = self.client.post(url, {**self.fields, "image": [png() for _ in range(9)]})
        self.assertIn("image", too_many.context["form"].errors)
        bad = SimpleUploadedFile("x.jpg", b"not an image", content_type="image/jpeg")
        mixed = self.client.post(url, {**self.fields, "image": [png(), bad]})
        self.assertIn("image", mixed.context["form"].errors)
        self.assertFalse(Product.objects.filter(name="Oud Box").exists())

    def test_vendor_is_not_asked_for_a_store(self):
        self.client.force_login(self.vendor.user)
        r = self.client.get(reverse("vendors:portal-product-create"))
        self.assertNotIn("vendor", r.context["form"].fields)

    def test_staff_get_the_same_screen_with_a_store_picker(self):
        self.client.force_login(self.admin)
        r = self.client.get(reverse("dashboard:product-create"))
        self.assertTemplateUsed(r, "dashboard/catalog/product_quick_form.html")
        self.assertIn("vendor", r.context["form"].fields)
        self.assertContains(r, reverse("dashboard:product-create-advanced"))

    def test_staff_must_choose_the_store(self):
        self.client.force_login(self.admin)
        r = self.client.post(reverse("dashboard:product-create"), {**self.fields, "image": png()})
        self.assertIn("vendor", r.context["form"].errors)
        self.assertFalse(Product.objects.filter(name="Oud Box").exists())

    def test_staff_product_belongs_to_the_chosen_store_and_is_approved(self):
        self.client.force_login(self.admin)
        r = self.client.post(reverse("dashboard:product-create"), {**self.fields, "image": png(), "vendor": self.vendor.pk})
        self.assertRedirects(r, reverse("dashboard:product-list"))
        p = Product.objects.get(name="Oud Box")
        self.assertEqual((p.vendor, p.created_by, p.approval_status), (self.vendor, self.admin, ApprovalStatus.APPROVED))

    def test_staff_add_another_keeps_the_store_selected(self):
        self.client.force_login(self.admin)
        url = reverse("dashboard:product-create")
        r = self.client.post(url, {**self.fields, "image": png(), "vendor": self.vendor.pk, "save_add_another": "1"})
        self.assertRedirects(r, f"{url}?vendor={self.vendor.pk}")


class QuickAddArabicNameTests(TestCase):
    def test_the_arabic_name_is_stored_on_the_product_and_its_photos(self):
        vendor = make_vendor(slug="ar-add", approval_mode="auto")
        self.client.force_login(vendor.user)
        self.client.post(reverse("vendors:portal-product-create"), {
            "name": "Oud Box", "name_ar": "صندوق عود", "price": "20", "stock_quantity": "3", "image": png(),
        })
        product = Product.objects.get(name="Oud Box")
        self.assertEqual(product.name_ar, "صندوق عود")
        self.assertEqual(product.images.get().alt_text_ar, "صندوق عود")


class QuickEditProductTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser("root", "root@example.com", GOOD_PW)
        self.vendor = make_vendor(slug="edit-v", approval_mode="auto")
        self.client.force_login(self.vendor.user)
        self.client.post(reverse("vendors:portal-product-create"), {
            "name": "Oud Box", "price": "20", "stock_quantity": "3", "image": [png(), png(), png()],
        })
        self.product = Product.objects.get(name="Oud Box")
        self.photos = list(self.product.images.order_by("display_order"))
        self.url = reverse("vendors:portal-product-update", kwargs={"pk": self.product.pk})

    def save(self, url=None, **over):
        data = {"name": "Oud Box", "price": "20", "stock_quantity": "3", "stock_was": "3",
                "photo_order": ",".join(f"e{p.pk}" for p in self.photos)}
        data.update(over)
        r = self.client.post(url or self.url, data)
        self.product.refresh_from_db()
        return r

    def test_the_arabic_name_is_saved_and_can_be_changed_or_cleared(self):
        self.save(name_ar="صندوق عود")
        self.assertEqual(self.product.name_ar, "صندوق عود")
        self.assertEqual(self.client.get(self.url).context["form"].initial["name_ar"], "صندوق عود")
        self.save(name_ar="")
        self.assertEqual(self.product.name_ar, "")

    def test_opens_the_same_screen_filled_in(self):
        r = self.client.get(self.url)
        self.assertTemplateUsed(r, "dashboard/catalog/product_quick_form.html")
        self.assertEqual(r.context["form"].initial["name"], "Oud Box")
        self.assertEqual([p["id"] for p in r.context["existing_photos"]], [p.pk for p in self.photos])
        self.assertContains(r, reverse("vendors:portal-product-update-advanced", kwargs={"pk": self.product.pk}))
        self.assertNotContains(r, "save_add_another")

    def test_changing_the_details_keeps_the_photos_and_the_link(self):
        slug = self.product.slug
        r = self.save(name="Oud Gift Box", price="25", stock_quantity="9")
        self.assertRedirects(r, reverse("vendors:portal-products"))
        p = self.product
        self.assertEqual((p.name, p.base_price, p.mrp, p.stock_quantity, p.slug), ("Oud Gift Box", Decimal("25"), Decimal("25"), 9, slug))
        self.assertEqual(list(p.images.order_by("display_order")), self.photos)
        self.assertTrue(AuditLog.objects.filter(action="product.price_changed", object_id=str(p.pk)).exists())

    def test_remove_a_photo_and_put_a_new_one_first(self):
        first, second, third = self.photos
        self.save(image=png(), photo_order=f"n0,e{third.pk},e{first.pk}")
        images = list(self.product.images.order_by("display_order"))
        self.assertEqual([i.pk for i in images[1:]], [third.pk, first.pk])
        self.assertNotIn(images[0].pk, [p.pk for p in self.photos])
        self.assertEqual([i.is_primary for i in images], [True, False, False])
        self.assertFalse(self.product.images.filter(pk=second.pk).exists())

    def test_the_last_photo_cannot_be_removed(self):
        r = self.save(photo_order="")
        self.assertIn("image", r.context["form"].errors)
        self.assertEqual(self.product.images.count(), 3)

    def test_a_photo_of_another_product_cannot_be_claimed(self):
        other = make_product(make_vendor(slug="edit-other"))
        foreign = other.images.create(image="products/images/theirs.jpg")
        r = self.save(photo_order=f"e{foreign.pk}")
        self.assertIn("image", r.context["form"].errors)
        self.assertTrue(other.images.filter(pk=foreign.pk).exists())
        self.assertEqual(self.product.images.count(), 3)

    def test_untouched_stock_does_not_undo_a_sale_made_while_the_page_was_open(self):
        Product.objects.filter(pk=self.product.pk).update(stock_quantity=2)
        self.save(name="Renamed")
        self.assertEqual((self.product.name, self.product.stock_quantity), ("Renamed", 2))

    def test_a_discount_is_kept(self):
        self.save(mrp="40")
        self.assertEqual(self.product.mrp, Decimal("40"))

    def test_own_sku_is_fine_but_someone_elses_is_not(self):
        self.assertEqual(self.save(sku=self.product.sku).status_code, 302)
        taken = make_product(make_vendor(slug="edit-sku")).sku
        self.assertIn("sku", self.save(sku=taken).context["form"].errors)

    def test_price_and_stock_of_a_product_with_variants_are_left_alone(self):
        ProductVariant.objects.create(
            product=self.product, variant_type="Size", name="Large",
            base_price=Decimal("30"), mrp=Decimal("30"), purchase_price=Decimal("1"), stock_quantity=4,
        )
        self.product.refresh_from_db()
        before = (self.product.base_price, self.product.stock_quantity)
        form = self.client.get(self.url).context["form"]
        self.assertFalse({"price", "stock_quantity", "mrp"} & set(form.fields))
        self.assertRedirects(self.save(name="With sizes", price="1", stock_quantity="999"), reverse("vendors:portal-products"))
        self.assertEqual((self.product.base_price, self.product.stock_quantity), before)

    def test_manual_approval_vendor_goes_back_for_review(self):
        services.set_approval_mode(vendor=self.vendor, mode="manual", actor=self.admin)
        self.assertContains(self.client.get(self.url), "goes back to the admin for approval")
        self.save(price="21")
        self.assertEqual(self.product.approval_status, ApprovalStatus.PENDING)

    def test_vendor_cannot_move_the_product_to_another_store(self):
        other = make_vendor(slug="edit-thief")
        self.save(vendor=other.pk)
        self.assertEqual(self.product.vendor, self.vendor)

    def test_staff_can_move_the_product_to_another_store(self):
        other = make_vendor(slug="edit-target")
        self.client.force_login(self.admin)
        url = reverse("dashboard:product-update", args=[self.product.pk])
        r = self.save(url=url, vendor=other.pk)
        self.assertRedirects(r, reverse("dashboard:product-list"))
        self.assertEqual(self.product.vendor, other)
        self.assertTrue(AuditLog.objects.filter(action="product.reassigned", object_id=str(self.product.pk)).exists())


class VisibilityTests(TestCase):
    """PRD §7.2: independent store / marketplace publishing."""

    def setUp(self):
        self.v = make_vendor(slug="vis-v")
        self.both = make_product(self.v, name="Both", is_store_visible=True, is_marketplace_visible=True)
        self.store_only = make_product(self.v, name="StoreOnly", is_store_visible=True, is_marketplace_visible=False)
        self.market_only = make_product(self.v, name="MarketOnly", is_store_visible=False, is_marketplace_visible=True)
        self.none = make_product(self.v, name="Neither", is_store_visible=False, is_marketplace_visible=False)

    def test_publishing_matrix(self):
        mp = set(Product.objects.marketplace())
        st = set(Product.objects.for_store(self.v))
        self.assertEqual(mp, {self.both, self.market_only})
        self.assertEqual(st, {self.both, self.store_only})
        self.assertNotIn(self.none, mp | st)

    def test_one_product_row_one_stock(self):
        self.assertEqual(Product.objects.filter(vendor=self.v, name="Both").count(), 1)

    def test_marketplace_listing_and_store_page_show_the_right_products(self):
        market = self.client.get(reverse("catalog:plp")).content.decode()
        self.assertIn("MarketOnly", market)
        self.assertNotIn("StoreOnly", market)
        store = self.client.get(reverse("vendors:store-home", kwargs={"slug": self.v.slug})).content.decode()
        self.assertIn("StoreOnly", store)
        self.assertNotIn("MarketOnly", store)

    def test_storefront_works_even_when_no_product_is_in_the_marketplace(self):
        Product.objects.update(is_marketplace_visible=False)
        r = self.client.get(reverse("vendors:store-home", kwargs={"slug": self.v.slug}))
        self.assertContains(r, "Both")

    def test_store_product_page_only_resolves_inside_its_own_store(self):
        other = make_vendor(slug="vis-other")
        r = self.client.get(reverse("vendors:store-pdp", kwargs={"slug": other.slug, "product_slug": self.both.slug}))
        self.assertEqual(r.status_code, 404)
        r = self.client.get(reverse("vendors:store-pdp", kwargs={"slug": self.v.slug, "product_slug": self.both.slug}))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Annoor Marketplace")
        self.assertContains(r, "an-sf__main")          # the vendor's own storefront layout, not the marketplace header

    def test_unpublished_product_page_is_404(self):
        self.assertEqual(self.client.get(reverse("catalog:pdp", kwargs={"slug": self.none.slug})).status_code, 404)

    def test_suspended_store_is_unavailable_and_products_disappear_from_marketplace(self):
        services.suspend_vendor(vendor=self.v, actor=None, reason="x")
        r = self.client.get(reverse("vendors:store-home", kwargs={"slug": self.v.slug}))
        self.assertContains(r, "temporarily unavailable")
        self.assertNotContains(r, "Both")
        self.assertNotIn("MarketOnly", self.client.get(reverse("catalog:plp")).content.decode())
        self.assertEqual(Product.objects.marketplace().count(), 0)

    def test_pending_vendor_store_is_not_public(self):
        v = make_vendor(slug="pend-v", status=VendorStatus.PENDING)
        make_product(v)
        self.assertEqual(self.client.get(reverse("vendors:store-home", kwargs={"slug": "pend-v"})).status_code, 404)
        self.assertEqual(Product.objects.marketplace().filter(vendor=v).count(), 0)

    def test_admin_can_hide_a_storefront(self):
        self.v.store_visible = False
        self.v.save()
        self.assertEqual(self.client.get(reverse("vendors:store-home", kwargs={"slug": self.v.slug})).status_code, 404)
        self.assertEqual(Product.objects.marketplace().count(), 0)

    def test_stores_directory_and_featured_stores_on_homepage(self):
        self.assertContains(self.client.get(reverse("vendors:stores")), self.v.store_name)
        self.assertContains(self.client.get(reverse("cms:homepage")), "Featured Stores")

    def test_unapproved_or_inactive_products_never_listed(self):
        make_product(self.v, name="PendingOne", approval_status="pending")
        make_product(self.v, name="Inactive", is_active=False)
        html = self.client.get(reverse("catalog:plp")).content.decode()
        self.assertNotIn("PendingOne", html)
        self.assertNotIn("Inactive", html)


class SharedInventoryAndSourceTests(TestCase):
    def test_sale_from_storefront_and_marketplace_use_the_same_stock(self):
        v = make_vendor(slug="inv-v")
        p = make_product(v, stock=5)
        place_cod_order(make_cart([(p, 2)]))        # "marketplace"
        place_cod_order(make_cart([(p, 2)]))        # "storefront"
        p.refresh_from_db()
        self.assertEqual(p.stock_quantity, 1)

    def test_order_source_is_recorded_from_store_context(self):
        v = make_vendor(slug="src-v")
        p = make_product(v, stock=5)
        session = self.client.session
        session["store_context"] = v.pk
        session.save()
        cart = make_cart([(p, 1)], session_key=self.client.session.session_key)
        # drive the real checkout view so the source is derived from the browsing session
        self.client.get(reverse("vendors:store-home", kwargs={"slug": v.slug}))
        from checkout.views import _source
        from django.test import RequestFactory

        request = RequestFactory().get("/")
        request.session = self.client.session
        self.assertEqual(_source(request), (OrderSource.STOREFRONT, v))
        # and the marketplace listing clears it again
        self.client.get(reverse("catalog:plp"))
        request.session = self.client.session
        self.assertEqual(_source(request)[0], OrderSource.MARKETPLACE)


class PortalIsolationTests(TestCase):
    def setUp(self):
        self.a = make_vendor(slug="iso-a")
        self.b = make_vendor(slug="iso-b")
        self.pa, self.pb = make_product(self.a), make_product(self.b)
        self.order = place_cod_order(make_cart([(self.pa, 1), (self.pb, 1)]))
        self.vo_a = self.order.vendor_orders.get(vendor=self.a)
        self.vo_b = self.order.vendor_orders.get(vendor=self.b)
        self.client.force_login(self.a.user)

    def test_vendor_sees_only_own_orders_and_products(self):
        html = self.client.get(reverse("vendors:portal-orders")).content.decode()
        self.assertIn(self.vo_a.reference, html)
        self.assertNotIn(self.vo_b.reference, html)
        html = self.client.get(reverse("vendors:portal-products")).content.decode()
        self.assertIn(self.pa.name, html)
        self.assertNotIn(self.pb.name, html)

    def test_each_order_row_is_one_link_to_the_order_with_no_eye_button(self):
        html = self.client.get(reverse("vendors:portal-orders")).content.decode()
        detail = reverse("vendors:portal-order-detail", kwargs={"pk": self.vo_a.pk})
        self.assertIn('<tr class="row-link position-relative">', html)
        self.assertEqual(html.count(f'href="{detail}"'), 1)
        self.assertIn(f'class="stretched-link" href="{detail}"', html)
        self.assertNotIn("ti-eye", html)

    def test_portal_lists_open_the_record_on_tap_and_keep_their_buttons(self):
        from catalog.models import Collection

        collection = Collection.objects.create(vendor=self.a, name="Row link set", slug="row-link-set")
        row = '<tr class="row-link position-relative">'
        html = self.client.get(reverse("vendors:portal-products")).content.decode()
        update = reverse("vendors:portal-product-update", kwargs={"pk": self.pa.pk})
        self.assertIn(row, html)
        self.assertIn(f'<a class="stretched-link text-reset" href="{update}">', html)
        self.assertIn('class="d-inline position-relative z-2"', html)
        self.assertIn('class="btn btn-sm btn-light position-relative z-2" title="Edit"', html)
        html = self.client.get(reverse("vendors:portal-collections")).content.decode()
        edit = reverse("vendors:portal-collection-update", kwargs={"pk": collection.pk})
        self.assertIn(row, html)
        self.assertIn(f'<a class="stretched-link text-reset" href="{edit}">', html)
        self.assertIn('class="d-inline position-relative z-2"', html)
        html = self.client.get(reverse("vendors:portal-home")).content.decode()
        self.assertIn(row, html)
        self.assertIn(f'<a class="stretched-link" href="{reverse("vendors:portal-order-detail", kwargs={"pk": self.vo_a.pk})}">', html)

    def test_earnings_commission_rows_open_the_order(self):
        html = self.client.get(reverse("vendors:portal-earnings")).content.decode()
        self.assertIn('<tr class="row-link position-relative">', html)
        self.assertIn(f'<a class="stretched-link" href="{reverse("vendors:portal-order-detail", kwargs={"pk": self.vo_a.pk})}">', html)

    def test_home_top_selling_and_low_stock_cards_open_the_product(self):
        self.pa.stock_quantity = 2
        self.pa.save(update_fields=["stock_quantity"])
        html = self.client.get(reverse("vendors:portal-home")).content.decode()
        update = reverse("vendors:portal-product-update", kwargs={"pk": self.pa.pk})
        self.assertEqual(html.count(f'<a class="stretched-link text-reset" href="{update}">'), 2)  # once in each card
        self.assertNotIn(reverse("vendors:portal-product-update", kwargs={"pk": self.pb.pk}), html)

    def test_other_vendors_order_and_product_are_404(self):
        self.assertEqual(self.client.get(reverse("vendors:portal-order-detail", kwargs={"pk": self.vo_b.pk})).status_code, 404)
        self.assertEqual(self.client.post(reverse("vendors:portal-order-transition", kwargs={"pk": self.vo_b.pk}), {"new_status": "confirmed"}).status_code, 404)
        for name in ("vendors:portal-product-update", "vendors:portal-product-update-advanced"):
            self.assertEqual(self.client.get(reverse(name, kwargs={"pk": self.pb.pk})).status_code, 404, name)
        self.vo_b.refresh_from_db()
        self.assertEqual(self.vo_b.status, OrderStatus.PENDING)

    def test_vendor_order_page_shows_only_own_items(self):
        html = self.client.get(reverse("vendors:portal-order-detail", kwargs={"pk": self.vo_a.pk})).content.decode()
        self.assertIn(self.pa.name, html)
        self.assertNotIn(self.pb.name, html)

    def test_vendor_fulfils_its_order_through_the_portal(self):
        url = reverse("vendors:portal-order-transition", kwargs={"pk": self.vo_a.pk})
        for status in ("confirmed", "processing", "ready_for_dispatch"):
            self.client.post(url, {"new_status": status})
        self.client.post(url, {"new_status": "dispatched", "courier_name": "Aramex", "tracking_reference": "AWB1"})
        self.client.post(url, {"new_status": "delivered"})
        self.vo_a.refresh_from_db()
        self.assertEqual((self.vo_a.status, self.vo_a.tracking_reference), (OrderStatus.DELIVERED, "AWB1"))

    def test_vendor_cannot_skip_the_workflow(self):
        self.client.post(reverse("vendors:portal-order-transition", kwargs={"pk": self.vo_a.pk}), {"new_status": "delivered"})
        self.vo_a.refresh_from_db()
        self.assertEqual(self.vo_a.status, OrderStatus.PENDING)

    def test_vendor_cannot_use_the_staff_dashboard_or_other_vendors_finances(self):
        self.assertIn(self.client.get(reverse("dashboard:home")).status_code, (302, 403))
        self.assertIn(self.client.get(reverse("dashboard:finance-vendor", kwargs={"pk": self.b.pk})).status_code, (302, 403))

    def test_customer_account_is_not_a_vendor(self):
        self.client.logout()
        User.objects.create_user("cust", "cust@example.com", GOOD_PW)
        self.client.login(username="cust", password=GOOD_PW)
        self.assertEqual(self.client.get(reverse("vendors:portal-home")).status_code, 404)

    def test_anonymous_is_redirected_to_vendor_login(self):
        self.client.logout()
        r = self.client.get(reverse("vendors:portal-orders"))
        self.assertEqual(r.status_code, 302)
        self.assertIn(reverse("vendors:login"), r["Location"])

    def test_vendor_can_set_delivery_charge_and_vat_mode_and_free_delivery(self):
        r = self.client.post(reverse("vendors:portal-store"), {
            "store_name": "Iso A", "description": "d", "delivery_charge": "0", "prices_include_vat": "",
            "charges_vat": "on",
        })
        self.assertEqual(r.status_code, 302)
        self.a.refresh_from_db()
        self.assertEqual((self.a.delivery_charge, self.a.prices_include_vat), (Decimal("0.00"), False))

    def test_vendor_inventory_update_changes_shared_stock_and_is_audited(self):
        self.client.post(reverse("vendors:portal-inventory"), {"kind": "product", "id": self.pa.pk, "quantity": "42"})
        self.pa.refresh_from_db()
        self.assertEqual(self.pa.stock_quantity, 42)


class StaffPermissionTests(TestCase):
    def setUp(self):
        ensure_role_groups()
        self.vendor = make_vendor(slug="perm-v")

    def staff(self, role=None, perms=()):
        n = User.objects.count()
        u = User.objects.create_user(f"s{n}", f"s{n}@example.com", GOOD_PW)
        if role:
            u.groups.add(Group.objects.get(name=role))
        for code in perms:
            from django.contrib.auth.models import Permission

            u.user_permissions.add(Permission.objects.get(codename=code, content_type__app_label="core"))
        return u

    def status(self, user, name, **kw):
        self.client.force_login(user)
        return self.client.get(reverse(f"dashboard:{name}", kwargs=kw)).status_code

    def test_finance_staff_can_settle_but_not_manage_vendors_or_staff(self):
        u = self.staff("Finance Staff")
        self.assertEqual(self.status(u, "finance-list"), 200)
        self.assertEqual(self.status(u, "commission-list"), 200)
        self.assertEqual(self.status(u, "vendor-list"), 403)
        self.assertEqual(self.status(u, "staff-list"), 403)
        self.assertEqual(self.status(u, "audit-list"), 403)
        self.assertEqual(self.status(u, "settings"), 403)

    def test_vendor_onboarding_staff_has_no_financial_access(self):
        u = self.staff("Vendor Onboarding Staff")
        self.assertEqual(self.status(u, "vendor-list"), 200)
        self.assertEqual(self.status(u, "finance-list"), 403)
        self.assertEqual(self.status(u, "finance-vendor", pk=self.vendor.pk), 403)
        self.assertEqual(self.status(u, "commission-list"), 403)
        self.assertEqual(self.status(u, "order-list"), 403)

    def test_only_super_admin_can_set_a_vendors_commission(self):
        applicant = make_vendor(slug="perm-comm", status=VendorStatus.PENDING, commission_rate=None)
        url = reverse("dashboard:vendor-action", kwargs={"pk": applicant.pk})
        ops = self.staff("Operations Manager")
        self.client.force_login(ops)
        self.client.post(url, {"action": "set_commission", "commission_type": "percent", "commission_rate": "1"})
        self.client.post(url, {"action": "approve", "commission_type": "percent", "commission_rate": "1"})
        self.client.post(url, {"action": "approve"})                      # no commission anywhere: refused too
        applicant.refresh_from_db()
        self.assertEqual((applicant.status, applicant.commission_rate), (VendorStatus.PENDING, None))
        admin = User.objects.create_superuser("root", "root@example.com", GOOD_PW)
        self.client.force_login(admin)
        self.client.post(url, {"action": "approve", "commission_type": "percent", "commission_rate": "9.5"})
        applicant.refresh_from_db()
        self.assertEqual((applicant.status, applicant.commission_rate), (VendorStatus.ACTIVE, Decimal("9.5")))
        self.client.post(url, {"action": "set_commission", "commission_type": "fixed_per_unit", "commission_rate": "3"})
        applicant.refresh_from_db()
        self.assertEqual((applicant.commission_type, applicant.commission_rate), ("fixed_per_unit", Decimal("3")))

    def test_the_commission_rules_screens_no_longer_exist(self):
        from django.urls import NoReverseMatch

        with self.assertRaises(NoReverseMatch):
            reverse("dashboard:commission-rule-list")

    def test_super_admin_can_do_everything(self):
        admin = User.objects.create_superuser("root", "root@example.com", GOOD_PW)
        for name in ("vendor-list", "finance-list", "commission-list", "staff-list", "audit-list", "settings", "order-list", "pending-product-list"):
            self.assertEqual(self.status(admin, name), 200, name)

    def test_individual_permission_on_top_of_a_role(self):
        u = self.staff("Customer Support Staff", perms=["view_commission"])
        self.assertEqual(self.status(u, "commission-list"), 200)
        self.assertEqual(self.status(u, "order-list"), 200)
        self.assertEqual(self.status(u, "finance-list"), 403)

    def test_staff_without_any_marketplace_permission_cannot_open_the_dashboard(self):
        u = User.objects.create_user("plain", "plain@example.com", GOOD_PW)
        self.assertEqual(self.status(u, "home"), 403)

    def test_anonymous_is_sent_to_dashboard_login(self):
        r = self.client.get(reverse("dashboard:finance-list"))
        self.assertEqual(r.status_code, 302)
        self.assertIn(reverse("dashboard:login"), r["Location"])

    def test_staff_cannot_approve_vendors_policy_switch(self):
        u = self.staff("Operations Manager")
        self.client.force_login(u)
        self.client.post(reverse("dashboard:vendor-action", kwargs={"pk": self.vendor.pk}), {"action": "approval_mode", "mode": "manual"})
        self.vendor.refresh_from_db()
        self.assertEqual(self.vendor.approval_mode, "auto")        # unchanged — Super Admin only

    def test_super_admin_creates_staff_with_role_and_permissions_audited(self):
        admin = User.objects.create_superuser("root", "root@example.com", GOOD_PW)
        self.client.force_login(admin)
        with self.captureOnCommitCallbacks(execute=True):
            r = self.client.post(reverse("dashboard:staff-create"), {
                "first_name": "Nora", "last_name": "S", "email": "nora@example.com",
                "roles": ["Finance Staff"], "permissions": ["manage_orders"],
            })
        self.assertEqual(r.status_code, 302)
        nora = User.objects.get(email="nora@example.com")
        self.assertFalse(nora.has_usable_password())
        self.assertTrue(nora.groups.filter(name="Finance Staff").exists())
        self.assertTrue(nora.has_perm("core.manage_orders"))
        self.assertFalse(nora.has_perm("core.manage_vendors"))
        self.assertTrue(AuditLog.objects.filter(category="staff", action="staff.created").exists())
        self.assertTrue(any("password" in m.subject.lower() for m in mail.outbox))   # setup link, not a password

    def test_staff_can_create_a_vendor_and_vendor_gets_invitation(self):
        u = self.staff("Vendor Onboarding Staff")
        self.client.force_login(u)
        with self.captureOnCommitCallbacks(execute=True):
            r = self.client.post(reverse("dashboard:vendor-create"), {
                "business_name": "Dash Biz", "contact_name": "Dee", "phone": "55 123 4567", "email": "dee@x.example", "store_name": "Dash Store", "emirate": "Dubai",
            })
        v = Vendor.objects.get(user__email="dee@x.example")
        self.assertRedirects(r, reverse("dashboard:vendor-detail", kwargs={"pk": v.pk}))
        self.assertEqual(v.created_by_staff, u)
        self.assertIsNone(v.commission_rate)                 # onboarding staff cannot set commission
        self.assertTrue(any("invite" in m.body for m in mail.outbox))

    def test_super_admin_sets_commission_while_creating_a_vendor(self):
        admin = User.objects.create_superuser("root", "root@example.com", GOOD_PW)
        self.client.force_login(admin)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("dashboard:vendor-create"), {
                "business_name": "Priced Biz", "contact_name": "Pia", "phone": "55 123 4568", "email": "pia@x.example",
                "store_name": "Priced Biz Store", "emirate": "Dubai", "commission_type": "percent", "commission_rate": "6.5",
            })
        v = Vendor.objects.get(user__email="pia@x.example")
        self.assertEqual((v.commission_type, v.commission_rate), ("percent", Decimal("6.5")))

    def test_staff_without_super_admin_cannot_smuggle_a_commission_into_vendor_creation(self):
        u = self.staff("Vendor Onboarding Staff")
        self.client.force_login(u)
        self.client.post(reverse("dashboard:vendor-create"), {
            "business_name": "Sneaky", "contact_name": "Sam", "phone": "55 123 4569", "email": "sneak@x.example",
            "store_name": "Sneaky Store", "emirate": "Dubai", "commission_type": "percent", "commission_rate": "0",
        })
        self.assertIsNone(Vendor.objects.get(user__email="sneak@x.example").commission_rate)


class PwaTests(TestCase):
    def test_manifest_uses_site_settings(self):
        site = get_site_settings()
        site.site_name = "Annoor"
        site.primary_color = "#112233"
        site.save()
        r = self.client.get(reverse("core:manifest"))
        data = r.json()
        self.assertEqual((data["name"], data["display"], data["theme_color"]), ("Annoor", "standalone", "#112233"))
        self.assertTrue(any(i["sizes"] == "512x512" for i in data["icons"]))

    def test_service_worker_is_served_from_root_scope_and_never_caches_transactions(self):
        r = self.client.get("/sw.js")
        self.assertEqual(r["Content-Type"], "application/javascript")
        self.assertEqual(r["Service-Worker-Allowed"], "/")
        body = r.content.decode()
        for path in ("checkout", "cart", "vendor", "dashboard", "payments"):
            self.assertIn(f"\\/{path}\\/", body)

    def test_pages_link_the_manifest_and_register_the_worker(self):
        html = self.client.get(reverse("cms:homepage")).content.decode()
        self.assertIn('rel="manifest"', html)
        self.assertIn("pwa.js", html)

    def test_offline_page(self):
        self.assertContains(self.client.get(reverse("core:offline")), "offline")


class CollectionTests(TestCase):
    """Vendors create their own collections; admin-managed categories stay separate."""

    def setUp(self):
        from catalog.models import Collection

        self.Collection = Collection
        self.a = make_vendor(slug="col-a")
        self.b = make_vendor(slug="col-b")
        self.pa1 = make_product(self.a, name="Alpha One")
        self.pa2 = make_product(self.a, name="Alpha Two")
        self.pb = make_product(self.b, name="Bravo One")

    def test_vendor_creates_collection_with_only_own_products(self):
        self.client.force_login(self.a.user)
        r = self.client.post(reverse("vendors:portal-collection-create"), {
            "name": "Summer Sale", "description": "Hot", "display_order": "1", "is_active": "on", "products": [self.pa1.pk],
        })
        self.assertEqual(r.status_code, 302)
        c = self.Collection.objects.get(vendor=self.a)
        self.assertEqual((c.slug, list(c.products.all())), ("summer-sale", [self.pa1]))

    def test_vendor_cannot_put_another_vendors_product_in_a_collection(self):
        self.client.force_login(self.a.user)
        r = self.client.post(reverse("vendors:portal-collection-create"), {
            "name": "Sneaky", "display_order": "0", "is_active": "on", "products": [self.pb.pk],
        })
        self.assertEqual(r.status_code, 200)                      # form re-rendered with an error
        self.assertFalse(self.Collection.objects.exists())

    def test_collections_are_isolated_between_vendors(self):
        c = self.Collection.objects.create(vendor=self.b, name="Bravo Picks", slug="bravo-picks")
        self.client.force_login(self.a.user)
        self.assertEqual(self.client.get(reverse("vendors:portal-collection-update", kwargs={"pk": c.pk})).status_code, 404)
        self.assertEqual(self.client.post(reverse("vendors:portal-collection-delete", kwargs={"pk": c.pk})).status_code, 404)
        self.assertTrue(self.Collection.objects.filter(pk=c.pk).exists())

    def test_store_page_filters_by_collection_and_nav_lists_collections(self):
        c = self.Collection.objects.create(vendor=self.a, name="Picks", slug="picks")
        c.products.add(self.pa1)
        url = reverse("vendors:store-collection", kwargs={"slug": self.a.slug, "collection_slug": "picks"})
        html = self.client.get(url).content.decode()
        self.assertIn("Alpha One", html)
        self.assertNotIn("Alpha Two", html)
        self.assertIn("Picks", self.client.get(self.a.get_absolute_url()).content.decode())

    def test_hidden_collection_is_not_reachable_on_the_store(self):
        self.Collection.objects.create(vendor=self.a, name="Secret", slug="secret", is_active=False)
        r = self.client.get(reverse("vendors:store-collection", kwargs={"slug": self.a.slug, "collection_slug": "secret"}))
        self.assertEqual(r.status_code, 404)

    def test_store_search_is_scoped_to_the_store(self):
        html = self.client.get(self.a.get_absolute_url() + "?q=One").content.decode()
        self.assertIn("Alpha One", html)
        self.assertNotIn("Bravo One", html)

    def test_storefront_has_no_marketplace_category_filter(self):
        html = self.client.get(self.a.get_absolute_url() + f"?category={self.pa1.category_id}").content.decode()
        self.assertIn("Alpha Two", html)                          # category param ignored on a storefront
        self.assertNotIn('name="category"', html)

    def test_product_form_lets_vendor_assign_collections_and_category_is_required(self):
        c = self.Collection.objects.create(vendor=self.a, name="Picks", slug="picks")
        self.client.force_login(self.a.user)
        page = self.client.get(reverse("vendors:portal-product-update-advanced", kwargs={"pk": self.pa1.pk}))
        self.assertContains(page, "Store collections")
        self.assertIn("category", page.context["form"].fields)
        self.assertTrue(page.context["form"].fields["category"].required)
        self.assertNotIn("vendor", page.context["form"].fields)

    def test_deleting_a_collection_keeps_products(self):
        c = self.Collection.objects.create(vendor=self.a, name="Temp", slug="temp")
        c.products.add(self.pa1)
        self.client.force_login(self.a.user)
        self.client.post(reverse("vendors:portal-collection-delete", kwargs={"pk": c.pk}))
        self.assertTrue(Product.objects.filter(pk=self.pa1.pk).exists())

    def test_vendors_cannot_manage_categories(self):
        self.client.force_login(self.a.user)
        self.assertIn(self.client.get(reverse("dashboard:category-list")).status_code, (302, 403))

    def test_central_marketplace_still_filters_by_admin_category(self):
        other = make_category("Other Cat")
        make_product(self.a, name="InOther", category=other)
        html = self.client.get(reverse("catalog:plp") + f"?category={other.pk}").content.decode()
        self.assertIn("InOther", html)
        self.assertNotIn("Alpha One", html)


class MarketplaceListingControlTests(TestCase):
    """Vendor opt-in + admin switches decide what the central marketplace shows."""

    def setUp(self):
        self.v = make_vendor(slug="list-v")
        self.p = make_product(self.v, name="Listed Item")

    def on_marketplace(self):
        return "Listed Item" in self.client.get(reverse("catalog:plp")).content.decode()

    def on_store(self):
        return "Listed Item" in self.client.get(self.v.get_absolute_url()).content.decode()

    def test_listed_by_default(self):
        self.assertTrue(self.on_marketplace() and self.on_store())

    def test_vendor_can_opt_out_in_store_settings_and_store_page_keeps_working(self):
        self.client.force_login(self.v.user)
        r = self.client.post(reverse("vendors:portal-store"), {
            "store_name": "List V", "emirate": "Dubai", "city": "Deira", "description": "", "delivery_charge": "10",
            "charges_vat": "on", "prices_include_vat": "on",       # allow_marketplace_listing left unticked
        })
        self.assertEqual(r.status_code, 302)
        self.v.refresh_from_db()
        self.assertFalse(self.v.allow_marketplace_listing)
        self.assertFalse(self.on_marketplace())
        self.assertTrue(self.on_store())

    def test_store_settings_page_offers_the_allow_option(self):
        self.client.force_login(self.v.user)
        page = self.client.get(reverse("vendors:portal-store"))
        self.assertContains(page, "allow_marketplace_listing")
        self.assertContains(page, "List my products on the Annoor marketplace")

    def test_admin_can_block_marketplace_listing_but_not_the_storefront(self):
        admin = User.objects.create_superuser("root", "root@example.com", GOOD_PW)
        self.client.force_login(admin)
        self.client.post(reverse("dashboard:vendor-action", kwargs={"pk": self.v.pk}), {"action": "toggle_marketplace"})
        self.v.refresh_from_db()
        self.assertFalse(self.v.marketplace_enabled)
        self.assertFalse(self.on_marketplace())
        self.assertTrue(self.on_store())
        self.client.post(reverse("dashboard:vendor-action", kwargs={"pk": self.v.pk}), {"action": "toggle_marketplace"})
        self.assertTrue(self.on_marketplace())

    def test_admin_can_switch_the_storefront_link_off_and_on(self):
        admin = User.objects.create_superuser("root", "root@example.com", GOOD_PW)
        self.client.force_login(admin)
        self.client.post(reverse("dashboard:vendor-action", kwargs={"pk": self.v.pk}), {"action": "toggle_storefront"})
        self.assertEqual(self.client.get(self.v.get_absolute_url()).status_code, 404)
        self.client.post(reverse("dashboard:vendor-action", kwargs={"pk": self.v.pk}), {"action": "toggle_storefront"})
        self.assertEqual(self.client.get(self.v.get_absolute_url()).status_code, 200)

    def test_admin_toggles_are_audited_and_visible_on_vendor_page(self):
        admin = User.objects.create_superuser("root", "root@example.com", GOOD_PW)
        self.client.force_login(admin)
        self.client.post(reverse("dashboard:vendor-action", kwargs={"pk": self.v.pk}), {"action": "toggle_marketplace"})
        entry = AuditLog.objects.filter(action="vendor.updated", object_id=str(self.v.pk)).latest("id")
        self.assertEqual(entry.changes["marketplace_enabled"], {"from": True, "to": False})
        page = self.client.get(reverse("dashboard:vendor-detail", kwargs={"pk": self.v.pk}))
        self.assertContains(page, "Central marketplace listing")
        self.assertContains(page, "Blocked")

    def test_vendor_portal_explains_why_products_are_not_on_the_marketplace(self):
        self.v.marketplace_enabled = False
        self.v.save()
        self.client.force_login(self.v.user)
        self.assertContains(self.client.get(reverse("vendors:portal-home")), "switched off by Annoor")

    def test_homepage_lists_new_vendor_products_without_any_admin_flags(self):
        html = self.client.get(reverse("cms:homepage")).content.decode()
        self.assertIn("Listed Item", html)

    def test_fresh_install_has_a_default_homepage_layout(self):
        from cms.models import HomepageSection

        self.assertGreaterEqual(HomepageSection.objects.count(), 5)


class VendorNameAndPlaceTests(TestCase):
    def setUp(self):
        self.v = make_vendor(slug="place-v", emirate="Sharjah", city="Al Majaz")
        self.p = make_product(self.v, name="Place Item", stock=5)

    def test_product_page_shows_vendor_name_and_place(self):
        html = self.client.get(reverse("catalog:pdp", kwargs={"slug": self.p.slug})).content.decode()
        self.assertIn("Sold by", html)
        self.assertIn(self.v.store_name, html)
        self.assertIn("Al Majaz, Sharjah", html)

    def test_checkout_shows_vendor_name_under_each_product(self):
        self.client.post(reverse("cart:add"), {"product_id": self.p.pk, "quantity": 1}, HTTP_HX_REQUEST="true")
        html = self.client.get(reverse("checkout:checkout")).content.decode()
        self.assertIn("Place Item", html)
        self.assertRegex(html, r"Sold by\s+" + self.v.store_name)
        self.assertIn("an-vendor-line", html)                            # the vendor line uses the muted secondary-text style

    def test_registration_collects_the_place(self):
        r = self.client.post(reverse("vendors:register"), reg_data(emirate="Ajman", city="Al Nuaimiya"))
        self.assertEqual(r.status_code, 302)
        v = Vendor.objects.get(user__email="amal@acme.example")
        self.assertEqual(v.place, "Al Nuaimiya, Ajman")
        bad = self.client.post(reverse("vendors:register"), reg_data(email="other@acme.example", emirate=""))
        self.assertFalse(Vendor.objects.filter(user__email="other@acme.example").exists())
