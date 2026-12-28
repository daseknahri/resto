"""Kepoli next90 Track B: waiter-call + customer rating belts.

Residual (next89 B): public waiter-call note str()-coerced and
truncated [:200]; table slug str()-coerced (123 read as slug
"123"). Fresh in the customer rating door: score int() read
True as 1, truncated 4.9 to 4 and respelled "+5"/non-ASCII
digits; comment str()-coerced/truncated [:1000]. Real text
within cap / plain score only now, refused before any
lookup/mutation; absent/fitting unchanged. Wallet OFF.
"""
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TransactionTestCase

from menu.models import Order
from menu.views import rate_order_in_current_schema
from menu.waiter_views import WaiterCallCreateView


class Next90BWaiterCallTests(TransactionTestCase):
    def _call(self, data):
        req = SimpleNamespace(data=data)
        table = SimpleNamespace(slug="t1", label="T1")
        call = SimpleNamespace(
            id=1, table_label="T1", table_slug="t1",
            note=data.get("note") if isinstance(
                data.get("note"), str) else "",
            status="pending",
            created_at=datetime(2026, 12, 26, tzinfo=timezone.utc))
        with patch("menu.waiter_views.TableLink") as mock_table, \
                patch("menu.waiter_views.WaiterCall") as mock_call, \
                patch("menu.waiter_views.broadcast"):
            mock_table.objects.filter.return_value.first \
                .return_value = table
            mock_call.objects.filter.return_value.order_by \
                .return_value.first.return_value = None
            mock_call.Status.PENDING = "pending"
            mock_call.objects.create.return_value = call
            return WaiterCallCreateView().post(req)

    def test_note_overlong_or_nonstring_refused(self):
        for value in ("x" * 201, 123, True, ["water"]):
            with self.subTest(value=repr(value)[:20]):
                resp = self._call({"table": "t1", "note": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), "bad_note")

    def test_table_nonstring_refused(self):
        for data in ({"table": 123}, {"table": True},
                     {"table": ["t1"]},
                     {"table_slug": 123},
                     {"table": ["t1"], "table_slug": "t1"}):
            with self.subTest(data=repr(data)):
                resp = self._call(data)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), "bad_table")

    def test_plain_call_proceeds(self):
        resp = self._call({"table": "t1", "note": "x" * 200})
        self.assertEqual(resp.status_code, 201, resp.data)


class Next90BRatingTests(TransactionTestCase):
    def _rate(self, data):
        req = SimpleNamespace(data=data, user=SimpleNamespace(id=9))
        order = SimpleNamespace(
            id=7, status=Order.Status.COMPLETED)
        rating = SimpleNamespace(
            score=5, comment="x" * 1000,
            created_at=datetime(2026, 12, 26, tzinfo=timezone.utc))
        with patch("menu.views.Order") as mock_order, \
                patch("menu.views.IsOrderOwner") as mock_owner, \
                patch("menu.views.Rating") as mock_rating:
            mock_order.objects.get.return_value = order
            mock_order.Status = Order.Status
            mock_order.DoesNotExist = Order.DoesNotExist
            mock_owner.return_value.has_object_permission \
                .return_value = True
            mock_rating.objects.create.return_value = rating
            return rate_order_in_current_schema(req, "ORD-1")

    def test_score_respelled_or_truncated_refused(self):
        for value in (True, 4.9, "+5", "٥", "5.0", [5]):
            with self.subTest(value=repr(value)):
                resp = self._rate({"score": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "invalid_score")

    def test_comment_overlong_or_nonstring_refused(self):
        for value in ("x" * 1001, 123, True, ["great"]):
            with self.subTest(value=repr(value)[:20]):
                resp = self._rate({"score": 5, "comment": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), "bad_comment")

    def test_plain_rating_proceeds(self):
        resp = self._rate({"score": "5", "comment": "x" * 1000})
        self.assertEqual(resp.status_code, 201, resp.data)
