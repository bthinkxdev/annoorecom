"""Customer notification centre: owner-only access, mark read, unread count."""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from notifications.models import Notification
from notifications.selectors import get_unread_notification_count
from notifications.services import create_notification

User = get_user_model()


class NotificationCentreTests(TestCase):
    def setUp(self):
        self.alice = User.objects.create_user("alice-n", "alice-n@example.com", "pw-12345-xyz")
        self.bob = User.objects.create_user("bob-n", "bob-n@example.com", "pw-12345-xyz")
        self.alice_note = create_notification(user=self.alice, title="Alice order shipped", body="On its way")
        self.bob_note = create_notification(user=self.bob, title="Bob private update")
        self.client.force_login(self.alice)

    def test_list_shows_only_own_notifications(self):
        response = self.client.get(reverse("notifications:list"))
        self.assertContains(response, "Alice order shipped")
        self.assertNotContains(response, "Bob private update")

    def test_mark_one_read(self):
        response = self.client.post(reverse("notifications:mark-read", kwargs={"notification_id": self.alice_note.pk}))
        self.assertRedirects(response, reverse("notifications:list"))
        self.alice_note.refresh_from_db()
        self.assertTrue(self.alice_note.is_read)

    def test_cannot_mark_another_users_notification(self):
        response = self.client.post(reverse("notifications:mark-read", kwargs={"notification_id": self.bob_note.pk}))
        self.assertEqual(response.status_code, 404)
        self.bob_note.refresh_from_db()
        self.assertFalse(self.bob_note.is_read)

    def test_mark_all_only_touches_own(self):
        create_notification(user=self.alice, title="Second")
        self.client.post(reverse("notifications:mark-all-read"))
        self.assertEqual(get_unread_notification_count(user=self.alice), 0)
        self.assertEqual(get_unread_notification_count(user=self.bob), 1)

    def test_mark_read_requires_post(self):
        response = self.client.get(reverse("notifications:mark-read", kwargs={"notification_id": self.alice_note.pk}))
        self.assertEqual(response.status_code, 405)
        self.alice_note.refresh_from_db()
        self.assertFalse(self.alice_note.is_read)

    def test_mark_read_enforces_csrf(self):
        from django.test import Client

        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.alice)
        response = strict.post(reverse("notifications:mark-read", kwargs={"notification_id": self.alice_note.pk}))
        self.assertEqual(response.status_code, 403)

    def test_anonymous_redirected_to_login(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse("notifications:list")).status_code, 302)
        self.assertEqual(self.client.post(reverse("notifications:mark-all-read")).status_code, 302)
        self.alice_note.refresh_from_db()
        self.assertFalse(self.alice_note.is_read)

    def test_unread_badge_in_account_shell(self):
        response = self.client.get(reverse("notifications:list"))
        self.assertContains(response, 'class="an-acct-nav__badge"')
        Notification.objects.filter(user=self.alice).update(is_read=True)
        response = self.client.get(reverse("notifications:list"))
        self.assertNotContains(response, 'class="an-acct-nav__badge"')
