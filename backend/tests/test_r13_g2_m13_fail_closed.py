"""Round 13 group 2 — M-13: cache-backed lockouts fail CLOSED on outage.

With IGNORE_EXCEPTIONS=True django-redis swallows backend errors: cache.get
returns its default, cache.add/incr/has_key return None. The pre-M-13 code
read lockout counters with ``cache.get(key) or 0`` and swallowed increment
errors, so during an outage every brute-force guard read "no failures".

The outage is simulated the way django-redis presents it — a _FakeCache
whose methods return None on error — plus one test against the real LocMem
cache with has_key patched to None.
"""
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.core.cache import cache
from django.test import SimpleTestCase

from accounts.cache_fail_closed import (
    CacheUnavailable,
    cache_counter,
    cache_delete_best_effort,
    cache_incr_fixed_window,
    cache_read,
    cache_store,
)
from accounts.serializers import LoginSerializer


class _FakeCache:
    """Minimal cache double. Healthy mode behaves like LocMem; outage mode
    mimics django-redis with IGNORE_EXCEPTIONS=True and a dead Redis."""

    def __init__(self, outage=False):
        self.store = {}
        self.outage = outage

    def has_key(self, key):
        if self.outage:
            return None
        return key in self.store

    def get(self, key, default=None, version=None):
        if self.outage:
            return default
        return self.store.get(key, default)

    def add(self, key, value, timeout=None, version=None):
        if self.outage:
            return None
        if key in self.store:
            return False
        self.store[key] = value
        return True

    def incr(self, key, delta=1, version=None):
        if self.outage:
            return None
        if key not in self.store:
            raise ValueError("Key '%s' not found" % key)
        self.store[key] += delta
        return self.store[key]

    def set(self, key, value, timeout=None, version=None):
        if self.outage:
            return None
        self.store[key] = value

    def delete(self, key, version=None):
        if self.outage:
            return None
        self.store.pop(key, None)
        return True


class CacheFailClosedHelperTests(SimpleTestCase):
    def test_counter_absent_returns_zero(self):
        self.assertEqual(cache_counter(_FakeCache(), "k", where="t"), 0)

    def test_counter_reads_stored_value(self):
        c = _FakeCache()
        c.set("k", 7)
        self.assertEqual(cache_counter(c, "k", where="t"), 7)

    def test_counter_raises_on_outage(self):
        # Pre-M-13 this read "no failures" (get -> None -> 0): the fail-open.
        with self.assertRaises(CacheUnavailable):
            cache_counter(_FakeCache(outage=True), "k", where="t")

    def test_counter_raises_on_real_cache_with_none_has_key(self):
        # Same detection through the real LocMem cache object: has_key
        # returning None is the swallowed-error signal.
        with patch.object(cache, "has_key", return_value=None):
            with self.assertRaises(CacheUnavailable):
                cache_counter(cache, "k", where="t")

    def test_incr_counts_atomically(self):
        c = _FakeCache()
        self.assertEqual(cache_incr_fixed_window(c, "k", 900, where="t"), 1)
        self.assertEqual(cache_incr_fixed_window(c, "k", 900, where="t"), 2)

    def test_incr_raises_on_outage(self):
        with self.assertRaises(CacheUnavailable):
            cache_incr_fixed_window(_FakeCache(outage=True), "k", 900, where="t")

    def test_read_absent_and_present(self):
        c = _FakeCache()
        self.assertEqual(cache_read(c, "k", where="t"), (False, None))
        c.set("k", "v")
        self.assertEqual(cache_read(c, "k", where="t"), (True, "v"))

    def test_read_raises_on_outage(self):
        with self.assertRaises(CacheUnavailable):
            cache_read(_FakeCache(outage=True), "k", where="t")

    def test_store_ok_and_verified(self):
        c = _FakeCache()
        cache_store(c, "k", {"a": 1}, 300, where="t")
        self.assertEqual(c.get("k"), {"a": 1})

    def test_store_raises_on_outage(self):
        with self.assertRaises(CacheUnavailable):
            cache_store(_FakeCache(outage=True), "k", "v", 300, where="t")

    def test_delete_best_effort_never_raises(self):
        cache_delete_best_effort(_FakeCache(outage=True), "k")


def _scope(user_or_none):
    scope = Mock()
    scope.order_by.return_value = scope
    scope.first.return_value = user_or_none
    return scope


def _active_user(password_ok=True):
    return SimpleNamespace(
        pk=1,
        check_password=lambda _: password_ok,
        is_active=True,
        tenant_id=None,
        tenant=None,
    )


class LoginSerializerFailClosedTests(SimpleTestCase):
    @patch("accounts.serializers.User.objects")
    def test_lockout_check_outage_refuses_login(self, user_objects):
        user_objects.filter.return_value = _scope(_active_user(password_ok=True))
        with patch("accounts.serializers.cache_counter",
                   side_effect=CacheUnavailable("down")):
            s = LoginSerializer(data={"identifier": "u@example.com", "password": "secret123"})
            self.assertFalse(s.is_valid())
        self.assertIn("temporarily unavailable", str(s.errors))

    @patch("accounts.serializers.User.objects")
    def test_failed_password_with_outage_refuses_instead_of_invalid_credentials(
            self, user_objects):
        user_objects.filter.return_value = _scope(_active_user(password_ok=False))
        with patch("accounts.serializers.cache_incr_fixed_window",
                   side_effect=CacheUnavailable("down")):
            s = LoginSerializer(data={"identifier": "u@example.com", "password": "wrong"})
            self.assertFalse(s.is_valid())
        self.assertIn("temporarily unavailable", str(s.errors))


class MfaLockoutFailClosedTests(SimpleTestCase):
    def test_check_raises_on_outage(self):
        from accounts.mfa_views import _check_mfa_lockout
        with patch("accounts.mfa_views.cache", _FakeCache(outage=True)):
            with self.assertRaises(CacheUnavailable):
                _check_mfa_lockout(1)

    def test_replay_treated_as_replay_on_outage(self):
        from accounts.mfa_views import _is_totp_replay
        with patch("accounts.mfa_views.cache", _FakeCache(outage=True)):
            self.assertTrue(_is_totp_replay(1, "123456"))

    def test_increment_raises_on_outage(self):
        from accounts.mfa_views import _increment_mfa_failure
        with patch("accounts.mfa_views.cache", _FakeCache(outage=True)):
            with self.assertRaises(CacheUnavailable):
                _increment_mfa_failure(1)

    def test_check_not_locked_when_absent(self):
        from accounts.mfa_views import _check_mfa_lockout
        with patch("accounts.mfa_views.cache", _FakeCache()):
            self.assertFalse(_check_mfa_lockout(1))


class CashoutLockoutFailClosedTests(SimpleTestCase):
    def test_confirm_refuses_when_cache_down(self):
        from accounts.driver_service import CashoutError, confirm_cashout
        with patch("accounts.driver_service.cache_counter",
                   side_effect=CacheUnavailable("down")):
            with self.assertRaises(CashoutError) as ctx:
                confirm_cashout("123456", tenant_id=1, actor_user_id=9)
        self.assertEqual(ctx.exception.code, "service_unavailable")


class OtpRecipientGuardFailClosedTests(SimpleTestCase):
    def test_guard_returns_503_when_cache_down(self):
        from accounts.views import _otp_recipient_guard
        with patch("accounts.views.cache_counter",
                   side_effect=CacheUnavailable("down")):
            resp = _otp_recipient_guard("+212600000000")
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp.data["code"], "service_unavailable")

    def test_guard_cooldown_add_none_returns_503(self):
        from accounts.views import _otp_recipient_guard
        with patch("accounts.views.cache_counter", return_value=0), \
                patch("accounts.views.cache", _FakeCache(outage=True)):
            resp = _otp_recipient_guard("+212600000000")
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp.data["code"], "service_unavailable")
