"""Kepoli next88 Track A: append per-line strictness + import _bool pin.

Residual (next87 A): the staff-append per-line note was
str()-coerced and truncated [:120] (a 121-char kitchen note
stored cut, 123/True/['x'] stored as text), and the sales
import _bool lanes were noted unswept. Verified on base: the
import _bool validator already refuses non-booleans pre-wipe
(pinned below, no change). Fresh in the same append door:
dish_slug str()-coerced (123/True/list looked up as text) and
qty int() respelled text ("1_0" fired 10 dishes, "+2"/Arabic
digits parsed). Real text within cap, real slug text and
plain-int qty only now, refused before any mutation; absent
note/qty keep defaults. Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from menu.models import Order
from menu.views import StaffAppendOrderItemsView


def _order():
    return SimpleNamespace(
        id=7, fulfillment_type=Order.FulfillmentType.TABLE,
        status=Order.Status.PENDING,
        payment_status=Order.PaymentStatus.UNPAID)


class Next88AAppendTests(SimpleTestCase):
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

    def test_note_overlong_or_nonstring_refused(self):
        for value in ("x" * 121, 123, True, ["no onion"],
                      {"n": 1}):
            with self.subTest(value=repr(value)[:20]):
                resp = self._append(
                    {"dish_slug": "steak", "qty": 1,
                     "note": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "invalid_items")

    def test_slug_nonstring_refused(self):
        for value in (123, True, ["steak"], {"s": 1}):
            with self.subTest(value=repr(value)[:20]):
                resp = self._append(
                    {"dish_slug": value, "qty": 1})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "invalid_items")

    def test_qty_respelled_refused(self):
        for value in ("1_0", "+2", "٢", "2.0", 2.5, True):
            with self.subTest(value=repr(value)):
                resp = self._append(
                    {"dish_slug": "steak", "qty": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "invalid_items")

    def test_plain_item_proceeds_past_validation(self):
        for item in ({"dish_slug": "steak", "qty": 1,
                      "note": "x" * 120},
                     {"dish_slug": "steak", "qty": "2"},
                     {"dish_slug": "steak"},
                     {"dish_slug": "steak", "qty": 1,
                      "note": None}):
            with self.subTest(item=repr(item)[:40]):
                resp = self._append(item)
                # Past item validation: dish lookup / later gate,
                # never the invalid_items belt.
                self.assertNotEqual(resp.data.get("code"),
                                    "invalid_items", resp.data)


class Next88AImportBoolPinTests(SimpleTestCase):
    def _validate(self, categories):
        from sales.views import _validate_settings_import_payload
        return _validate_settings_import_payload(categories, [])

    def test_import_bool_lanes_already_strict(self):
        bad_payloads = (
            [{"name": "Mains", "is_published": "false"}],
            [{"name": "Mains", "is_published": 1}],
            [{"name": "Mains", "dishes": [
                {"name": "Soup", "is_published": None}]}],
            [{"name": "Mains", "dishes": [
                {"name": "Soup", "options": [
                    {"name": "Extra", "is_required": "yes"}]}]}],
        )
        for payload in bad_payloads:
            with self.subTest(payload=repr(payload)[:50]):
                with self.assertRaises(ValueError):
                    self._validate(payload)
        with self.assertRaises(ValueError):
            from sales.views import (
                _validate_settings_import_payload)
            _validate_settings_import_payload(
                [], [{"label": "T1", "is_active": 0}])

    def test_import_real_bools_pass(self):
        self._validate([{
            "name": "Mains", "is_published": False,
            "dishes": [{"name": "Soup", "is_published": True,
                        "options": [{"name": "Extra",
                                     "is_required": False}]}]}])
