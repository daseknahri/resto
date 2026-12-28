"""Kepoli next89 Track B: clock-in/rating notes + topup id.

Residual (next88 B): staff clock-in note truncated [:200] (and
a non-string note crashed .strip()); owner customer-rating
note str()-coerced and truncated [:200]; owner topup supplied
customer_id int() respelled text ("1_0" credited partner 10,
True/7.9 read as 1/7). Fresh in the rating door: score int()
read True as 1 and truncated 4.9 to 4. Real text within cap,
plain score/id only now, refused before any mutation;
absent/fitting unchanged. Wallet OFF.
"""
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, TransactionTestCase

from menu.views import (
    OwnerCustomerRatingView,
    OwnerWalletTopupView,
    StaffClockInView,
)


class Next89BClockInTests(TransactionTestCase):
    def _clock(self, data):
        req = SimpleNamespace(
            data=data,
            user=SimpleNamespace(
                id=5, username="amina",
                get_full_name=lambda: "Amina"))
        shift = SimpleNamespace(
            id=1, user_id=5, user_name="Amina",
            clock_in=datetime(2026, 12, 26, tzinfo=timezone.utc),
            clock_out=None, duration_hours=None,
            hourly_rate=None,
            note=(data.get("note") or "")
            if isinstance(data.get("note"), str) else "")
        with patch("menu.views._can_edit_tenant_order",
                   return_value=True), \
                patch("menu.models.Shift") as mock_shift:
            mock_shift.objects.filter.return_value.exists \
                .return_value = False
            mock_shift.objects.create.return_value = shift
            return StaffClockInView().post(req)

    def test_note_overlong_or_nonstring_refused(self):
        for value in ("x" * 201, 123, True, ["late"]):
            with self.subTest(value=repr(value)[:20]):
                resp = self._clock({"note": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), "bad_note")

    def test_note_fitting_proceeds(self):
        resp = self._clock({"note": "x" * 200})
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data.get("note"), "x" * 200)


class Next89BRatingTests(TransactionTestCase):
    def _rate(self, data):
        req = SimpleNamespace(
            data=data, user=SimpleNamespace(id=5),
            tenant=SimpleNamespace(id=3))
        order = SimpleNamespace(
            id=7, customer_id=9, handled_by_user_id=5,
            order_number="ORD-1")
        with patch("menu.views._can_edit_tenant_order",
                   return_value=True), \
                patch("menu.views._staff_clocked_in",
                      return_value=True), \
                patch("menu.views._customer_has_order_at_"
                      "staff_branch", return_value=True), \
                patch("menu.views.Order") as mock_order, \
                patch("accounts.models.CustomerRating") \
                as mock_cr:
            mock_order.objects.select_related.return_value \
                .filter.return_value.first.return_value = order
            mock_cr.objects.update_or_create.return_value = (
                SimpleNamespace(score=5, note="x" * 200), True)
            mock_cr.objects.filter.return_value.aggregate \
                .return_value = {"avg": 5, "cnt": 1}
            return OwnerCustomerRatingView().post(req, 7)

    def test_note_overlong_or_nonstring_refused(self):
        for value in ("x" * 201, 123, True, ["rude"]):
            with self.subTest(value=repr(value)[:20]):
                resp = self._rate({"score": 5, "note": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), "bad_note")

    def test_score_respelled_or_truncated_refused(self):
        for value in (True, 4.9, "+5", "٥", "5.0"):
            with self.subTest(value=repr(value)):
                resp = self._rate({"score": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "invalid_score")

    def test_plain_rating_proceeds(self):
        resp = self._rate({"score": "5", "note": "x" * 200})
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data.get("score"), 5)


class Next89BTopupIdTests(SimpleTestCase):
    def _topup(self, data):
        req = SimpleNamespace(
            data=data, user=SimpleNamespace(id=5),
            tenant=SimpleNamespace(id=3, schema_name="t1"))
        with patch("accounts.models.Customer") as mock_cust, \
                patch("accounts.wallet_service"
                      ".resolve_partner_customer",
                      return_value=None):
            mock_cust.objects.filter.return_value.exists \
                .return_value = False
            return OwnerWalletTopupView().post(req)

    def test_customer_id_respelled_refused(self):
        for value in ("1_0", "+7", "٧", 7.9, True, [7], 0, -3):
            with self.subTest(value=repr(value)):
                resp = self._topup(
                    {"amount": "10", "customer_id": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("detail"),
                                 "Invalid customer_id.")

    def test_customer_id_plain_proceeds_to_partner(self):
        for value in (7, "7", None):
            with self.subTest(value=repr(value)):
                resp = self._topup(
                    {"amount": "10", "customer_id": value})
                self.assertIn("linked partner",
                              resp.data.get("detail", ""))
