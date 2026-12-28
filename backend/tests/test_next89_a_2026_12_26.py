"""Kepoli next89 Track A: append option_ids + void/payment doors.

Residual (next88 A): append option_ids garbage silently dropped
and int() respelled text ("1_0" = option 10, "12" container read
as options 1+2, non-list container crashed); void reason and
staff-payment note str()-coerced and truncated [:120]. Fresh in
the payment door: amount Decimal(str(...)) respelled text
("1_0"/"1e1") recorded a tender never typed plain. Plain ids /
real text within cap / plain amount only now, refused before
any lookup/mutation; absent/fitting unchanged. Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, TransactionTestCase

from menu.models import Order
from menu.views import (
    StaffAppendOrderItemsView,
    StaffOrderPaymentView,
    StaffVoidOrderItemView,
)


def _order():
    return SimpleNamespace(
        id=7, fulfillment_type=Order.FulfillmentType.TABLE,
        status=Order.Status.PENDING,
        payment_status=Order.PaymentStatus.UNPAID)


class Next89AAppendOptionTests(SimpleTestCase):
    def _append(self, item):
        req = SimpleNamespace(data={"items": [item]},
                              user=SimpleNamespace(id=5))
        with patch("menu.views._can_edit_tenant_order",
                   return_value=True), \
                patch("menu.views._staff_clocked_in",
                      return_value=True), \
                patch("menu.views._access_denied_response",
                      return_value=None), \
                patch("menu.views._pending_confirm_response",
                      return_value=None), \
                patch("menu.views.Dish") as mock_dish, \
                patch("menu.views.Order") as mock_order:
            mock_dish.objects.filter.return_value \
                .select_related.return_value \
                .prefetch_related.return_value = []
            mock_order.objects.prefetch_related \
                .return_value.filter.return_value \
                .first.return_value = _order()
            mock_order.FulfillmentType = Order.FulfillmentType
            mock_order.Status = Order.Status
            mock_order.PaymentStatus = Order.PaymentStatus
            return StaffAppendOrderItemsView().post(req, 7)

    def test_option_ids_garbage_or_respelled_refused(self):
        for value in (["x"], [None], [{"a": 1}], [[1]],
                      ["1_0"], ["+2"], ["٢"], [2.5], [True],
                      [0], [-3]):
            with self.subTest(value=repr(value)):
                resp = self._append(
                    {"dish_slug": "steak", "qty": 1,
                     "option_ids": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "invalid_items")

    def test_option_ids_non_list_container_refused(self):
        for value in ("12", 5, {"a": 1}, True):
            with self.subTest(value=repr(value)):
                resp = self._append(
                    {"dish_slug": "steak", "qty": 1,
                     "option_ids": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "invalid_items")

    def test_option_ids_plain_proceeds(self):
        for value in ([1, "2"], [], None):
            with self.subTest(value=repr(value)):
                resp = self._append(
                    {"dish_slug": "steak", "qty": 1,
                     "option_ids": value})
                self.assertNotEqual(resp.data.get("code"),
                                    "invalid_items", resp.data)


class Next89AVoidPaymentTests(TransactionTestCase):
    def _void(self, data):
        req = SimpleNamespace(data=data,
                              user=SimpleNamespace(id=5))
        with patch("menu.views._can_void_order_item",
                   return_value=True), \
                patch("menu.views._staff_clocked_in",
                      return_value=True), \
                patch("menu.views.Order") as mock_order:
            mock_order.objects.prefetch_related.return_value \
                .filter.return_value.first.return_value = None
            return StaffVoidOrderItemView().post(req, 999999, 1)

    def _pay(self, data):
        req = SimpleNamespace(data=data,
                              user=SimpleNamespace(id=5))
        with patch("menu.views._can_edit_tenant_order",
                   return_value=True), \
                patch("menu.views._staff_clocked_in",
                      return_value=True), \
                patch("menu.views.Order") as mock_order:
            mock_order.objects.select_for_update.return_value \
                .prefetch_related.return_value.filter \
                .return_value.first.return_value = None
            return StaffOrderPaymentView().post(req, 999999)

    def test_void_reason_overlong_or_nonstring_refused(self):
        for value in ("x" * 121, 123, True, ["burnt"]):
            with self.subTest(value=repr(value)[:20]):
                resp = self._void({"reason": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_reason")

    def test_void_reason_fitting_proceeds(self):
        resp = self._void({"reason": "x" * 120})
        self.assertEqual(resp.status_code, 404, resp.data)

    def test_payment_note_overlong_or_nonstring_refused(self):
        for value in ("x" * 121, 123, True, ["cash"]):
            with self.subTest(value=repr(value)[:20]):
                resp = self._pay(
                    {"method": "cash", "amount": "10",
                     "note": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), "bad_note")

    def test_payment_amount_respelled_refused(self):
        for value in ("1_0", "1e1", "١٠"):
            with self.subTest(value=value):
                resp = self._pay(
                    {"method": "cash", "amount": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_amount")

    def test_payment_plain_proceeds(self):
        resp = self._pay(
            {"method": "cash", "amount": "10.50",
             "note": "x" * 120})
        self.assertEqual(resp.status_code, 404, resp.data)
