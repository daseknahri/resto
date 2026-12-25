"""Kepoli heavy47 Track D security proof (25 Dec 2026).

Fresh lanes not covered heavy<=46 / next67 money: dashed/dotted
compound secret keys in log query + Sentry/sales free text,
benign-key PII values in log query + OG canonical, OG base-path
token/phone segments, hex-entity/fullwidth email + standalone
long-hex + letter-interleaved phone in Sentry text, analytics
letter-interleaved phone (slug/path/metadata) + click-id metadata
keys, strict MFA pending pk/ts/enrollment + setup-throttle ident,
absolute-session malformed/future stamp, strict mfa_verified_at,
JsonFormatter structured-key scrub.
Pre-hijack session revocation epoch: design carried from
heavy46-D (cache-only sessions, migration decision owed) -- not
faked here. Wallet OFF; no money lane touched.
"""
import json
import logging
import math
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIRequestFactory


class LogQueryDashedDottedValueTests(SimpleTestCase):
    def test_dashed_dotted_compound_keys_and_pii_values(self):
        from config.logging_utils import redact_query_string

        out = redact_query_string(
            "pass-word=ZZZ111secret&pass.word=ZZZ111secret"
            "&api-key=ZZZ111secret&api.key=ZZZ111secret"
            "&whats-app=0612345678&private-key=ZZZ111secret"
            "&encryption-key=ZZZ111secret&ref=0612345678"
            "&utm_source=alice@example.com&campaign=06a12b34c56d78"
            "&lang=fr&page=2&filter=a|b&sku=abc123")
        for leaked in ("ZZZ111", "0612345678", "alice",
                       "06a12b34c56d78"):
            self.assertNotIn(leaked, out)
        self.assertIn("lang=fr", out)
        self.assertIn("page=2", out)
        self.assertIn("sku=abc123", out)


class SentrySalesDashedDottedTests(SimpleTestCase):
    def test_dashed_dotted_compound_assignments(self):
        from config.sentry import _scrub_text
        from sales.redaction import redact_tokens

        for text in (
                "pass-word=abcdefZZZ111secret", "pass.word=abcdefZZZ111secret",
                "api.key=abcdefZZZ111secret", "private.key=abcdefZZZ111secret",
                "encryption.key=abcdefZZZ111secret",
                "signing.key=abcdefZZZ111secret", "otp.code=123456",
                "delivery.code=123456"):
            with self.subTest(text=text):
                self.assertNotIn("ZZZ111", _scrub_text(text))
                self.assertNotIn("ZZZ111", redact_tokens(text))
        self.assertNotIn("123456", _scrub_text("otp.code=123456"))
        self.assertNotIn("123456", redact_tokens("otp.code=123456"))

    def test_hex_entity_fullwidth_email_hex_token_letter_phone(self):
        from config.sentry import _scrub_text

        for text in ("alice&#x40;example&#x2e;com",
                     "alice&#X40;example.com",
                     "alice＠example.com",
                     "alice＠example．com"):
            with self.subTest(text=text):
                self.assertNotIn("alice", _scrub_text(f"failed {text}"))
        hex48 = "abcdef" * 8
        self.assertNotIn(hex48, _scrub_text(f"failed {hex48} today"))
        self.assertNotIn("06a12b34c56d78",
                         _scrub_text("call 06a12b34c56d78 now"))
        # Benign short alphanumerics stay readable.
        self.assertIn("abc123def456", _scrub_text("sku abc123def456 ok"))


class JsonFormatterKeyTests(SimpleTestCase):
    def test_structured_key_and_value_scrubbed(self):
        from config.logging_utils import JsonFormatter

        record = logging.LogRecord(
            "app", logging.INFO, __file__, 1, "hello", (), None)
        record.structured = {
            "alice@example.com": "view",
            "ref": "06a12b34c56d78",
            "client_ip": "203.0.113.9",
            "duration_ms": 12,
        }
        out = json.loads(JsonFormatter().format(record))
        blob = json.dumps(out)
        self.assertNotIn("alice", blob)
        self.assertNotIn("06a12b34c56d78", blob)
        self.assertEqual(out["client_ip"], "203.0.113.9")
        self.assertEqual(out["duration_ms"], 12)


class AnalyticsLetterPhoneClickIdTests(SimpleTestCase):
    def test_letter_phone_and_click_ids_dropped(self):
        from menu.views import AnalyticsEventInputSerializer

        ser = AnalyticsEventInputSerializer(data={
            "event_type": "menu_view",
            "source": "call-06a12b34c56d78",
            "path": "/menu/call/06a12b34c56d78",
            "metadata": {
                "gclid": "abc123xyz", "fbclid": "abc123xyz",
                "msclkid": "abc123xyz", "ttclid": "abc123xyz",
                "idfa": "abc123xyz", "android_id": "abc123xyz",
                "campaign": "06a12b34c56d78",
                "action": "view", "items_count": 3,
            },
        })
        self.assertTrue(ser.is_valid(), ser.errors)
        data = ser.validated_data
        self.assertEqual(data["source"], "")
        self.assertNotIn("06a12b34c56d78", data["path"])
        for key in ("gclid", "fbclid", "msclkid", "ttclid", "idfa",
                    "android_id", "campaign"):
            self.assertNotIn(key, data["metadata"])
        self.assertEqual(data["metadata"]["action"], "view")
        self.assertEqual(data["metadata"]["items_count"], 3)


class OgDashedValuePathTests(SimpleTestCase):
    def _call(self, path_param):
        from accounts.og_views import OGView

        req = RequestFactory().get(
            "/api/og/", {"path": path_param}, HTTP_HOST="example.com")
        with patch("accounts.og_views.cache") as mock_cache:
            mock_cache.get.return_value = None
            mock_cache.set = MagicMock()
            resp = OGView.as_view()(req)
        return resp.content.decode()

    def test_dashed_keys_pii_values_and_base_path(self):
        body = self._call(
            "/track/abcdef0123456789abcdef0123456789"
            "?pass-word=ZZZ111secret&whats-app=0612345678"
            "&ref=0612345678&utm_source=alice@example.com&lang=fr")
        for leaked in ("ZZZ111", "0612345678", "alice",
                       "abcdef0123456789abcdef0123456789"):
            self.assertNotIn(leaked, body)
        self.assertIn("lang=fr", body)
        body = self._call("/customers/0612345678?lang=fr")
        self.assertNotIn("0612345678", body)
        self.assertIn("lang=fr", body)
        # Benign order slug path survives.
        body = self._call("/order/chez-hassan?lang=fr")
        self.assertIn("/order/chez-hassan", body)


class _DictSession(dict):
    modified = False


class MfaPendingStrictTests(SimpleTestCase):
    def _verify(self, pk, ts):
        from accounts.mfa_views import MFAVerifyView

        user = SimpleNamespace(
            pk=3, is_active=True, tenant_id=None, tenant=None)
        user.totp_device = SimpleNamespace(
            confirmed=True, secret="JBSWY3DPEHPK3PXP",
            reencrypt_legacy_secret=lambda: None)
        req = APIRequestFactory().post(
            "/api/mfa/verify/", {"code": "123456"}, format="json")
        req.session = _DictSession({
            "_mfa_pending_user_id": pk, "_mfa_pending_ts": ts})
        with patch.object(MFAVerifyView, "throttle_classes", []), \
                patch("accounts.mfa_views.User") as user_cls, \
                patch("accounts.mfa_views.UserTOTPDevice") as dev_cls, \
                patch("accounts.mfa_views._check_mfa_lockout",
                      return_value=False), \
                patch("accounts.mfa_views._is_totp_replay",
                      return_value=False), \
                patch("accounts.mfa_views._record_totp_used",
                      return_value=True), \
                patch("accounts.mfa_views.pyotp") as pyotp, \
                patch("accounts.mfa_views.login") as login, \
                patch("accounts.mfa_views.serialize_user_session",
                      return_value={}):
            user_cls.objects.get.return_value = user
            user_cls.DoesNotExist = Exception
            dev_cls.objects.filter.return_value.exists.return_value = True
            pyotp.TOTP.return_value.verify.return_value = True
            resp = MFAVerifyView.as_view()(req)
        return resp, login

    def test_respelled_pending_refused_legit_passes(self):
        now = timezone.now().timestamp()
        for pk, ts in (
                (True, now), ("3", now), (3.0, now),
                (10 ** 30, now), ([3], now),
                (3, "now"), (3, now + 3600), (3, math.nan),
                (3, math.inf), (3, True), (3, -1)):
            with self.subTest(pk=pk, ts=ts):
                resp, login = self._verify(pk, ts)
                self.assertEqual(resp.status_code, 401, resp.data)
                login.assert_not_called()
        resp, login = self._verify(3, now)
        self.assertEqual(resp.status_code, 200, resp.data)
        login.assert_called_once()

    @override_settings(MFA_REQUIRED_ROLES=["tenant_owner"])
    def test_enrollment_flag_must_be_true(self):
        from accounts.mfa_views import _resolve_mfa_actor

        user = SimpleNamespace(
            pk=3, is_active=True, tenant_id=None, tenant=None,
            role="tenant_owner")
        for flag in ("false", "true", 1, [True]):
            with self.subTest(flag=flag):
                req = SimpleNamespace(
                    user=AnonymousUser(),
                    session=_DictSession({
                        "_mfa_pending_user_id": 3,
                        "_mfa_pending_ts": timezone.now().timestamp(),
                        "_mfa_enrollment_required": flag}))
                with patch("accounts.mfa_views.User") as user_cls, \
                        patch("accounts.mfa_views.UserTOTPDevice") \
                        as dev_cls:
                    user_cls.objects.get.return_value = user
                    user_cls.DoesNotExist = Exception
                    dev_cls.objects.filter.return_value \
                        .exists.return_value = False
                    actor, via = _resolve_mfa_actor(req)
                self.assertIsNone(actor)
                self.assertFalse(via)

    def test_setup_throttle_pending_ident_strict(self):
        from accounts.throttles import MFASetupThrottle

        throttle = MFASetupThrottle()
        for pk in (True, "3", 3.0, 10 ** 30):
            with self.subTest(pk=pk):
                req = SimpleNamespace(
                    user=AnonymousUser(),
                    session={"_mfa_pending_user_id": pk},
                    META={"REMOTE_ADDR": "203.0.113.1"})
                with patch("sales.audit.get_request_ip",
                           return_value="203.0.113.1"):
                    key = throttle.get_cache_key(req, None)
                self.assertNotIn("pending", key)
        req = SimpleNamespace(
            user=AnonymousUser(),
            session={"_mfa_pending_user_id": 3},
            META={"REMOTE_ADDR": "203.0.113.1"})
        with patch("sales.audit.get_request_ip",
                   return_value="203.0.113.1"):
            self.assertIn("pending:3",
                          throttle.get_cache_key(req, None))


class _FakeSession(dict):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.flushed = False

    def flush(self):
        self.flushed = True
        self.clear()


class SessionStampStrictTests(SimpleTestCase):
    def _absolute(self, started):
        from config.middleware import AbsoluteSessionLifetimeMiddleware

        user = MagicMock()
        user.is_authenticated = True
        session = _FakeSession({"_session_started_at": started})
        req = RequestFactory().get("/")
        req.user = user
        req.session = session
        AbsoluteSessionLifetimeMiddleware(
            get_response=lambda r: "OK")(req)
        return req, session

    def test_malformed_or_future_stamp_flushes(self):
        now = timezone.now()
        for started in ("garbage", 12345, ["x"], True,
                        (now + timedelta(days=365)).isoformat()):
            with self.subTest(started=started):
                req, session = self._absolute(started)
                self.assertTrue(session.flushed)
                self.assertIsInstance(req.user, AnonymousUser)
        # Young and small clock-skew stamps stay.
        for started in ((now - timedelta(days=1)).isoformat(),
                        (now + timedelta(seconds=60)).isoformat()):
            req, session = self._absolute(started)
            self.assertFalse(session.flushed)

    def test_mfa_verified_at_strict(self):
        from config.middleware import MFAAdminMiddleware

        now = int(timezone.now().timestamp())
        for value, allowed in (
                ("yes", False), (True, False), (1, False),
                (0, False), (-5, False), (now + 86400, False),
                (float(now), False), (now, True),
                (1700000000, True)):
            with self.subTest(value=value):
                user = MagicMock()
                user.is_authenticated = True
                req = RequestFactory().get("/admin/")
                req.user = user
                req.session = {"mfa_verified_at": value}
                resp = MFAAdminMiddleware(
                    get_response=lambda r: "OK")(req)
                self.assertEqual(resp == "OK", allowed)
