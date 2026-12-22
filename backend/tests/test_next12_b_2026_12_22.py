"""Kepoli next12 Track B: wallet-bonus strict targets + append loyalty.

Fresh: AdminWalletBonusView int()-coerced customer_ids -- the string
"12" iterated chars and credited customers 1 AND 2, [1.9]/[True]
truncated to customer 1; all_customers="false" bool()-coerced to
credit EVERY verified customer; note/idempotency_key str()-coerced
lists into the ledger. Strict positive-int ids (digit strings parse),
strict bool, strict text, all before any query. Wallet OFF in prod;
test env enables test money (conftest).
Carried (append loyalty): staff-appended items earned no loyalty
points -- placement awards on food subtotal, append awarded nothing,
so a linked customer under-earned and void clawback math drifted
from the food actually bought. Append now awards on the appended
food subtotal at the placement rate/tier, recorded on
order.points_earned so void/cancel clawback stays exact.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory


def _admin():
    u = MagicMock()
    u.is_authenticated = True
    u.is_superuser = True
    u.is_staff = True
    u.is_platform_admin = True
    u.id = 1
    return u


class WalletBonusStrictTests(SimpleTestCase):
    def _post(self, data):
        from accounts.views import AdminWalletBonusView

        req = APIRequestFactory().post("/api/admin/wallet/bonus/", data, format="json")
        req.user = _admin()
        with patch("accounts.models.Customer.objects") as cust:
            resp = AdminWalletBonusView.as_view()(req)
        return resp, cust

    def test_string_float_bool_ids_and_false_all_400_no_query(self):
        for data in (
            {"amount": "10.00", "customer_ids": "12"},
            {"amount": "10.00", "customer_ids": [1.9]},
            {"amount": "10.00", "customer_ids": [True]},
            {"amount": "10.00", "customer_ids": [0]},
            {"amount": "10.00", "customer_ids": [-3]},
            {"amount": "10.00", "customer_ids": {"1": 1}},
            {"amount": "10.00", "all_customers": "false",
             "idempotency_key": "k1"},
            {"amount": "10.00", "customer_ids": [1], "note": ["x"]},
            {"amount": "10.00", "customer_ids": [1],
             "idempotency_key": ["k"]},
        ):
            with self.subTest(data=data):
                resp, cust = self._post(data)
                self.assertEqual(resp.status_code, 400)
                cust.filter.assert_not_called()


class AppendLoyaltyTests(SimpleTestCase):
    def test_award_append_loyalty_points_and_record(self):
        from menu.views import _award_append_loyalty

        order = SimpleNamespace(pk=10, customer_id=7, points_earned=5)
        cfg = SimpleNamespace(
            enabled=True, points_per_unit=Decimal("1"),
            tier_enabled=False)
        customer = SimpleNamespace(
            pk=7, loyalty_points=5, lifetime_loyalty_points=5)
        with patch("menu.views.LoyaltyConfig") as cfg_m, \
                patch("accounts.models.Customer") as cust_m, \
                patch("menu.views.Order") as order_m:
            cfg_m.objects.filter.return_value.first.return_value = cfg
            cust_m.objects.select_for_update.return_value.filter.return_value.first.return_value = customer
            pts = _award_append_loyalty(order, Decimal("25.00"))
        self.assertEqual(pts, 25)
        cust_m.objects.filter.assert_called()
        order_m.objects.filter.assert_called()

    def test_award_append_loyalty_no_customer_no_config(self):
        from menu.views import _award_append_loyalty

        order = SimpleNamespace(pk=10, customer_id=None, points_earned=0)
        self.assertEqual(_award_append_loyalty(order, Decimal("25.00")), 0)
        # Mock/legacy non-int customer_id must not hit the DB
        # (integration chunk2: happy-hour mock appends).
        order_mock = SimpleNamespace(
            pk=10, customer_id=MagicMock(), points_earned=0)
        self.assertEqual(
            _award_append_loyalty(order_mock, Decimal("25.00")), 0)
        order2 = SimpleNamespace(pk=10, customer_id=7, points_earned=0)
        with patch("menu.views.LoyaltyConfig") as cfg_m:
            cfg_m.objects.filter.return_value.first.return_value = None
            self.assertEqual(
                _award_append_loyalty(order2, Decimal("25.00")), 0)
