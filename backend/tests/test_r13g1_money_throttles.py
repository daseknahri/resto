"""R13 M-15: the 7 pre-existing unthrottled money endpoints now declare a
per-user throttle (Phase 2 pattern: settlement endpoints throttled 30/hour).

Covered:
  - AdminWalletBonusView, AdminFundTenantView, AdminCustomerCreditView,
    AdminWalletVoucherView  -> AdminMoneyThrottle (admin_money, 30/hour)
  - OwnerWalletTopupView                -> OwnerMoneyThrottle (owner_money, 30/hour)
  - OwnerOrderMarkPaidView, StaffOrderPaymentView
                                        -> OrderPaymentThrottle (order_payment, 300/hour)

All tests are unit-level (SimpleTestCase + mocks - no real DB).
"""
from types import SimpleNamespace
from unittest.mock import MagicMock

from django.conf import settings
from django.core.cache import cache
from django.test import SimpleTestCase

from accounts.throttles import (
    AdminMoneyThrottle,
    OrderPaymentThrottle,
    OwnerMoneyThrottle,
)
from accounts.views import (
    AdminCustomerCreditView,
    AdminFundTenantView,
    AdminWalletBonusView,
    AdminWalletVoucherView,
)
from menu.views import (
    OwnerOrderMarkPaidView,
    OwnerWalletTopupView,
    StaffOrderPaymentView,
)


def _user(pk):
    u = MagicMock()
    u.is_authenticated = True
    u.pk = pk
    u.id = pk
    return u


def _request(user=None, ip="1.2.3.4"):
    # DRF get_ident reads request.headers (x-forwarded-for); a real DRF
    # request always has it, so the stub must too.
    req = SimpleNamespace(user=user, META={"REMOTE_ADDR": ip}, headers={})
    return req


class MoneyThrottleWiringTests(SimpleTestCase):
    """Each of the 7 endpoints declares its throttle class."""

    def test_admin_views_declare_admin_money_throttle(self):
        for view in (
            AdminWalletBonusView,
            AdminFundTenantView,
            AdminCustomerCreditView,
            AdminWalletVoucherView,
        ):
            self.assertIn(
                AdminMoneyThrottle, view.throttle_classes,
                msg=f"{view.__name__} must declare AdminMoneyThrottle",
            )

    def test_owner_topup_declares_owner_money_throttle(self):
        self.assertIn(OwnerMoneyThrottle, OwnerWalletTopupView.throttle_classes)

    def test_order_payment_views_declare_order_payment_throttle(self):
        for view in (OwnerOrderMarkPaidView, StaffOrderPaymentView):
            self.assertIn(
                OrderPaymentThrottle, view.throttle_classes,
                msg=f"{view.__name__} must declare OrderPaymentThrottle",
            )

    def test_scopes(self):
        self.assertEqual(AdminMoneyThrottle.scope, "admin_money")
        self.assertEqual(OwnerMoneyThrottle.scope, "owner_money")
        self.assertEqual(OrderPaymentThrottle.scope, "order_payment")

    def test_rates(self):
        rates = settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]
        self.assertEqual(rates["admin_money"], "30/hour")
        self.assertEqual(rates["owner_money"], "30/hour")
        self.assertEqual(rates["order_payment"], "300/hour")


class MoneyThrottleKeyingTests(SimpleTestCase):
    """Per-user keying: each user gets an independent bucket."""

    def test_admin_money_keys_per_user(self):
        t = AdminMoneyThrottle()
        k1 = t.get_cache_key(_request(_user(11)), view=None)
        k2 = t.get_cache_key(_request(_user(22)), view=None)
        self.assertNotEqual(k1, k2)
        self.assertIn("admin:11", k1)
        self.assertIn("admin_money", k1)

    def test_owner_money_keys_per_user(self):
        t = OwnerMoneyThrottle()
        k1 = t.get_cache_key(_request(_user(11)), view=None)
        k2 = t.get_cache_key(_request(_user(22)), view=None)
        self.assertNotEqual(k1, k2)
        self.assertIn("owner:11", k1)

    def test_order_payment_keys_per_user(self):
        t = OrderPaymentThrottle()
        k1 = t.get_cache_key(_request(_user(11)), view=None)
        k2 = t.get_cache_key(_request(_user(22)), view=None)
        self.assertNotEqual(k1, k2)
        self.assertIn("staff:11", k1)

    def test_unauthenticated_falls_back_to_ip(self):
        # A real anonymous user has pk None (a bare MagicMock would
        # auto-create a truthy pk and never take the IP branch).
        anon = SimpleNamespace(is_authenticated=False, pk=None, id=None)
        t = AdminMoneyThrottle()
        key = t.get_cache_key(_request(anon, ip="9.9.9.9"), view=None)
        self.assertIn("9.9.9.9", key)


class MoneyThrottleBehaviourTests(SimpleTestCase):
    """The 30/hour admin bucket actually trips on the 31st call."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def test_admin_money_trips_after_30(self):
        t = AdminMoneyThrottle()
        req = _request(_user(777))
        for _ in range(30):
            self.assertTrue(t.allow_request(req, view=None))
        self.assertFalse(t.allow_request(req, view=None))

    def test_admin_money_buckets_are_independent_per_user(self):
        t = AdminMoneyThrottle()
        for _ in range(30):
            self.assertTrue(t.allow_request(_request(_user(888)), view=None))
        # A different admin still has a full bucket.
        self.assertTrue(t.allow_request(_request(_user(999)), view=None))
