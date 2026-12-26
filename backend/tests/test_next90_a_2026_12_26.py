"""Kepoli next90 Track A: comp reason + loyalty grant belts.

Residual (next89 A): comp reason str()-coerced and truncated
[:300] into the audited comp_reason (a list reason comped as
"['x']"). Fresh in the loyalty-grant door: delta int() respelled
text ("1_0" granted 10, True granted 1, 4.9 truncated to 4) and
the audited reason was str()-coerced/truncated [:500]. Real
text within cap / plain delta only now, refused before any
lookup/mutation; absent/fitting unchanged. Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TransactionTestCase

from menu.views import OwnerCustomerLoyaltyGrantView, StaffCompOrderItemView


class Next90ACompTests(TransactionTestCase):
    def _comp(self, data):
        req = SimpleNamespace(data=data, user=SimpleNamespace(id=5))
        with patch("menu.views._can_void_order_item",
                   return_value=True), \
                patch("menu.views._staff_clocked_in",
                      return_value=True), \
                patch("menu.views.Order") as mock_order:
            mock_order.objects.prefetch_related.return_value \
                .filter.return_value.first.return_value = None
            return StaffCompOrderItemView().post(req, 999999, 1)

    def test_reason_overlong_or_nonstring_refused(self):
        for value in ("x" * 301, 123, True, ["burnt"]):
            with self.subTest(value=repr(value)[:20]):
                resp = self._comp({"reason": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), "bad_reason")

    def test_reason_fitting_proceeds(self):
        resp = self._comp({"reason": "x" * 300})
        self.assertEqual(resp.status_code, 404, resp.data)


class Next90ALoyaltyTests(TransactionTestCase):
    def _grant(self, data):
        req = SimpleNamespace(
            data=data,
            user=SimpleNamespace(id=5, is_authenticated=True,
                                 username="amina",
                                 get_full_name=lambda: "Amina"))
        with patch("menu.views.Order") as mock_order:
            mock_order.objects.filter.return_value.exists \
                .return_value = False
            return OwnerCustomerLoyaltyGrantView().post(req, 999999)

    def test_delta_respelled_or_truncated_refused(self):
        for value in ("1_0", "+5", "٥", "5.0", True, 4.9, [5]):
            with self.subTest(value=repr(value)):
                resp = self._grant({"delta": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "invalid_delta")

    def test_reason_overlong_or_nonstring_refused(self):
        for value in ("x" * 501, 123, True, ["promo"]):
            with self.subTest(value=repr(value)[:20]):
                resp = self._grant({"delta": 5, "reason": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), "bad_reason")

    def test_plain_grant_proceeds(self):
        for value in (5, "5", -5, "-5", 0):
            with self.subTest(value=repr(value)):
                resp = self._grant(
                    {"delta": value, "reason": "x" * 500})
                self.assertEqual(resp.status_code, 404, resp.data)
                self.assertEqual(resp.data.get("code"), "no_orders")
