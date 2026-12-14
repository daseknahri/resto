"""Unit tests for CustomerOrdersByPhoneView (M-12 hardening).

The rate limit now:
  1. Keys on the trusted-proxy-aware client IP (sales.audit.get_request_ip),
     never the spoofable leftmost X-Forwarded-For entry.
  2. Counts atomically via accounts.cache_fail_closed.cache_incr_fixed_window
     (add + incr, TTL anchored at the first hit in the window).
  3. Raises CacheUnavailable on a cache outage -> the view answers 503.
The lookup requires the full national number (>= 9 digits); the stored key
is the last 9 digits (customer_phone_digits is a 9-char field).

All tests are unit-level (SimpleTestCase — cache + Order are mocked).
"""
from datetime import datetime, timezone as _tz
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory

from accounts.cache_fail_closed import CacheUnavailable
from menu.views import CustomerOrdersByPhoneView


# ── helpers ───────────────────────────────────────────────────────────────────

def _view():
    return CustomerOrdersByPhoneView()


def _request(ip=None, forwarded_for=None):
    meta = {}
    if forwarded_for:
        meta["HTTP_X_FORWARDED_FOR"] = forwarded_for
    if ip:
        meta["REMOTE_ADDR"] = ip
    return SimpleNamespace(META=meta)


def _patched_incr(return_value=1):
    """Patch cache_incr_fixed_window; return the mock."""
    patcher = patch("accounts.cache_fail_closed.cache_incr_fixed_window")
    mock = patcher.start()
    mock.return_value = return_value
    return patcher, mock


def _mock_order_qs(orders):
    """Patch menu.views.Order so the filter chain yields `orders`."""
    patcher = patch("menu.views.Order")
    order_cls = patcher.start()
    order_by_mock = MagicMock()
    order_by_mock.__getitem__.return_value = list(orders)
    order_cls.objects.filter.return_value.prefetch_related.return_value.order_by.return_value = order_by_mock
    return patcher, order_cls


def _order():
    order = SimpleNamespace(
        order_number="A-1001",
        status="confirmed",
        payment_status="paid",
        fulfillment_type="pickup",
        total=Decimal("125.50"),
        currency="MAD",
        created_at=datetime(2026, 12, 8, 12, 0, tzinfo=_tz.utc),
        status_updated_at=None,
    )
    order.items = MagicMock()
    order.items.all.return_value = []
    return order


# ══════════════════════════════════════════════════════════════════════════════
# IP extraction (real get_request_ip — trusted-proxy-aware)
# ══════════════════════════════════════════════════════════════════════════════

class RateLimitIpExtractionTests(SimpleTestCase):
    """The rate-limit key is built from the trusted client IP."""

    def test_uses_trusted_ip_not_leftmost_xff(self):
        # Spoofed leftmost entry "1.2.3.4" must NOT determine the key: with the
        # default TRUSTED_PROXY_COUNT=1 the client IP is the LAST XFF entry.
        req = _request(ip="10.0.0.1", forwarded_for="1.2.3.4, 203.0.113.9")
        patcher, incr_mock = _patched_incr(1)
        try:
            _view()._is_rate_limited(req)
        finally:
            patcher.stop()
        key = incr_mock.call_args[0][1]
        self.assertIn("203.0.113.9", key)
        self.assertNotIn("1.2.3.4", key)

    def test_falls_back_to_remote_addr(self):
        req = _request(ip="192.168.0.1")
        patcher, incr_mock = _patched_incr(1)
        try:
            _view()._is_rate_limited(req)
        finally:
            patcher.stop()
        self.assertIn("192.168.0.1", incr_mock.call_args[0][1])

    def test_uses_unknown_when_no_ip(self):
        req = _request()
        patcher, incr_mock = _patched_incr(1)
        try:
            _view()._is_rate_limited(req)
        finally:
            patcher.stop()
        self.assertIn("unknown", incr_mock.call_args[0][1])


# ══════════════════════════════════════════════════════════════════════════════
# Rate-limit decision (atomic increment-first semantics)
# ══════════════════════════════════════════════════════════════════════════════

class RateLimitDecisionTests(SimpleTestCase):
    """Returns True once the atomic counter passes _RATE_LIMIT (10)."""

    def test_first_hit_returns_false(self):
        req = _request(ip="10.0.0.1")
        patcher, _ = _patched_incr(1)
        try:
            self.assertFalse(_view()._is_rate_limited(req))
        finally:
            patcher.stop()

    def test_tenth_hit_returns_false(self):
        req = _request(ip="10.0.0.1")
        patcher, _ = _patched_incr(10)
        try:
            self.assertFalse(_view()._is_rate_limited(req))
        finally:
            patcher.stop()

    def test_eleventh_hit_returns_true(self):
        req = _request(ip="10.0.0.1")
        patcher, _ = _patched_incr(11)
        try:
            self.assertTrue(_view()._is_rate_limited(req))
        finally:
            patcher.stop()

    def test_window_and_where_passed_to_counter(self):
        req = _request(ip="10.0.0.1")
        patcher, incr_mock = _patched_incr(1)
        try:
            _view()._is_rate_limited(req)
        finally:
            patcher.stop()
        args, kwargs = incr_mock.call_args
        self.assertEqual(args[2], 60)  # _RATE_WINDOW
        self.assertEqual(kwargs.get("where"), "phone_lookup_limit")

    def test_cache_outage_raises(self):
        req = _request(ip="10.0.0.1")
        patcher = patch("accounts.cache_fail_closed.cache_incr_fixed_window")
        mock = patcher.start()
        mock.side_effect = CacheUnavailable("down")
        try:
            with self.assertRaises(CacheUnavailable):
                _view()._is_rate_limited(req)
        finally:
            patcher.stop()


# ══════════════════════════════════════════════════════════════════════════════
# GET: fail-closed 503, 429, >=9 digits, last-9 match
# ══════════════════════════════════════════════════════════════════════════════

class ByPhoneGetTests(SimpleTestCase):
    def _get(self, phone, *, incr_value=1, incr_error=None):
        factory = APIRequestFactory()
        req = factory.get("/api/orders/by-phone/", {"phone": phone})
        patcher = patch("accounts.cache_fail_closed.cache_incr_fixed_window")
        mock = patcher.start()
        if incr_error is not None:
            mock.side_effect = incr_error
        else:
            mock.return_value = incr_value
        order_patcher, order_cls = _mock_order_qs([])
        try:
            resp = CustomerOrdersByPhoneView.as_view()(req)
        finally:
            patcher.stop()
            order_patcher.stop()
        return resp, order_cls

    def test_get_503_on_cache_outage(self):
        resp, _ = self._get("0612345678", incr_error=CacheUnavailable("down"))
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp.data.get("code"), "service_unavailable")

    def test_get_429_when_limited(self):
        resp, _ = self._get("0612345678", incr_value=11)
        self.assertEqual(resp.status_code, 429)
        self.assertEqual(resp.data.get("code"), "rate_limited")

    def test_get_rejects_6_digit_suffix(self):
        # M-12: a 6-digit suffix is no longer enough (suffix enumeration).
        resp, order_cls = self._get("123456")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.data.get("code"), "phone_too_short")
        order_cls.objects.filter.assert_not_called()

    def test_get_rejects_8_digits(self):
        resp, _ = self._get("61234567")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.data.get("code"), "phone_too_short")

    def test_get_accepts_9_digits_and_matches_last_9(self):
        resp, order_cls = self._get("612345678")
        self.assertEqual(resp.status_code, 200)
        _, kwargs = order_cls.objects.filter.call_args
        self.assertEqual(kwargs.get("customer_phone_digits"), "612345678")

    def test_get_matches_last_9_of_longer_number(self):
        # International format: only the last 9 digits are the lookup key.
        resp, order_cls = self._get("+212612345678")
        self.assertEqual(resp.status_code, 200)
        _, kwargs = order_cls.objects.filter.call_args
        self.assertEqual(kwargs.get("customer_phone_digits"), "612345678")

    def test_get_returns_results(self):
        factory = APIRequestFactory()
        req = factory.get("/api/orders/by-phone/", {"phone": "0612345678"})
        patcher, _ = _patched_incr(1)
        order_patcher, _ = _mock_order_qs([_order()])
        try:
            resp = CustomerOrdersByPhoneView.as_view()(req)
        finally:
            patcher.stop()
            order_patcher.stop()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["count"], 1)
        # Audit A1: phone-only lookup must not enumerate order numbers/totals.
        self.assertNotIn("order_number", resp.data["results"][0])
        self.assertNotIn("total", resp.data["results"][0])
        # The full phone number is never echoed back.
        self.assertNotIn("0612345678", str(resp.data))
