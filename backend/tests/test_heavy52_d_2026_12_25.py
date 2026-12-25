"""Kepoli heavy52 Track D security proof (25 Dec 2026).

Fresh lanes: (1) AbsoluteSessionLifetimeMiddleware claimed to cover
customer sessions but only checked the staff ``request.user`` -- a
customer_id session never stamped and never hit the absolute cap;
(2) the guarded private-media handler prefix-checked the raw path,
so dot-segment / double-slash / case / percent / trailing-dot
spellings of uploads/private/... bypassed it while the static
serve resolved them to the KYC/proof file; (3) throttle ident
fallbacks consulted DRF get_ident (leftmost X-Forwarded-For) when
the trusted IP was empty, and several per-user throttles fell back
to get_ident directly -- rotating XFF minted fresh buckets;
(4) get_request_ip / middleware _client_ip returned any XFF string
verbatim (garbage/long/port/zone spellings) as the client IP,
poisoning audit rows and throttle buckets; (5) a suspended
customer kept the order-status socket (HTTP auth denies suspended,
socket ownership only matched the id). Pre-hijack session-epoch:
design carried, not faked. Wallet OFF; no money lane.
"""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory, SimpleTestCase, override_settings


class _FakeSession(dict):
    flushed = False

    def flush(self):
        self.flushed = True
        self.clear()


def _run_absolute(session, user=None):
    from config.middleware import AbsoluteSessionLifetimeMiddleware

    req = RequestFactory().get("/")
    req.session = session
    req.user = user if user is not None else AnonymousUser()
    seen = {}

    def _next(r):
        seen["flushed"] = getattr(r.session, "flushed", False)
        seen["session"] = dict(r.session)
        seen["auth"] = bool(getattr(r.user, "is_authenticated", False))
        return MagicMock(status_code=200)

    AbsoluteSessionLifetimeMiddleware(_next)(req)
    return seen


class AbsoluteCustomerSessionTests(SimpleTestCase):
    def test_customer_session_stamps_and_flushes(self):
        now = datetime.now(timezone.utc)
        old = (now - timedelta(days=40)).isoformat()
        young = (now - timedelta(days=1)).isoformat()
        future = (now + timedelta(days=2)).isoformat()
        # Missing stamp on a customer session stamps now.
        seen = _run_absolute(_FakeSession({"customer_id": 7}))
        self.assertIn("_session_started_at", seen["session"])
        self.assertFalse(seen["flushed"])
        # Old / malformed / future stamps flush the customer session.
        for stamp in (old, "garbage", 12345, future):
            with self.subTest(stamp=stamp):
                seen = _run_absolute(_FakeSession(
                    {"customer_id": 7, "_session_started_at": stamp}))
                self.assertTrue(seen["flushed"])
                self.assertEqual(seen["session"], {})
        # Young customer session survives untouched.
        seen = _run_absolute(_FakeSession(
            {"customer_id": 7, "_session_started_at": young}))
        self.assertFalse(seen["flushed"])
        self.assertEqual(seen["session"]["customer_id"], 7)
        # Anonymous (no strict customer_id) stays unstamped/unflushed.
        for sess in (_FakeSession({"_session_started_at": old}),
                     _FakeSession({"customer_id": "7",
                                   "_session_started_at": old}),
                     _FakeSession({"customer_id": True})):
            seen = _run_absolute(sess)
            self.assertFalse(seen["flushed"])


class PrivateMediaPathTests(SimpleTestCase):
    def test_normalised_spellings_are_private(self):
        from accounts.private_media import is_private_media_path

        for path in (
                "uploads/private/x.jpg",
                "uploads/driver-docs/x.jpg",
                "uploads/./private/x.jpg",
                "uploads//private/x.jpg",
                "public/../uploads/private/x.jpg",
                "./uploads/private/x.jpg",
                "UPLOADS/PRIVATE/x.jpg",
                "Uploads/Private/x.jpg",
                "uploads/private",
                "uploads/driver-docs",
                "uploads/%70rivate/x.jpg",
                "%75ploads/private/x.jpg",
                "uploads/private./x.jpg",
                "uploads/private /x.jpg",
                "uploads\\private\\x.jpg",
                "/uploads/private/x.jpg",
                "uploads/%2e/private/x.jpg"):
            with self.subTest(path=path):
                self.assertTrue(is_private_media_path(path))
        for path in (
                "uploads/public/x.jpg",
                "uploads/privatex/x.jpg",
                "menu/private/x.jpg",
                "uploads/driver-docs2/x.jpg",
                "media/uploads/private/x.jpg",
                "uploads/private/../public/x.jpg",
                "", None):
            with self.subTest(path=path):
                self.assertFalse(is_private_media_path(path))


def _req(meta, user=None):
    req = RequestFactory().get("/")
    req.META.update(meta)
    req.user = user if user is not None else AnonymousUser()
    req.session = {}
    req.data = {}
    return req


class ThrottleIdentTests(SimpleTestCase):
    def test_xff_rotation_cannot_mint_buckets(self):
        from accounts.throttles import (
            LoginBurstThrottle, MFADisableThrottle, TranslateThrottle)
        from menu.throttles import AnalyticsEventThrottle, PlaceOrderThrottle
        from sales.billing_views import PublicSignupThrottle
        from sales.throttles import PublicLeadThrottle

        classes = [LoginBurstThrottle, TranslateThrottle,
                   MFADisableThrottle, AnalyticsEventThrottle,
                   PlaceOrderThrottle, PublicLeadThrottle,
                   PublicSignupThrottle]
        # Trusted count exceeds the XFF list and REMOTE_ADDR is
        # empty: get_request_ip yields nothing; the fallback must
        # be one shared bucket, not the rotating leftmost XFF.
        with override_settings(TRUSTED_PROXY_COUNT=2):
            for cls in classes:
                with self.subTest(cls=cls.__name__):
                    keys = [cls().get_cache_key(_req({
                        "HTTP_X_FORWARDED_FOR": xff,
                        "REMOTE_ADDR": ""}), None)
                        for xff in ("198.51.100.1", "198.51.100.2")]
                    self.assertEqual(keys[0], keys[1])
                    self.assertNotIn("198.51.100", keys[0])
        # Direct-fallback throttles: rotating the leftmost XFF
        # entry behind a fixed trusted hop keeps one bucket.
        for cls in (TranslateThrottle, MFADisableThrottle):
            with self.subTest(cls=cls.__name__):
                keys = [cls().get_cache_key(_req({
                    "HTTP_X_FORWARDED_FOR": left + ", 203.0.113.9",
                    "REMOTE_ADDR": "10.0.0.1"}), None)
                    for left in ("198.51.100.1", "198.51.100.2")]
                self.assertEqual(keys[0], keys[1])
                self.assertIn("203.0.113.9", keys[0])
        # Authenticated per-user buckets are unchanged.
        user = SimpleNamespace(is_authenticated=True, pk=42, id=42)
        key = TranslateThrottle().get_cache_key(
            _req({"REMOTE_ADDR": "203.0.113.9"}, user=user), None)
        self.assertIn("42", key)


class ClientIpValidationTests(SimpleTestCase):
    def test_garbage_xff_is_not_a_client_ip(self):
        from config.middleware import RequestLoggingMiddleware
        from sales.audit import get_request_ip

        for bad in ("not-an-ip", "198.51.100.7:1234", "x" * 500,
                    "fe80::1%eth0", "999.1.1.1", "1.2.3"):
            with self.subTest(bad=bad[:24]):
                req = _req({"HTTP_X_FORWARDED_FOR": bad,
                            "REMOTE_ADDR": "203.0.113.9"})
                self.assertEqual(get_request_ip(req), "203.0.113.9")
                self.assertEqual(
                    RequestLoggingMiddleware._client_ip(req),
                    "203.0.113.9")
        # Garbage REMOTE_ADDR yields no IP at all.
        req = _req({"REMOTE_ADDR": "not-an-ip"})
        self.assertIsNone(get_request_ip(req))
        self.assertEqual(RequestLoggingMiddleware._client_ip(req), "")
        # Valid v4/v6 spellings pass (v6 canonicalised).
        req = _req({"HTTP_X_FORWARDED_FOR": "2001:0db8:0000::0001",
                    "REMOTE_ADDR": "203.0.113.9"})
        self.assertEqual(get_request_ip(req), "2001:db8::1")
        req = _req({"REMOTE_ADDR": "203.0.113.9"})
        self.assertEqual(get_request_ip(req), "203.0.113.9")


class SuspendedSocketTests(SimpleTestCase):
    # database_sync_to_async closes old connections in its thread;
    # allow DB access so that never trips the pytest-django blocker.
    databases = {"default"}

    def test_suspended_customer_loses_order_socket(self):
        from asgiref.sync import async_to_sync

        from realtime.consumers import _check_order_ownership

        tenant = SimpleNamespace(schema_name="public", id=1)
        order = SimpleNamespace(id=5, customer_id=7)
        for suspended, expected in ((True, False), (False, True),
                                    (None, False)):
            with self.subTest(suspended=suspended):
                with patch("menu.models.Order.objects") as orders, \
                        patch("accounts.models.Customer.objects") as custs:
                    orders.filter.return_value.only.return_value \
                        .first.return_value = order
                    custs.filter.return_value.values_list.return_value \
                        .first.return_value = suspended
                    result = async_to_sync(_check_order_ownership)(
                        tenant, "ORD1", 7, None, None)
                self.assertEqual(result, expected)
