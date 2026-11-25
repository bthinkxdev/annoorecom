"""Regression tests for the authentication hardening: account takeover, OTP strength and abuse, lockouts."""

from __future__ import annotations

import re
import time
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core import mail
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import NoReverseMatch, reverse

from accounts import forms as account_forms
from accounts.exceptions import GoogleAuthError, OTPVerificationError
from accounts.models import EmailOTPRequest, OTPPurpose
from accounts.services import (
    _hash_otp,
    authenticate_google,
    login_or_create_customer_by_email,
    register_customer_email,
    request_email_otp,
    verify_email_otp,
)
from marketing.models import NewsletterSubscriber
from vendors.testing import make_vendor

User = get_user_model()
PW = "Str0ng-Passw0rd-2026"
VICTIM = "victim@mail-example.test"


def sent_code() -> str:
    """The 6-digit code in the most recent email."""
    return re.search(r"\b(\d{6})\b", mail.outbox[-1].body).group(1)


def solve_captcha(client: Client) -> None:
    """Pretend the visitor loaded and solved the customer-login CAPTCHA a while ago."""
    session = client.session
    session["image_captcha_customer_login"] = "ABC234"
    session["image_captcha_issued_at_customer_login"] = time.time() - 30
    session.save()


def request_login_code(client: Client, email: str, **extra):
    solve_captcha(client)
    return client.post(reverse("accounts:login-email-otp"), {"email": email, "image_captcha": "ABC234", **extra})


class SecurityTestCase(TestCase):
    def setUp(self):
        cache.clear()
        patcher = mock.patch.object(account_forms, "_domain_resolves", return_value=True)   # offline-safe
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(cache.clear)


class RegistrationTakeoverTests(SecurityTestCase):
    def test_register_post_cannot_take_over_an_account_without_a_password(self):
        victim = User.objects.create(username=VICTIM, email=VICTIM)
        victim.set_unusable_password()
        victim.save()
        response = self.client.post(reverse("accounts:register"), {"email": VICTIM, "password": "attacker-pass-1", "name": "Mallory"})
        self.assertEqual(response.status_code, 302)
        self.assertNotIn("_auth_user_id", self.client.session)
        victim.refresh_from_db()
        self.assertFalse(victim.has_usable_password())
        self.assertFalse(victim.check_password("attacker-pass-1"))

    def test_staff_created_without_password_cannot_be_taken_over(self):
        staff = User.objects.create(username="newstaff", email="newstaff@mail-example.test", is_staff=True)
        staff.set_unusable_password()
        staff.save()
        self.client.post(reverse("accounts:register"), {"email": staff.email, "password": "attacker-pass-1", "name": "X"})
        staff.refresh_from_db()
        self.assertFalse(staff.has_usable_password())
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_service_never_modifies_an_existing_user(self):
        victim = User.objects.create(username=VICTIM, email=VICTIM)
        victim.set_unusable_password()
        victim.save()
        with self.assertRaises(ValueError):
            register_customer_email(email=VICTIM.upper(), password="attacker-pass-1", name="Mallory")
        victim.refresh_from_db()
        self.assertFalse(victim.has_usable_password())


class OTPStrengthTests(SecurityTestCase):
    def test_code_is_six_digits_hashed_and_never_cached_in_the_clear(self):
        request_email_otp(email=VICTIM, purpose=OTPPurpose.LOGIN)
        code = sent_code()
        self.assertEqual(len(code), 6)
        row = EmailOTPRequest.objects.get(email=VICTIM)
        self.assertNotIn(code, row.otp_hash)
        self.assertEqual(row.otp_hash, _hash_otp(VICTIM, OTPPurpose.LOGIN, code))
        self.assertFalse(any(code == v for v in getattr(cache, "_cache", {}).values()))     # locmem: no raw copy kept
        self.assertIsNone(cache.get(f"accounts:raw_email_otp:{VICTIM}:{OTPPurpose.LOGIN}"))

    def test_five_wrong_guesses_void_the_code_even_for_the_right_answer(self):
        request_email_otp(email=VICTIM, purpose=OTPPurpose.LOGIN)
        code = sent_code()
        wrong = "000000" if code != "000000" else "111111"
        for _ in range(5):
            with self.assertRaises(OTPVerificationError):
                verify_email_otp(email=VICTIM, otp_code=wrong, purpose=OTPPurpose.LOGIN, ip="198.51.100.1")
        with self.assertRaises(OTPVerificationError):
            verify_email_otp(email=VICTIM, otp_code=code, purpose=OTPPurpose.LOGIN, ip="198.51.100.1")
        self.assertTrue(EmailOTPRequest.objects.get(email=VICTIM).is_used)

    def test_attempts_are_charged_before_comparison(self):
        request_email_otp(email=VICTIM, purpose=OTPPurpose.LOGIN)
        code = sent_code()
        verify_email_otp(email=VICTIM, otp_code=code, purpose=OTPPurpose.LOGIN)
        self.assertEqual(EmailOTPRequest.objects.get(email=VICTIM).attempt_count, 1)

    def test_code_works_once_only(self):
        request_email_otp(email=VICTIM, purpose=OTPPurpose.LOGIN)
        code = sent_code()
        verify_email_otp(email=VICTIM, otp_code=code, purpose=OTPPurpose.LOGIN)
        with self.assertRaises(OTPVerificationError):
            verify_email_otp(email=VICTIM, otp_code=code, purpose=OTPPurpose.LOGIN)

    def test_concurrent_claim_cannot_succeed_twice(self):
        """Two requests that both passed the comparison: only the conditional UPDATE winner may consume the code."""
        request_email_otp(email=VICTIM, purpose=OTPPurpose.LOGIN)
        code = sent_code()
        row = EmailOTPRequest.objects.get(email=VICTIM)
        real_filter = EmailOTPRequest.objects.filter

        def racing_filter(*args, **kwargs):
            if kwargs.get("is_used") is False and "attempt_count__lt" not in kwargs and "expires_at__gt" not in kwargs:
                real_filter(pk=row.pk).update(is_used=True)         # a competing request consumed it first
            return real_filter(*args, **kwargs)

        with mock.patch.object(EmailOTPRequest.objects, "filter", side_effect=racing_filter):
            with self.assertRaises(OTPVerificationError):
                verify_email_otp(email=VICTIM, otp_code=code, purpose=OTPPurpose.LOGIN)

    def test_code_for_one_purpose_does_not_verify_for_another(self):
        request_email_otp(email=VICTIM, purpose=OTPPurpose.LOGIN)     # creates a user-less login code
        User.objects.create(username="resetme", email="resetme@mail-example.test")
        request_email_otp(email="resetme@mail-example.test", purpose=OTPPurpose.PASSWORD_RESET)
        reset_code = sent_code()
        with self.assertRaises(OTPVerificationError):
            verify_email_otp(email="resetme@mail-example.test", otp_code=reset_code, purpose=OTPPurpose.LOGIN)

    def test_unknown_purpose_is_rejected(self):
        with self.assertRaises(OTPVerificationError):
            request_email_otp(email=VICTIM, purpose="staff_login")
        with self.assertRaises(OTPVerificationError):
            verify_email_otp(email=VICTIM, otp_code="123456", purpose="staff_login")

    def test_failed_guesses_are_throttled_per_ip_across_addresses(self):
        for n in range(21):
            with self.assertRaises(OTPVerificationError):
                verify_email_otp(email=f"x{n}@mail-example.test", otp_code="123456", purpose=OTPPurpose.LOGIN, ip="203.0.113.9")
        request_email_otp(email="real@mail-example.test", purpose=OTPPurpose.LOGIN)
        with self.assertRaises(OTPVerificationError):
            verify_email_otp(email="real@mail-example.test", otp_code=sent_code(), purpose=OTPPurpose.LOGIN, ip="203.0.113.9")

    def test_code_requests_are_limited_per_address(self):
        for _ in range(3):
            request_email_otp(email=VICTIM, purpose=OTPPurpose.LOGIN)
        with self.assertRaises(Exception) as ctx:
            request_email_otp(email=VICTIM, purpose=OTPPurpose.LOGIN)
        self.assertEqual(ctx.exception.__class__.__name__, "OTPRateLimitError")
        self.assertEqual(len(mail.outbox), 3)

    def test_code_is_not_written_to_the_log(self):
        with self.assertLogs("notifications.services", "INFO") as logs:
            request_email_otp(email=VICTIM, purpose=OTPPurpose.LOGIN)
        self.assertNotIn(sent_code(), "\n".join(logs.output))


class StaffCannotUseTheCustomerOTPFlowTests(SecurityTestCase):
    def inject_code(self, email, purpose=OTPPurpose.LOGIN, code="123456"):
        from datetime import timedelta

        from django.utils import timezone

        EmailOTPRequest.objects.create(email=email, otp_hash=_hash_otp(email, purpose, code), purpose=purpose,
                                       expires_at=timezone.now() + timedelta(minutes=5))

    def verify(self, email, code="123456"):
        return self.client.post(reverse("accounts:verify-email-otp"), {"email": email, "otp_code": code})

    def test_staff_account_gets_no_code_and_cannot_log_in_with_one(self):
        staff = User.objects.create_user("boss", "boss@mail-example.test", PW, is_staff=True)
        response = request_login_code(self.client, staff.email)
        self.assertEqual(response.status_code, 302)          # same response as for anyone else
        self.assertEqual(len(mail.outbox), 0)
        self.inject_code(staff.email)                         # even with a valid code in the table
        response = self.verify(staff.email)
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_dashboard_role_member_and_superuser_are_refused(self):
        group, _ = Group.objects.get_or_create(name="SuperAdmin")
        member = User.objects.create_user("member", "member@mail-example.test", PW)
        member.groups.add(group)
        root = User.objects.create_superuser("root", "root@mail-example.test", PW)
        for user in (member, root):
            self.inject_code(user.email)
            self.assertEqual(self.verify(user.email).status_code, 400)
            self.assertNotIn("_auth_user_id", self.client.session)

    def test_vendor_account_is_refused(self):
        vendor = make_vendor(slug="otp-v")
        self.inject_code(vendor.email)
        self.assertEqual(self.verify(vendor.email).status_code, 400)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_service_refuses_privileged_users_for_login_only(self):
        staff = User.objects.create_user("boss2", "boss2@mail-example.test", PW, is_staff=True)
        with self.assertRaises(Exception) as ctx:
            login_or_create_customer_by_email(email=staff.email, for_login=True)
        self.assertEqual(ctx.exception.__class__.__name__, "PrivilegedAccountError")

    def test_ordinary_customer_still_signs_in_and_is_created_on_first_use(self):
        request_login_code(self.client, "shopper@mail-example.test")
        response = self.verify("shopper@mail-example.test", sent_code())
        self.assertRedirects(response, reverse("accounts:dashboard"), fetch_redirect_response=False)
        self.assertIn("_auth_user_id", self.client.session)

    def test_reset_code_cannot_be_used_to_sign_in(self):
        User.objects.create_user("cust", "cust@mail-example.test", PW)
        self.client.get(reverse("accounts:forgot-password"))
        solve_captcha(self.client)
        self.client.post(reverse("accounts:forgot-password"), {"step": "1", "email": "cust@mail-example.test", "image_captcha": "ABC234"})
        code = sent_code()
        response = self.client.post(reverse("accounts:verify-email-otp") + "?purpose=password_reset",
                                    {"email": "cust@mail-example.test", "otp_code": code, "purpose": "password_reset"})
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("_auth_user_id", self.client.session)


class PasswordResetTests(SecurityTestCase):
    def start(self, email):
        solve_captcha(self.client)
        return self.client.post(reverse("accounts:forgot-password"), {"step": "1", "email": email, "image_captcha": "ABC234"})

    def finish(self, email, code, password):
        return self.client.post(reverse("accounts:forgot-password"), {
            "step": "2", "email": email, "otp_code": code, "new_password": password, "confirm_password": password})

    def test_unknown_staff_and_real_addresses_get_the_same_response(self):
        User.objects.create_user("real", "real@mail-example.test", PW)
        User.objects.create_user("boss", "boss@mail-example.test", PW, is_staff=True)
        pages = []
        for email in ("real@mail-example.test", "boss@mail-example.test", "nobody@mail-example.test"):
            cache.clear()
            response = self.start(email)
            self.assertEqual(response.status_code, 200)
            pages.append(re.sub(r"csrfmiddlewaretoken\" value=\"[^\"]+|csrf-token\" content=\"[^\"]+|[\w.]+@mail-example\.test|\d{10,}", "", response.content.decode()))
        self.assertEqual(len(set(pages)), 1)
        self.assertEqual(len(mail.outbox), 1)                   # only the real customer got a code
        self.assertEqual(mail.outbox[0].to, ["real@mail-example.test"])

    def test_staff_cannot_reset_their_password_here(self):
        staff = User.objects.create_user("boss", "boss@mail-example.test", PW, is_staff=True)
        from datetime import timedelta

        from django.utils import timezone

        EmailOTPRequest.objects.create(email=staff.email, otp_hash=_hash_otp(staff.email, OTPPurpose.PASSWORD_RESET, "123456"),
                                       purpose=OTPPurpose.PASSWORD_RESET, expires_at=timezone.now() + timedelta(minutes=5))
        response = self.finish(staff.email, "123456", "Brand-New-Passw0rd-77")
        self.assertEqual(response.status_code, 400)
        staff.refresh_from_db()
        self.assertTrue(staff.check_password(PW))

    def test_password_validators_apply(self):
        User.objects.create_user("real", "real@mail-example.test", PW)
        self.start("real@mail-example.test")
        response = self.finish("real@mail-example.test", sent_code(), "password1")
        self.assertEqual(response.status_code, 400)
        self.assertTrue(User.objects.get(email="real@mail-example.test").check_password(PW))
        self.assertTrue(EmailOTPRequest.objects.get(email="real@mail-example.test").attempt_count == 0)   # code not burned

    def test_successful_reset_rotates_the_session(self):
        user = User.objects.create_user("real", "real@mail-example.test", PW)
        self.client.get(reverse("accounts:forgot-password"))
        before = self.client.session.session_key
        self.start(user.email)
        response = self.finish(user.email, sent_code(), "Brand-New-Passw0rd-77")
        self.assertRedirects(response, reverse("accounts:dashboard"), fetch_redirect_response=False)
        user.refresh_from_db()
        self.assertTrue(user.check_password("Brand-New-Passw0rd-77"))
        self.assertNotEqual(self.client.session.session_key, before)
        self.assertIn("_auth_user_id", self.client.session)

    def test_reset_request_needs_the_captcha(self):
        User.objects.create_user("real", "real@mail-example.test", PW)
        response = self.client.post(reverse("accounts:forgot-password"), {"step": "1", "email": "real@mail-example.test"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(len(mail.outbox), 0)


class OTPRequestAbuseTests(SecurityTestCase):
    def test_resend_without_a_captcha_passed_request_sends_nothing(self):
        response = self.client.post(reverse("accounts:resend-email-otp"), {"email": "victim@mail-example.test"},
                                    HTTP_ACCEPT="application/json")
        self.assertEqual(response.status_code, 429)
        self.assertEqual(len(mail.outbox), 0)

    def test_resend_only_mails_the_address_that_passed_the_captcha(self):
        request_login_code(self.client, "me@mail-example.test")
        self.assertEqual(len(mail.outbox), 1)
        session = self.client.session
        session["email_otp_resend"]["ts"] = time.time() - 60
        session.save()
        response = self.client.post(reverse("accounts:resend-email-otp"), {"email": "someone-else@mail-example.test"},
                                    HTTP_ACCEPT="application/json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual([m.to for m in mail.outbox], [["me@mail-example.test"], ["me@mail-example.test"]])

    def test_resend_is_spaced_out(self):
        request_login_code(self.client, "me@mail-example.test")
        response = self.client.post(reverse("accounts:resend-email-otp"), {}, HTTP_ACCEPT="application/json")
        self.assertEqual(response.status_code, 429)
        self.assertEqual(len(mail.outbox), 1)

    def test_code_request_needs_the_captcha(self):
        response = self.client.post(reverse("accounts:login-email-otp"), {"email": "me@mail-example.test"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(len(mail.outbox), 0)

    def test_code_requests_are_throttled_per_ip(self):
        codes = []
        for n in range(17):
            codes.append(request_login_code(self.client, f"user{n}@mail-example.test").status_code)
        self.assertEqual(codes[-1], 429)

    def test_enumeration_free_reset_form_has_no_account_message(self):
        response = self.client.post(reverse("accounts:forgot-password"), {"step": "1", "email": "nobody@mail-example.test"})
        self.assertNotContains(response, "No account is registered", status_code=400)


class DomainLookupTests(TestCase):
    """The real DNS helper, never touching the network."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def test_definite_unknown_host_rejects_once_and_is_cached(self):
        import socket

        with mock.patch("accounts.forms.socket.getaddrinfo", side_effect=socket.gaierror) as lookup:
            self.assertFalse(account_forms._domain_resolves("nonexistent-domain.test"))
            self.assertFalse(account_forms._domain_resolves("nonexistent-domain.test"))
        self.assertEqual(lookup.call_count, 1)

    def test_slow_resolver_does_not_block_and_does_not_reject(self):
        with mock.patch.object(account_forms, "DNS_TIMEOUT_SECONDS", 0.1), mock.patch(
            "accounts.forms.socket.getaddrinfo", side_effect=lambda *a, **k: time.sleep(1)
        ) as lookup:
            started = time.monotonic()
            self.assertTrue(account_forms._domain_resolves("slow.test"))
            self.assertLess(time.monotonic() - started, 0.8)
            self.assertTrue(account_forms._domain_resolves("slow.test"))     # remembered: no second lookup / thread
        self.assertEqual(lookup.call_count, 1)

    def test_resolving_host_is_accepted(self):
        with mock.patch("accounts.forms.socket.getaddrinfo", return_value=[("x",)]):
            self.assertTrue(account_forms._domain_resolves("gmail.com"))


class OpenRedirectTests(SecurityTestCase):
    def test_signed_in_user_is_not_bounced_to_a_foreign_next(self):
        user = User.objects.create_user("cust", "cust@mail-example.test", PW)
        self.client.force_login(user)
        for name in ("accounts:login-email-otp", "accounts:verify-email-otp"):
            response = self.client.get(reverse(name) + "?next=https://evil.example/phish")
            self.assertRedirects(response, reverse("accounts:dashboard"), fetch_redirect_response=False)
            response = self.client.get(reverse(name) + "?next=//evil.example/phish")
            self.assertEqual(response["Location"], reverse("accounts:dashboard"))

    def test_same_site_next_is_still_honoured(self):
        user = User.objects.create_user("cust", "cust@mail-example.test", PW)
        self.client.force_login(user)
        response = self.client.get(reverse("accounts:login-email-otp") + "?next=/cart/")
        self.assertEqual(response["Location"], "/cart/")

    def test_foreign_next_is_dropped_during_sign_in(self):
        request_login_code(self.client, "shopper@mail-example.test", next="https://evil.example/")
        response = self.client.post(reverse("accounts:verify-email-otp"), {
            "email": "shopper@mail-example.test", "otp_code": sent_code(), "next": "https://evil.example/"})
        self.assertEqual(response["Location"], reverse("accounts:dashboard"))


class RemovedGuestCheckoutTests(SecurityTestCase):
    def test_endpoint_and_helpers_are_gone(self):
        with self.assertRaises(NoReverseMatch):
            reverse("accounts:guest-checkout")
        self.assertEqual(self.client.post("/accounts/guest-checkout/", {"cart_id": "x"}).status_code, 404)
        import accounts.services as services

        self.assertFalse(hasattr(services, "create_guest_checkout_token"))


@override_settings(GOOGLE_CLIENT_ID="test-client")
class GoogleLoginTests(SecurityTestCase):
    def claims(self, **overrides):
        return {"email": "g@mail-example.test", "email_verified": True, "given_name": "G", "family_name": "User", **overrides}

    def run_auth(self, claims):
        with mock.patch("google.oauth2.id_token.verify_oauth2_token", return_value=claims):
            return authenticate_google(google_id_token="tok")

    def test_unverified_google_email_is_rejected(self):
        for flag in (False, None, "true"):
            with self.assertRaises(GoogleAuthError):
                self.run_auth(self.claims(email_verified=flag))
        self.assertFalse(User.objects.filter(email="g@mail-example.test").exists())

    def test_staff_and_vendor_accounts_cannot_be_entered_through_google(self):
        User.objects.create_user("g@mail-example.test", "g@mail-example.test", PW, is_staff=True)
        with self.assertRaises(GoogleAuthError):
            self.run_auth(self.claims())
        vendor = make_vendor(slug="goog-v")
        with self.assertRaises(GoogleAuthError):
            self.run_auth(self.claims(email=vendor.email))

    def test_verified_new_customer_is_created(self):
        profile = self.run_auth(self.claims())
        self.assertFalse(profile.user.has_usable_password())

    @override_settings(GOOGLE_CLIENT_ID="")
    def test_unconfigured_google_fails_closed(self):
        with self.assertRaises(GoogleAuthError):
            self.run_auth(self.claims())


class LogoutTests(SecurityTestCase):
    def test_get_does_not_log_out_and_post_requires_csrf(self):
        user = User.objects.create_user("cust", "cust@mail-example.test", PW)
        self.client.force_login(user)
        self.assertEqual(self.client.get(reverse("accounts:logout")).status_code, 405)
        self.assertIn("_auth_user_id", self.client.session)
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(user)
        self.assertEqual(strict.post(reverse("accounts:logout")).status_code, 403)
        self.assertIn("_auth_user_id", strict.session)
        self.client.post(reverse("accounts:logout"))
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_dashboard_logout_is_post_only(self):
        staff = User.objects.create_superuser("root", "root@mail-example.test", PW)
        self.client.force_login(staff)
        self.assertEqual(self.client.get(reverse("dashboard:logout")).status_code, 405)
        self.assertIn("_auth_user_id", self.client.session)
        self.client.post(reverse("dashboard:logout"))
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_logout_controls_are_post_forms(self):
        user = User.objects.create_user("cust", "cust@mail-example.test", PW)
        self.client.force_login(user)
        html = self.client.get(reverse("accounts:settings")).content.decode()
        self.assertNotRegex(html, r'<a[^>]+href="%s"' % re.escape(reverse("accounts:logout")))
        self.assertRegex(html, r'<form method="post" action="%s"' % re.escape(reverse("accounts:logout")))


class LoginLockoutTests(SecurityTestCase):
    def test_dashboard_login_locks_the_account_after_five_failures(self):
        User.objects.create_superuser("root", "root@mail-example.test", PW)
        url = reverse("dashboard:login")
        for _ in range(5):
            self.assertEqual(self.client.post(url, {"email": "root@mail-example.test", "password": "wrong"}).status_code, 200)
        locked = self.client.post(url, {"email": "root@mail-example.test", "password": PW})
        self.assertEqual(locked.status_code, 429)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_dashboard_failures_are_counted_for_unknown_accounts_too_with_generic_message(self):
        url = reverse("dashboard:login")
        known = User.objects.create_superuser("root", "root@mail-example.test", PW)
        a = self.client.post(url, {"email": known.email, "password": "wrong"})
        b = self.client.post(url, {"email": "ghost@mail-example.test", "password": "wrong"})
        self.assertContains(a, "Invalid credentials")
        self.assertContains(b, "Invalid credentials")

    def test_dashboard_login_locks_the_ip_across_many_accounts(self):
        url = reverse("dashboard:login")
        for n in range(20):
            self.client.post(url, {"email": f"user{n}@mail-example.test", "password": "wrong"})
        User.objects.create_superuser("root", "root@mail-example.test", PW)
        self.assertEqual(self.client.post(url, {"email": "root@mail-example.test", "password": PW}).status_code, 429)

    def test_a_success_clears_the_account_counter(self):
        User.objects.create_superuser("root", "root@mail-example.test", PW)
        url = reverse("dashboard:login")
        for _ in range(4):
            self.client.post(url, {"email": "root@mail-example.test", "password": "wrong"})
        self.assertEqual(self.client.post(url, {"email": "root@mail-example.test", "password": PW}).status_code, 302)
        self.client.post(reverse("dashboard:logout"))
        for _ in range(4):
            self.client.post(url, {"email": "root@mail-example.test", "password": "wrong"})
        self.assertEqual(self.client.post(url, {"email": "root@mail-example.test", "password": PW}).status_code, 302)

    def test_django_admin_login_is_locked_too(self):
        User.objects.create_superuser("root", "root@mail-example.test", PW)
        url = reverse("admin:login")
        for _ in range(5):
            self.client.post(url, {"username": "root", "password": "wrong", "next": "/admin/"})
        response = self.client.post(url, {"username": "root", "password": PW, "next": "/admin/"})
        self.assertEqual(response.status_code, 429)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_django_admin_login_still_works(self):
        User.objects.create_superuser("root", "root@mail-example.test", PW)
        response = self.client.post(reverse("admin:login"), {"username": "root", "password": PW, "next": "/admin/"})
        self.assertEqual(response.status_code, 302)

    def test_vendor_login_locks_after_five_failures(self):
        vendor = make_vendor(slug="lock-v")
        url = reverse("vendors:login")
        for _ in range(5):
            self.assertEqual(self.client.post(url, {"identifier": vendor.email, "password": "wrong"}).status_code, 200)
        locked = self.client.post(url, {"identifier": vendor.email, "password": "Pass-12345-xyz"})
        self.assertEqual(locked.status_code, 429)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_vendor_unknown_and_wrong_password_look_the_same(self):
        vendor = make_vendor(slug="same-v")
        url = reverse("vendors:login")
        a = self.client.post(url, {"identifier": vendor.email, "password": "wrong"})
        b = self.client.post(url, {"identifier": "ghost@mail-example.test", "password": "wrong"})
        self.assertContains(a, "Incorrect email/mobile or password")
        self.assertContains(b, "Incorrect email/mobile or password")


class OnboardingThrottleTests(SecurityTestCase):
    def test_resend_verification_is_limited(self):
        url = reverse("vendors:resend-verification")
        statuses = [self.client.post(url, {"email": "v@mail-example.test"}).status_code for _ in range(7)]
        self.assertEqual(statuses[:5], [302] * 5)
        self.assertEqual(statuses[-1], 429)

    def test_vendor_password_reset_is_limited_and_always_the_same_answer(self):
        url = reverse("vendors:password-reset")
        make_vendor(slug="reset-v", email="reset-v@mail-example.test")
        first = self.client.post(url, {"email": "reset-v@mail-example.test"})
        second = self.client.post(url, {"email": "ghost@mail-example.test"})
        self.assertEqual(first["Location"], second["Location"])
        for _ in range(10):
            last = self.client.post(url, {"email": "spam@mail-example.test"})
        self.assertEqual(last.status_code, 429)

    def test_vendor_registration_is_limited_per_ip(self):
        url = reverse("vendors:register")
        last = None
        for _ in range(22):
            last = self.client.post(url, {})
        self.assertEqual(last.status_code, 429)


class NewsletterTests(SecurityTestCase):
    def test_same_answer_for_new_and_existing_address_and_no_email_is_sent(self):
        NewsletterSubscriber.objects.create(email="old@mail-example.test")
        url = reverse("marketing:newsletter-subscribe")
        a = self.client.post(url, {"email": "old@mail-example.test"}, HTTP_ACCEPT="application/json")
        b = self.client.post(url, {"email": "new@mail-example.test"}, HTTP_ACCEPT="application/json")
        self.assertEqual(a.json(), b.json())
        self.assertEqual(len(mail.outbox), 0)

    def test_is_throttled(self):
        url = reverse("marketing:newsletter-subscribe")
        last = None
        for n in range(12):
            last = self.client.post(url, {"email": f"n{n}@mail-example.test"}, HTTP_ACCEPT="application/json")
        self.assertEqual(last.status_code, 429)

    def test_foreign_referer_is_not_redirected_to(self):
        response = self.client.post(reverse("marketing:newsletter-subscribe"), {"email": "n@mail-example.test"},
                                    HTTP_REFERER="https://evil.example/page", HTTP_ACCEPT="text/html")
        self.assertEqual(response["Location"], "/#newsletter")


class LockoutCannotBeUsedToLockTheOwnerOutTests(TestCase):
    """One hostile machine failing on purpose must not lock a victim out of their own account."""

    def setUp(self):
        from django.core.cache import cache

        cache.clear()

    def test_failures_from_one_ip_only_lock_that_ip_out_of_that_account(self):
        from django.test import RequestFactory

        from accounts import login_guard

        rf = RequestFactory()
        attacker = rf.post("/", REMOTE_ADDR="203.0.113.9")
        owner = rf.post("/", REMOTE_ADDR="198.51.100.20")
        for _ in range(login_guard.PAIR_LIMIT):
            login_guard.record_failure(attacker, "vendor", "owner@example.com")
        self.assertTrue(login_guard.is_locked(attacker, "vendor", "owner@example.com"))
        self.assertFalse(login_guard.is_locked(owner, "vendor", "owner@example.com"))   # the real owner can still sign in

    def test_a_sustained_distributed_attack_still_slows_the_account(self):
        from django.test import RequestFactory

        from accounts import login_guard

        rf = RequestFactory()
        for i in range(login_guard.ACCOUNT_LIMIT):
            login_guard.record_failure(rf.post("/", REMOTE_ADDR=f"192.0.2.{i % 250}"), "vendor", "target@example.com")
        self.assertTrue(login_guard.is_locked(rf.post("/", REMOTE_ADDR="198.51.100.77"), "vendor", "target@example.com"))
