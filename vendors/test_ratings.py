"""Store rating: admin starting rating blended with approved product reviews, recalculated nightly."""

from __future__ import annotations

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.services import login_or_create_customer_by_email
from catalog.models import ModerationStatus, Review
from core.models import AuditLog
from vendors.services import VendorError, compute_vendor_rating, recalculate_vendor_ratings, set_initial_rating
from vendors.tasks import recalculate_vendor_ratings_task
from vendors.testing import make_product, make_vendor

D = Decimal
User = get_user_model()
PW = "Admin-Pass-12345"


def review(product, rating, status=ModerationStatus.APPROVED, n=[0]):
    n[0] += 1
    customer = login_or_create_customer_by_email(email=f"rater{n[0]}@example.com", name="Rater")
    return Review.objects.create(
        product=product, customer=customer, rating=rating, title="t", body="b", moderation_status=status
    )


class RatingMathTests(TestCase):
    def test_starting_rating_fades_as_reviews_arrive(self):
        # prior weight 5: (4.0*5 + 10) / (5 + 2) = 4.2857
        self.assertEqual(compute_vendor_rating(initial=D("4.0"), review_total=10, review_count=2), D("4.29"))
        # after 95 five-star reviews the admin's 2.0 has almost no say: (10 + 475) / 100
        self.assertEqual(compute_vendor_rating(initial=D("2.0"), review_total=475, review_count=95), D("4.85"))

    def test_edge_cases(self):
        self.assertEqual(compute_vendor_rating(initial=D("4.5"), review_total=0, review_count=0), D("4.50"))
        self.assertEqual(compute_vendor_rating(initial=None, review_total=9, review_count=2), D("4.50"))
        self.assertIsNone(compute_vendor_rating(initial=None, review_total=0, review_count=0))


class RecalculationTests(TestCase):
    def setUp(self):
        self.a = make_vendor(slug="rate-a", initial_rating=D("4.0"))
        self.b = make_vendor(slug="rate-b")
        self.c = make_vendor(slug="rate-c", initial_rating=D("3.5"))
        self.pa = make_product(self.a)
        self.pb = make_product(self.b)

    def test_only_approved_reviews_of_the_vendors_own_products_count(self):
        review(self.pa, 5)
        review(self.pa, 5)
        review(self.pa, 1, ModerationStatus.PENDING)      # not yet moderated
        review(self.pa, 1, ModerationStatus.REJECTED)
        review(self.pb, 2)                                # another vendor's product
        changed = recalculate_vendor_ratings()
        for v in (self.a, self.b, self.c):
            v.refresh_from_db()
        self.assertEqual(changed, 3)
        self.assertEqual((self.a.rating, self.a.rating_count), (D("4.29"), 2))
        self.assertEqual((self.b.rating, self.b.rating_count), (D("2.00"), 1))   # no starting rating: plain average
        self.assertEqual((self.c.rating, self.c.rating_count), (D("3.50"), 0))   # nothing but the admin's number
        self.assertIsNotNone(self.a.rating_updated_at)

    def test_second_run_changes_nothing_and_cost_does_not_grow_with_vendors(self):
        review(self.pa, 5)
        recalculate_vendor_ratings()
        with self.assertNumQueries(2):          # one aggregate + one vendor SELECT; nothing to write
            self.assertEqual(recalculate_vendor_ratings(), 0)
        review(self.pb, 4)
        with self.assertNumQueries(3):          # a change adds a single bulk UPDATE
            self.assertEqual(recalculate_vendor_ratings(), 1)

    def test_nightly_task_is_scheduled_at_midnight_and_runs(self):
        from django.conf import settings

        entry = settings.CELERY_BEAT_SCHEDULE["recalculate-vendor-ratings-midnight"]
        self.assertEqual(entry["task"], "vendors.tasks.recalculate_vendor_ratings")
        self.assertEqual((entry["schedule"].hour, entry["schedule"].minute), ({0}, {0}))
        review(self.pa, 5)
        self.assertIn("Updated ratings for", recalculate_vendor_ratings_task())
        self.a.refresh_from_db()
        self.assertEqual(self.a.rating_count, 1)


class AdminRatingTests(TestCase):
    def setUp(self):
        self.vendor = make_vendor(slug="admin-rate")
        self.product = make_product(self.vendor)
        self.root = User.objects.create_superuser("rootrate", "rootrate@example.com", PW)
        self.client.login(username="rootrate", password=PW)

    def _post(self, **data):
        return self.client.post(reverse("dashboard:vendor-action", args=[self.vendor.pk]), data, follow=True)

    def test_admin_sets_the_starting_rating_and_it_shows_at_once(self):
        r = self._post(action="set_rating", initial_rating="4.6")
        self.vendor.refresh_from_db()
        self.assertEqual((self.vendor.initial_rating, self.vendor.rating), (D("4.60"), D("4.60")))
        self.assertContains(r, "4.60")
        self.assertTrue(AuditLog.objects.filter(action="vendor.rating_set").exists())

    def test_admin_changes_it_later_and_reviews_keep_counting(self):
        review(self.product, 5)
        self._post(action="set_rating", initial_rating="3")
        self.vendor.refresh_from_db()
        self.assertEqual(self.vendor.rating, D("3.33"))          # (3*5 + 5) / 6
        self._post(action="set_rating", initial_rating="")        # cleared: plain average of real reviews
        self.vendor.refresh_from_db()
        self.assertEqual((self.vendor.initial_rating, self.vendor.rating), (None, D("5.00")))

    def test_out_of_range_or_junk_values_are_rejected(self):
        for bad in ("5.1", "-1", "abc"):
            self._post(action="set_rating", initial_rating=bad)
            self.vendor.refresh_from_db()
            self.assertIsNone(self.vendor.initial_rating)
        with self.assertRaises(VendorError):
            set_initial_rating(vendor=self.vendor, value="7", actor=self.root)

    def test_only_the_super_admin_can_set_it(self):
        staff = User.objects.create_user("staffrate", "staffrate@example.com", PW, is_staff=True)
        self.client.logout()
        self.client.login(username="staffrate", password=PW)
        self._post(action="set_rating", initial_rating="5")
        self.vendor.refresh_from_db()
        self.assertIsNone(self.vendor.initial_rating)
        self.assertIsNotNone(staff)

    def test_rating_is_shown_to_customers(self):
        self._post(action="set_rating", initial_rating="4.5")
        self.assertContains(self.client.get(reverse("vendors:stores")), "4.5")
        self.assertContains(self.client.get(self.vendor.get_absolute_url()), "an-rating")
        self.assertContains(self.client.get(reverse("catalog:pdp", kwargs={"slug": self.product.slug})), "an-rating")

    def test_stores_without_a_rating_show_none(self):
        self.assertNotContains(self.client.get(reverse("vendors:stores")), "an-rating")
