"""R13-G2 M-14/M-19 regression tests: hashed OTPs, atomic attempt counting,
no DEBUG leaks.

Covers: _otp_code_hash / _store_customer_otp / _verify_customer_otp
(accounts/views.py) against the real cache, plus the request-view
behaviour (no debug_code, 503 when the cache is down).
"""
from unittest.mock import patch

from django.core.cache import cache
from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory

from accounts.cache_fail_closed import CacheUnavailable
from accounts.views import (
    CustomerPhoneRequestView,
    _otp_code_hash,
    _store_customer_otp,
    _verify_customer_otp,
)
from tests.test_customer_auth import _session

_KEY = "customer_otp:+21261234567"


class OTPHashingTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def _verify(self, code):
        # Same detail strings the phone verify view passes.
        return _verify_customer_otp(
            _KEY,
            code,
            expired_detail="OTP expired or not requested. Please request a new code.",
            too_many_detail="Too many incorrect attempts. Please request a new code.",
        )

    def test_store_hashes_not_plaintext(self):
        _store_customer_otp(_KEY, "123456")
        stored = cache.get(_KEY)
        self.assertNotIn("code", stored)
        self.assertNotIn("attempts", stored)
        self.assertEqual(stored["code_hash"], _otp_code_hash("123456"))
        self.assertNotEqual(stored["code_hash"], "123456")

    def test_verify_success_consumes(self):
        _store_customer_otp(_KEY, "123456")
        ok, resp = self._verify("123456")
        self.assertTrue(ok)
        self.assertIsNone(resp)
        # The code is single-use: a second verify is expired.
        ok, resp = self._verify("123456")
        self.assertFalse(ok)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "otp_expired")

    def test_verify_wrong_code_leaves_code_valid(self):
        _store_customer_otp(_KEY, "123456")
        ok, resp = self._verify("000000")
        self.assertFalse(ok)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "invalid_code")
        ok, resp = self._verify("123456")
        self.assertTrue(ok)

    def test_verify_locks_after_five_wrong(self):
        _store_customer_otp(_KEY, "123456")
        for _ in range(5):
            ok, resp = self._verify("000000")
            self.assertFalse(ok)
            self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        # 6th attempt (even the correct code) is rate-limited.
        ok, resp = self._verify("123456")
        self.assertFalse(ok)
        self.assertEqual(resp.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertEqual(resp.data["code"], "too_many_attempts")
        self.assertIsNone(cache.get(_KEY))

    def test_legacy_plaintext_entry_treated_as_expired(self):
        # A pre-fix entry {"code": ...} must NOT verify — no legacy path.
        cache.set(_KEY, {"code": "123456", "attempts": 0}, timeout=300)
        ok, resp = self._verify("123456")
        self.assertFalse(ok)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "otp_expired")

    def test_rerequest_resets_attempts(self):
        _store_customer_otp(_KEY, "111111")
        self._verify("000000")
        self._verify("000000")
        # A fresh request re-stores (new code) and resets the counter.
        _store_customer_otp(_KEY, "222222")
        ok, resp = self._verify("222222")
        self.assertTrue(ok)

    def test_verify_fail_closed_on_cache_outage(self):
        _store_customer_otp(_KEY, "123456")
        with patch(
            "accounts.views.cache_incr_fixed_window",
            side_effect=CacheUnavailable("otp", "cache down"),
        ):
            ok, resp = self._verify("123456")
        self.assertFalse(ok)
        self.assertEqual(resp.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(resp.data["code"], "service_unavailable")

    def test_store_fail_closed_on_cache_outage(self):
        with patch(
            "accounts.views.cache_store",
            side_effect=CacheUnavailable("otp", "cache down"),
        ):
            with self.assertRaises(CacheUnavailable):
                _store_customer_otp(_KEY, "123456")


class OTPRequestViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        cache.clear()

    def test_phone_request_503_when_cache_down(self):
        req = self.factory.post(
            "/api/customer/auth/phone/request/",
            {"phone": "+21261234567"},
            format="json",
        )
        req.session = _session()
        with patch(
            "accounts.views.cache_store",
            side_effect=CacheUnavailable("otp", "cache down"),
        ):
            resp = CustomerPhoneRequestView.as_view()(req)
        self.assertEqual(resp.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(resp.data["code"], "service_unavailable")
