"""Kepoli heavy53 Track D security proof (25 Dec 2026).

Residuals from heavy52-D: (1) schwa-as-o/a secret-key respellings
(passw\u0259rd / em\u0259il / p\u0259ssw\u0259rd / t\u0259k\u0259n)
-- the fold maps \u0259->e only, so every key judge in the log /
Sentry / sales / OG lanes missed them, and free-text assignments
canonicalised to a non-keyword (passwerd=) that no assignment
regex anchors; (2) socket absolute-lifetime -- ASGI connect does
not run the HTTP middleware, so a socket opened before the cap /
flush kept streaming (ownership re-checked per frame, session
age / liveness never); (3) dead voucher-throttle fallback in
accounts/views.py (raw cid + get_ident behind an impossible
ImportError); plus fresh same-family gaps: NTFS 8.3 short-name
private-media spellings (uploads/DRIVER~1/) and the throttle
exception handler logging / tagging the raw REMOTE_ADDR instead
of the validated trusted client IP. Pre-hijack session-epoch:
design carried, not faked (migration owed). Wallet OFF.
"""
import inspect
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from django.test import (RequestFactory, SimpleTestCase,
                         override_settings)

SCHWA_KEYS = (
    "passw\u0259rd", "em\u0259il", "p\u0259ssw\u0259rd",
    "t\u0259k\u0259n", "s\u0259cr\u0259t", "ph\u0259n\u0259",
    "usern\u0259m\u0259", "PASSW\u018fRD", "EM\u018fIL",
    "customer_em\u0259il", "reset_t\u0259k\u0259n",
)
BENIGN_KEYS = ("status", "lang", "duration_ms", "items_count",
               "campaign", "dur\u0259tion")


class SchwaKeyTests(SimpleTestCase):
    def test_schwa_keys_judged_everywhere(self):
        from config.logging_utils import _is_sensitive_query_key
        from config.sentry import _is_sensitive_key
        from sales.redaction import redact_tokens_in

        for key in SCHWA_KEYS:
            with self.subTest(key=key):
                self.assertTrue(_is_sensitive_query_key(key))
                self.assertTrue(_is_sensitive_key(key))
                out = redact_tokens_in({key: "hunter2secret"})
                self.assertNotIn("hunter2secret", str(out.values()))
        for key in BENIGN_KEYS:
            with self.subTest(key=key):
                self.assertFalse(_is_sensitive_query_key(key))
                self.assertFalse(_is_sensitive_key(key))

    def test_schwa_assignments_scrubbed(self):
        from config.sentry import _scrub_text
        from sales.redaction import redact_tokens

        cases = (
            "passw\u0259rd=hunter2secret",
            "p\u0259ssw\u0259rd: hunter2secret",
            "em\u0259il=alice@example.com",
            "t\u0259k\u0259n=hunter2secret",
            "passw\u0259rd is Abc12345xyz",
            "<passw\u0259rd>hunter2secret</passw\u0259rd>",
        )
        for text in cases:
            with self.subTest(text=text):
                self.assertNotIn("hunter2secret", _scrub_text(text))
                self.assertNotIn("hunter2secret", redact_tokens(text))
                self.assertNotIn("Abc12345xyz", _scrub_text(text))
                self.assertNotIn("alice@example", _scrub_text(text))
        # Prose stays readable.
        self.assertIn("status is green", _scrub_text("status is green"))

    def test_schwa_og_params_dropped_analytics_ascii_closed(self):
        from accounts.og_views import OGView
        from menu.views import AnalyticsEventInputSerializer

        req = RequestFactory().get(
            "/api/og/",
            {"path": "/order/chez-hassan?passw\u0259rd=ZZZ111secret"
                     "&em\u0259il=alice@example.com&lang=fr"},
            HTTP_HOST="example.com")
        with patch("accounts.og_views.cache") as mock_cache:
            mock_cache.get.return_value = None
            mock_cache.set = MagicMock()
            body = OGView.as_view()(req).content.decode()
        self.assertNotIn("ZZZ111", body)
        self.assertNotIn("alice", body)
        self.assertIn("lang=fr", body)
        # Analytics metadata keys are ASCII-only by regex, so a
        # schwa key already drops; pin it.
        ser = AnalyticsEventInputSerializer(data={
            "event_type": "menu_view",
            "metadata": {"passw\u0259rd": "hunter2value",
                         "action": "view"}})
        self.assertTrue(ser.is_valid(), ser.errors)
        self.assertNotIn("passw\u0259rd", ser.validated_data["metadata"])
        self.assertEqual(ser.validated_data["metadata"]["action"], "view")


def _stamp(days_ago):
    return (datetime.now(timezone.utc)
            - timedelta(days=days_ago)).isoformat()


def _consumer(cls, session, **scope):
    consumer = cls()
    consumer.scope = {"session": session, "url_route": {"kwargs": {
        "order_number": "ORD1"}}, "query_string": b"",
        "tenant": SimpleNamespace(schema_name="public", id=1), **scope}
    consumer.channel_layer = MagicMock()
    consumer.channel_layer.group_add = AsyncMock()
    consumer.channel_layer.group_discard = AsyncMock()
    consumer.channel_name = "test-channel"
    consumer.accept = AsyncMock()
    consumer.close = AsyncMock()
    consumer.send_json = AsyncMock()
    return consumer


class SocketAbsoluteLifetimeTests(SimpleTestCase):
    databases = {"default"}

    def test_customer_order_socket_age_gate(self):
        from asgiref.sync import async_to_sync

        from realtime import consumers

        old = _stamp(40)
        young = _stamp(1)
        future = (datetime.now(timezone.utc)
                  + timedelta(days=2)).isoformat()
        with patch.object(consumers, "_check_order_ownership",
                          new=AsyncMock(return_value=True)):
            for stamp, accepted in ((old, False), ("garbage", False),
                                    (12345, False), (future, False),
                                    (young, True), (None, True)):
                with self.subTest(stamp=stamp):
                    session = {"customer_id": 7}
                    if stamp is not None:
                        session["_session_started_at"] = stamp
                    c = _consumer(consumers.CustomerOrderConsumer, session)
                    async_to_sync(c.connect)()
                    self.assertEqual(c.accept.called, accepted)
                    self.assertEqual(c.close.called, not accepted)
            # Guest tracking-token socket (no customer session):
            # an old stamp on an anonymous session does not gate it.
            c = _consumer(consumers.CustomerOrderConsumer,
                          {"_session_started_at": old})
            async_to_sync(c.connect)()
            self.assertTrue(c.accept.called)
            # Per-frame: a socket opened young stops streaming
            # once its stamp is past the cap.
            c = _consumer(consumers.CustomerOrderConsumer,
                          {"customer_id": 7,
                           "_session_started_at": young})
            async_to_sync(c.connect)()
            self.assertTrue(c.accept.called)
            c.session_started_at = old
            async_to_sync(c.broadcast_message)(
                {"event": "order.updated", "payload": {}})
            c.send_json.assert_not_called()

    def test_flushed_live_session_stops_frame(self):
        from django.contrib.sessions.backends.cache import (
            SessionStore)

        from realtime import consumers

        # Production engine is cache-backed (settings default);
        # pin it so save/load use the same store in tests.
        with override_settings(
                SESSION_ENGINE="django.contrib.sessions.backends.cache"):
            store = SessionStore()
            store["customer_id"] = 7
            store["_session_started_at"] = _stamp(1)
            store.save()
            self.assertTrue(store.session_key)
            self._flushed_frame_body(consumers, store)

    def _flushed_frame_body(self, consumers, store):
        from asgiref.sync import async_to_sync

        with patch.object(consumers, "_check_order_ownership",
                          new=AsyncMock(return_value=True)):
            c = _consumer(consumers.CustomerOrderConsumer, store)
            async_to_sync(c.connect)()
            self.assertTrue(c.accept.called)
            async_to_sync(c.broadcast_message)(
                {"event": "order.updated", "payload": {}})
            self.assertEqual(c.send_json.call_count, 1)
            # Logout / flush elsewhere: the live session row is
            # gone, so the stale socket stops streaming.
            store.flush()
            async_to_sync(c.broadcast_message)(
                {"event": "order.updated", "payload": {}})
            self.assertEqual(c.send_json.call_count, 1)

    def test_owner_admin_driver_socket_age_gate(self):
        from asgiref.sync import async_to_sync

        from realtime import consumers

        user = SimpleNamespace(is_authenticated=True, pk=3, id=3)
        old = {"_session_started_at": _stamp(40)}
        young = {"_session_started_at": _stamp(1)}
        with patch.object(consumers, "_is_tenant_staff",
                          new=AsyncMock(return_value=True)), \
                patch.object(consumers, "_tenant_product_code",
                             new=AsyncMock(return_value="full_pos")), \
                patch.object(consumers, "_is_platform_admin",
                             new=AsyncMock(return_value=True)), \
                patch.object(consumers, "_resolve_driver_id",
                             new=AsyncMock(return_value=9)):
            for cls, scope in (
                    (consumers.OwnerConsumer, {"user": user}),
                    (consumers.AdminConsumer, {"user": user})):
                with self.subTest(cls=cls.__name__):
                    c = _consumer(cls, dict(old), **scope)
                    async_to_sync(c.connect)()
                    self.assertFalse(c.accept.called)
                    self.assertTrue(c.close.called)
                    c = _consumer(cls, dict(young), **scope)
                    async_to_sync(c.connect)()
                    self.assertTrue(c.accept.called)
            c = _consumer(consumers.DriverConsumer,
                          {"customer_id": 7, **old})
            async_to_sync(c.connect)()
            self.assertFalse(c.accept.called)
            c = _consumer(consumers.DriverConsumer,
                          {"customer_id": 7, **young})
            async_to_sync(c.connect)()
            self.assertTrue(c.accept.called)


class DeadVoucherFallbackTests(SimpleTestCase):
    def test_no_dead_fallback_in_accounts_views(self):
        import accounts.views as views
        from accounts.throttles import VoucherRedeemThrottle

        self.assertIs(views.VoucherRedeemThrottle, VoucherRedeemThrottle)
        source = inspect.getsource(views)
        self.assertNotIn("fallback only until the canonical class lands",
                         source)


class PrivateMediaShortNameTests(SimpleTestCase):
    def test_ntfs_83_spellings_are_private(self):
        from accounts.private_media import is_private_media_path

        for path in ("uploads/DRIVER~1/x.jpg",
                     "uploads/driver~1/x.jpg",
                     "uploads/private~1/x.jpg",
                     "uploads~1/private/x.jpg",
                     "uploads~1/driver-docs/x.jpg"):
            with self.subTest(path=path):
                self.assertTrue(is_private_media_path(path))
        for path in ("uploads/public~1/x.jpg", "uploads/menu~1/x.jpg",
                      "uploads/privatex/x.jpg"):
            with self.subTest(path=path):
                self.assertFalse(is_private_media_path(path))


class ThrottleExceptionIpTests(SimpleTestCase):
    def test_validated_trusted_ip_logged_not_raw_remote(self):
        from rest_framework.exceptions import Throttled

        from config.exceptions import exception_handler

        req = RequestFactory().post("/api/login/")
        req.META["HTTP_X_FORWARDED_FOR"] = "198.51.100.7, 203.0.113.9"
        req.META["REMOTE_ADDR"] = "garbage-remote-addr"
        req.user = SimpleNamespace(is_authenticated=False)
        with patch("config.exceptions.logger") as logger, \
                patch("config.exceptions.sentry_sdk", None):
            exception_handler(Throttled(wait=30),
                              {"request": req, "view": SimpleNamespace(
                                  throttle_scope="login")})
        logged = str(logger.warning.call_args)
        self.assertIn("203.0.113.9", logged)
        self.assertNotIn("garbage-remote-addr", logged)
        self.assertNotIn("198.51.100.7", logged)
