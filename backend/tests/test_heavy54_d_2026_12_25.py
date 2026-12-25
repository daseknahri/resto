"""Kepoli heavy54 Track D security proof (25 Dec 2026).

Fresh gaps, not repeating heavy53-D: (1) sharp-s / Coptic / IPA /
Greek-omega-beta / Cyrillic-ghe / parenthesised-letter secret-key
respellings (paßword, passwⲟrd, pɐssword, tɵken, ʃecret,
passwωrd, passwoгd, ⒫⒜⒮⒮⒲⒪⒭⒟) dodged every key judge and
the assignment/XML canonicalisation; (2) the throttle exception
handler logged/tagged the raw request path (bearer-token segments
ride verbatim) and the raw staff username (email-shaped usernames
are PII) -- heavy53-D fixed only the IP; (3) an IPv4-mapped IPv6
client (::ffff:1.2.3.4) canonicalised to a different string than
the same client as 1.2.3.4, splitting throttle buckets / audit
rows across spellings; (4) private-media unicode slash/hyphen
segments and NTFS ~<digit> short names beyond ~1 dodged the
segment judge; (5) a layered session carrying BOTH a staff
_auth_user_id and a customer_id still authenticated as the
customer (HTTP + customer/driver sockets), breaking the
EITHER/OR identity invariant the login doors enforce.
Pre-hijack session-epoch: design carried, not faked. Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from django.test import RequestFactory, SimpleTestCase

RESPELLED_KEYS = (
    "pa\u00dfword", "PA\u1e9eWORD", "passw\u2c9frd",
    "s\u2c89cret", "\u2c89mail", "ph\u2c9fne", "t\u2c9fken",
    "usern\u2c81me", "PASSW\u2c9eRD",
    "p\u0250ssword", "s\u0258cret", "t\u0275ken", "p\u0268n",
    "\u0283ecret", "si\u0261nature", "p\u028cssword",
    "s\u029acret", "pass\u028dord", "passwo\u0279d",
    "passw\u03c9rd", "pass\u03c9ord", "\u03b2earer", "passwo\u0433d",
    "\u24ab\u249c\u24ae\u24ae\u24b2\u24aa\u24ad\u249f",
    "\u24af\u24aa\u24a6\u24a0\u24a9",
)
BENIGN_KEYS = ("status", "lang", "duration_ms", "items_count",
               "campaign", "dur\u2c81tion", "stra\u00dfe",
               "\u2ca5tatus")


class RespelledKeyTests(SimpleTestCase):
    def test_respelled_keys_judged_everywhere(self):
        from config.logging_utils import _is_sensitive_query_key
        from config.sentry import _is_sensitive_key
        from sales.redaction import redact_tokens_in

        for key in RESPELLED_KEYS:
            with self.subTest(key=key):
                self.assertTrue(_is_sensitive_query_key(key))
                self.assertTrue(_is_sensitive_key(key))
                out = redact_tokens_in({key: "hunter2secret"})
                self.assertNotIn("hunter2secret",
                                 str(out.values()))
        for key in BENIGN_KEYS:
            with self.subTest(key=key):
                self.assertFalse(_is_sensitive_query_key(key))
                self.assertFalse(_is_sensitive_key(key))

    def test_respelled_assignments_scrubbed(self):
        from config.sentry import _scrub_text
        from sales.redaction import redact_tokens

        cases = (
            "pa\u00dfword=hunter2secret",
            "passw\u2c9frd: hunter2secret",
            "\u2c89mail=alice@example.com",
            "t\u0275ken=hunter2secret",
            "p\u0250ssword is Abc12345xyz",
            "<passw\u2c9frd>hunter2secret</passw\u2c9frd>",
            "\u24ab\u249c\u24ae\u24ae\u24b2\u24aa\u24ad\u249f"
            "=hunter2secret",
            "si\u0261nature=hunter2secret",
        )
        for text in cases:
            with self.subTest(text=text):
                self.assertNotIn("hunter2secret", _scrub_text(text))
                self.assertNotIn("hunter2secret",
                                 redact_tokens(text))
                self.assertNotIn("Abc12345xyz", _scrub_text(text))
                self.assertNotIn("alice@example", _scrub_text(text))
        self.assertIn("status is green",
                      _scrub_text("status is green"))

    def test_respelled_og_params_dropped(self):
        from accounts.og_views import OGView

        req = RequestFactory().get(
            "/api/og/",
            {"path": "/order/chez-hassan?pa\u00dfword=ZZZ111secret"
                     "&passw\u2c9frd=ZZZ222secret&lang=fr"},
            HTTP_HOST="example.com")
        with patch("accounts.og_views.cache") as mock_cache:
            mock_cache.get.return_value = None
            mock_cache.set = MagicMock()
            body = OGView.as_view()(req).content.decode()
        self.assertNotIn("ZZZ111", body)
        self.assertNotIn("ZZZ222", body)
        self.assertIn("lang=fr", body)


class ThrottleLogScrubTests(SimpleTestCase):
    def _run(self, path, username):
        from rest_framework.exceptions import Throttled

        from config import exceptions as app_exceptions

        request = SimpleNamespace(
            path=path, method="POST",
            META={"REMOTE_ADDR": "203.0.113.42"},
            user=SimpleNamespace(is_authenticated=True,
                                 username=username))
        view = SimpleNamespace(throttle_scope="auth_login_burst")
        with patch.object(app_exceptions, "logger") as log, \
                patch.object(app_exceptions,
                             "SENTRY_CAPTURE_THROTTLE", True), \
                patch.object(app_exceptions, "sentry_sdk") as sdk:
            scope = sdk.push_scope.return_value.__enter__.return_value
            app_exceptions.exception_handler(
                Throttled(wait=60),
                {"request": request, "view": view})
        logged = " ".join(
            str(a) for a in log.warning.call_args.args)
        context = scope.set_context.call_args.args[1]
        return logged, context

    def test_bearer_path_and_email_username_scrubbed(self):
        logged, context = self._run(
            "/api/private-media/ZZZ111secrettoken/",
            "alice@example.com")
        self.assertNotIn("ZZZ111secrettoken", logged)
        self.assertNotIn("ZZZ111secrettoken", str(context))
        self.assertNotIn("alice@example.com", logged)
        self.assertNotIn("alice@example.com", str(context))
        self.assertIn("203.0.113.42", logged)

    def test_benign_path_and_username_stay(self):
        logged, context = self._run("/api/sign-in/", "owner-demo")
        self.assertIn("/api/sign-in/", logged)
        self.assertIn("owner-demo", logged)
        self.assertEqual(context["path"], "/api/sign-in/")
        self.assertEqual(context["user"], "owner-demo")


class MappedIpTests(SimpleTestCase):
    def test_ipv4_mapped_ipv6_canonicalises_to_ipv4(self):
        from config.middleware import RequestLoggingMiddleware
        from sales.audit import _valid_ip, get_request_ip

        for spelling in ("::ffff:203.0.113.42",
                         "::ffff:cb00:712a",
                         "0:0:0:0:0:ffff:203.0.113.42"):
            with self.subTest(spelling=spelling):
                self.assertEqual(_valid_ip(spelling),
                                 "203.0.113.42")
                self.assertEqual(
                    RequestLoggingMiddleware._valid_ip(spelling),
                    "203.0.113.42")
        req = SimpleNamespace(META={
            "HTTP_X_FORWARDED_FOR": "::ffff:203.0.113.42",
            "REMOTE_ADDR": "10.0.0.1"})
        self.assertEqual(get_request_ip(req), "203.0.113.42")
        # A real IPv6 client keeps its canonical form.
        self.assertEqual(_valid_ip("2001:db8::1"), "2001:db8::1")
        self.assertEqual(_valid_ip("203.0.113.42"), "203.0.113.42")


class PrivateMediaUnicodeTests(SimpleTestCase):
    def test_unicode_separator_and_shortname_spellings(self):
        from accounts.private_media import is_private_media_path

        for path in (
                "uploads\uff0fprivate\uff0fx.jpg",
                "uploads\u2215driver-docs\u2215x.jpg",
                "uploads\u2044private\u2044x.jpg",
                "uploads\uff3cprivate\uff3cx.jpg",
                "uploads/driver\u2010docs/x.jpg",
                "uploads/driver\u2011docs/x.jpg",
                "uploads/driver\uff0ddocs/x.jpg",
                "uploads/DRIVER~2/x.jpg",
                "uploads/private~2/x.jpg",
                "uploads~2/private/x.jpg",
                "uploads~9/driver-docs/x.jpg"):
            with self.subTest(path=path):
                self.assertTrue(is_private_media_path(path))
        for path in ("uploads\uff0fpublic\uff0fx.jpg",
                     "uploads/menu\u2010photo/x.jpg",
                     "uploads/public~2/x.jpg",
                     "uploads/privatex/x.jpg"):
            with self.subTest(path=path):
                self.assertFalse(is_private_media_path(path))


def _consumer(cls, session, **scope):
    consumer = cls()
    consumer.scope = {"session": session, "url_route": {"kwargs": {
        "order_number": "ORD1"}}, "query_string": b"",
        "tenant": SimpleNamespace(schema_name="public", id=1),
        **scope}
    consumer.channel_layer = MagicMock()
    consumer.channel_layer.group_add = AsyncMock()
    consumer.channel_layer.group_discard = AsyncMock()
    consumer.channel_name = "test-channel"
    consumer.accept = AsyncMock()
    consumer.close = AsyncMock()
    consumer.send_json = AsyncMock()
    return consumer


class LayeredSessionTests(SimpleTestCase):
    databases = {"default"}

    def test_customer_auth_refuses_layered_staff_session(self):
        from accounts.authentication import (
            CustomerSessionAuthentication)

        customer = SimpleNamespace(pk=7, is_suspended=False)
        fake_model = MagicMock()
        fake_model.objects.filter.return_value.first.return_value = (
            customer)
        auth = CustomerSessionAuthentication()
        for session, expected in (
                ({"customer_id": 7}, customer),
                ({"customer_id": 7, "_auth_user_id": "3"}, None),
                ({"customer_id": 7, "_auth_user_id": 3}, None)):
            with self.subTest(session=session):
                request = SimpleNamespace(
                    session=session, method="GET", META={})
                with patch("accounts.models.Customer", fake_model), \
                        patch.object(
                            CustomerSessionAuthentication,
                            "enforce_csrf",
                            lambda self, req: None):
                    result = auth.authenticate(request)
                if expected is None:
                    self.assertIsNone(result)
                else:
                    self.assertEqual(result[0], customer)

    def test_customer_driver_sockets_refuse_layered_session(self):
        from asgiref.sync import async_to_sync

        from realtime import consumers

        layered = {"customer_id": 7, "_auth_user_id": "3"}
        plain = {"customer_id": 7}
        with patch.object(consumers, "_check_order_ownership",
                          new=AsyncMock(return_value=True)), \
                patch.object(consumers, "_resolve_driver_id",
                             new=AsyncMock(return_value=9)):
            for cls in (consumers.CustomerOrderConsumer,
                        consumers.DriverConsumer):
                with self.subTest(cls=cls.__name__):
                    c = _consumer(cls, dict(layered))
                    async_to_sync(c.connect)()
                    self.assertFalse(c.accept.called)
                    self.assertTrue(c.close.called)
                    c = _consumer(cls, dict(plain))
                    async_to_sync(c.connect)()
                    self.assertTrue(c.accept.called)
