"""Kepoli next131 Track C: driver/payout/P1.

Residual leads verified on base: frozen line
sort_order/created_at read shapes and statement status
read shape on GET were unjudged -- frozen_orders_data
trusted stored line order, crashed on a garbage
created_at (string/None .isoformat) and on garbage frozen
money (float() of string/None/bool/NaN), and a statement
whose stored status was superseded/garbage was still
served as issued on GET. Plain sort_order ordering
(garbage sorts after sound lines, stable), garbage
created_at/money reads unconfigured/zero, and a present
non-issued status reads provisional (absent status keeps
the issued mock pin, next130). Wallet OFF.
"""
from datetime import date, datetime, timezone as dt_tz
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase


def _line(**over):
    row = dict(
        id=1, sort_order=0, order_number="ORD-1",
        created_at=datetime(2026, 6, 1, 12, 0,
                            tzinfo=dt_tz.utc),
        customer_name="Sara", total=Decimal("100"),
        delivery_fee=Decimal("10"),
        commission_amount=Decimal("5"),
        commission_captured=Decimal("5"),
        capture_status="captured",
        commission_rate_applied=Decimal("5"),
        net_payout=Decimal("85"), currency="MAD",
        status="completed", payment_status="paid")
    row.update(over)
    return SimpleNamespace(**row)


def _stmt(lines, **over):
    stmt = SimpleNamespace(
        summary={}, per_currency=[], revision=2,
        issued_at=datetime(2026, 6, 2, tzinfo=dt_tz.utc),
        lines=SimpleNamespace(all=lambda: list(lines)))
    for key, value in over.items():
        setattr(stmt, key, value)
    return stmt


class Next131CFrozenLineTests(SimpleTestCase):
    def test_garbage_created_at_reads_unconfigured(self):
        from menu.commission_statement import (
            frozen_orders_data)

        for value in ("2026-06-01T12:00:00+00:00", None,
                      123, True, date(2026, 6, 1),
                      ["2026-06-01"]):
            with self.subTest(created_at=repr(value)[:32]):
                served = frozen_orders_data(
                    _stmt([_line(created_at=value)]))[0]
                self.assertEqual(served["created_at"], "")

    def test_sort_order_orders_frozen_lines(self):
        from menu.commission_statement import (
            frozen_orders_data)

        lines = [
            _line(id=3, sort_order=2, order_number="ORD-3"),
            _line(id=1, sort_order=0, order_number="ORD-1"),
            _line(id=2, sort_order=1, order_number="ORD-2"),
        ]
        served = frozen_orders_data(_stmt(lines))
        self.assertEqual(
            [row["order_number"] for row in served],
            ["ORD-1", "ORD-2", "ORD-3"])
        # Duplicate sort_order: plain id breaks the tie.
        lines = [
            _line(id=9, sort_order=0, order_number="ORD-9"),
            _line(id=4, sort_order=0, order_number="ORD-4"),
        ]
        served = frozen_orders_data(_stmt(lines))
        self.assertEqual(
            [row["order_number"] for row in served],
            ["ORD-4", "ORD-9"])

    def test_garbage_sort_order_sorts_after_sound(self):
        from menu.commission_statement import (
            frozen_orders_data)

        lines = [
            _line(id=1, sort_order="0",
                  order_number="ORD-A"),
            _line(id=2, sort_order=5,
                  order_number="ORD-B"),
            _line(id=3, sort_order=True,
                  order_number="ORD-C"),
            _line(id=4, sort_order=0,
                  order_number="ORD-D"),
            _line(id=5, sort_order=-1,
                  order_number="ORD-E"),
            _line(id=6, sort_order=None,
                  order_number="ORD-F"),
            _line(id=7, sort_order=1.0,
                  order_number="ORD-G"),
        ]
        served = frozen_orders_data(_stmt(lines))
        self.assertEqual(
            [row["order_number"] for row in served],
            ["ORD-D", "ORD-B", "ORD-A", "ORD-C",
             "ORD-E", "ORD-F", "ORD-G"])

    def test_garbage_frozen_money_reads_zero(self):
        from menu.commission_statement import (
            frozen_orders_data)

        fields = ("total", "delivery_fee",
                  "commission_amount", "commission_captured",
                  "commission_rate_applied", "net_payout")
        for field in fields:
            for value in ("100", None, True,
                          float("nan"), float("inf"),
                          Decimal("NaN"),
                          Decimal("Infinity"),
                          Decimal("1e30"), [100]):
                with self.subTest(field=field,
                                  value=repr(value)[:24]):
                    served = frozen_orders_data(
                        _stmt([_line(**{field: value})]))[0]
                    self.assertEqual(served[field], 0.0)

    def test_sound_frozen_line_kept(self):
        from menu.commission_statement import (
            frozen_orders_data)

        name = "Caf\u00e9 \u200dAtlas\u200f"
        served = frozen_orders_data(_stmt([
            _line(customer_name=name)]))[0]
        self.assertEqual(served["order_number"], "ORD-1")
        self.assertEqual(
            served["created_at"],
            "2026-06-01T12:00:00+00:00")
        self.assertEqual(served["customer_name"], name)
        self.assertEqual(served["total"], 100.0)
        self.assertEqual(served["net_payout"], 85.0)
        self.assertFalse(served["is_cod"])


class Next131CStatementStatusTests(SimpleTestCase):
    def _get(self, stmt):
        from menu.views import OwnerCommissionStatementView

        view = OwnerCommissionStatementView()
        request = SimpleNamespace(
            query_params={"year": "2026", "month": "6"},
            data={}, user=SimpleNamespace(id=42),
            tenant=SimpleNamespace(
                profile=SimpleNamespace(timezone="UTC"),
                name="Bistro", slug="bistro"))
        computed = {
            "orders_data": [], "per_currency": [],
            "summary": {"order_count": 0}, "tz_name": "UTC"}
        with patch(
                "menu.commission_statement."
                "get_issued_statement",
                return_value=stmt), \
                patch("menu.commission_statement."
                      "compute_statement",
                      return_value=computed), \
                patch("menu.commission_statement."
                      "frozen_orders_data",
                      return_value=[]):
            return view.get(request)

    def test_non_issued_status_reads_provisional(self):
        for value in ("superseded", "ISSUED", "issued ",
                      "banana", "", None, 123, True,
                      "issued\u202e"):
            with self.subTest(status=repr(value)[:24]):
                resp = self._get(_stmt([], status=value))
                self.assertEqual(
                    resp.status_code, 200, resp.data)
                self.assertFalse(resp.data["issued"])
                self.assertTrue(resp.data["provisional"])

    def test_issued_and_absent_status_pins_kept(self):
        resp = self._get(_stmt([], status="issued"))
        self.assertTrue(resp.data["issued"])
        self.assertFalse(resp.data["provisional"])
        self.assertEqual(resp.data["revision"], 2)
        # Absent status: the next130 mock pin.
        resp = self._get(_stmt([]))
        self.assertTrue(resp.data["issued"])
        self.assertFalse(resp.data["provisional"])

    def test_issued_meta_status_shape(self):
        from menu.commission_statement import issued_meta

        meta = issued_meta(_stmt([], status="superseded"))
        self.assertFalse(meta["issued"])
        self.assertTrue(meta["provisional"])
        meta = issued_meta(_stmt([], status="issued"))
        self.assertTrue(meta["issued"])
        self.assertEqual(meta["revision"], 2)
        meta = issued_meta(_stmt([]))
        self.assertTrue(meta["issued"])
