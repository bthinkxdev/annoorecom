"""Trusted client-IP detection and the atomic throttle."""

from __future__ import annotations

from django.core.cache import cache
from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings

from core.net import client_ip
from core.throttle import blocked, hit, reset, throttle


class ClientIpTests(SimpleTestCase):
    def req(self, **meta):
        return RequestFactory().get("/", **meta)

    @override_settings(TRUSTED_PROXY_COUNT=0)
    def test_without_a_proxy_the_header_is_ignored_so_it_cannot_be_spoofed(self):
        self.assertEqual(client_ip(self.req(REMOTE_ADDR="1.1.1.1", HTTP_X_FORWARDED_FOR="9.9.9.9")), "1.1.1.1")

    @override_settings(TRUSTED_PROXY_COUNT=1)
    def test_behind_one_proxy_the_last_entry_is_the_client_and_a_spoofed_prefix_is_ignored(self):
        request = self.req(REMOTE_ADDR="10.0.0.1", HTTP_X_FORWARDED_FOR="6.6.6.6, 203.0.113.7")
        self.assertEqual(client_ip(request), "203.0.113.7")

    @override_settings(TRUSTED_PROXY_COUNT=2)
    def test_two_proxies_take_the_second_from_the_right(self):
        request = self.req(REMOTE_ADDR="10.0.0.1", HTTP_X_FORWARDED_FOR="6.6.6.6, 203.0.113.7, 172.16.0.5")
        self.assertEqual(client_ip(request), "203.0.113.7")

    @override_settings(TRUSTED_PROXY_COUNT=1, CLIENT_IP_HEADER="CF-Connecting-IP")
    def test_an_edge_header_wins_only_when_configured(self):
        request = self.req(REMOTE_ADDR="10.0.0.1", HTTP_CF_CONNECTING_IP="198.51.100.4", HTTP_X_FORWARDED_FOR="1.2.3.4")
        self.assertEqual(client_ip(request), "198.51.100.4")

    @override_settings(TRUSTED_PROXY_COUNT=1)
    def test_missing_forwarded_header_falls_back_to_the_socket_address(self):
        self.assertEqual(client_ip(self.req(REMOTE_ADDR="10.0.0.1")), "10.0.0.1")


class ThrottleTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_hit_blocks_after_the_limit_and_reset_clears_it(self):
        results = [hit("t", "a@example.com", limit=3, window=60) for _ in range(5)]
        self.assertEqual(results, [False, False, False, True, True])
        self.assertTrue(blocked("t", "a@example.com", limit=3, window=60))
        reset("t", "a@example.com", window=60)
        self.assertFalse(blocked("t", "a@example.com", limit=3, window=60))

    def test_subjects_are_independent(self):
        for _ in range(4):
            hit("t", "one", limit=3, window=60)
        self.assertFalse(hit("t", "two", limit=3, window=60))

    def test_decorator_limits_per_ip_and_per_subject_and_only_counts_posts(self):
        @throttle("view", limit=2, window=60, subject=lambda r: r.POST.get("email", ""))
        def view(request):
            return HttpResponse("ok")

        rf = RequestFactory()
        for _ in range(5):
            self.assertEqual(view(rf.get("/")).status_code, 200)             # GETs are free
        codes = [view(rf.post("/", {"email": "x@example.com"}, REMOTE_ADDR=f"7.7.7.{i}")).status_code for i in range(4)]
        self.assertEqual(codes, [200, 200, 429, 429])                        # different IPs, same account: still limited
        self.assertEqual(view(rf.post("/", {"email": "y@example.com"}, REMOTE_ADDR="7.7.7.1")).status_code, 200)
        over = view(rf.post("/", {"email": "z@example.com"}, REMOTE_ADDR="7.7.7.1"))
        self.assertEqual(over.status_code, 429)                               # same IP, third attempt: the IP bucket is used up
        self.assertIn("Retry-After", over)
