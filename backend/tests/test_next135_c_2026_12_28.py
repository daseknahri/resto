"""Kepoli next135 Track C: driver/payout/P1.

Residual leads verified on base: frozen statement rows
serve cleaned money/created_at (next131/134) but the
live compute_statement row still float()-coerced stored
money (a respelled string/bool/NaN total served, a
garbage/None total crashed), served a garbage created_at
through .isoformat() (crash), and derived capture_status
from raw Decimal(str(...)) (garbage crashed). Live rows
now clean like frozen rows: plain finite Decimal/int/
float money only, garbage reads zero, garbage created_at
reads unconfigured (""), capture state from the cleaned
figures; summary/per_currency/net_payout follow the
cleaned row. Sound Decimal rows and the absent
captured/tip/payment pins kept. Wallet OFF.
"""
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase


def _row(**over):
    base = dict(
        id=1, order_number="ORD-1",
        created_at=datetime(2026, 6, 15, tzinfo=timezone.utc),
        customer_name="Sara", total=Decimal("110"),
        delivery_fee=Decimal("10"),
        commission_amount=Decimal("11"),
        commission_rate_applied=Decimal("0.10"),
        commission_captured=Decimal("11"),
        tip_amount=Decimal("5"), currency="MAD",
        status="completed", payment_status="paid")
    base.update(over)
    return SimpleNamespace(**base)


def _compute(row):
    from menu.commission_statement import compute_statement

    qs = MagicMock()
    qs.filter.return_value = qs
    qs.order_by.return_value = qs
    qs.only.return_value = [row]
    order_model = MagicMock()
    order_model.objects = qs
    order_model.Source.MARKETPLACE = "marketplace"
    with patch("menu.commission_statement._order_model",
               return_value=order_model):
        return compute_statement(None, 2026, 6)


class Next135CLiveMoneyTests(SimpleTestCase):
    def test_garbage_live_money_reads_zero(self):
        for field in ("total", "delivery_fee",
                      "commission_amount",
                      "commission_captured",
                      "commission_rate_applied",
                      "tip_amount"):
            for value in ("110", True, None,
                          Decimal("NaN"),
                          Decimal("Infinity"), [110],
                          10 ** 16, float("nan")):
                with self.subTest(
                        field=field,
                        value=repr(value)[:24]):
                    data = _compute(_row(**{field: value}))
                    served = data["orders_data"][0]
                    self.assertEqual(served[field], 0.0)

    def test_garbage_live_totals_follow_cleaned_row(self):
        data = _compute(_row(total="110"))
        served = data["orders_data"][0]
        self.assertEqual(served["total"], 0.0)
        self.assertEqual(
            data["summary"]["total_revenue"], 0.0)
        self.assertEqual(
            data["per_currency"][0]["total_revenue"], 0.0)
        # net = 0 - 10 delivery - 11 commission - 5 tip.
        self.assertEqual(served["net_payout"], -26.0)
        data = _compute(_row(
            commission_captured="garbage"))
        self.assertEqual(
            data["orders_data"][0]["capture_status"],
            "pending")
        data = _compute(_row(
            commission_captured="garbage",
            commission_amount=None))
        self.assertEqual(
            data["orders_data"][0]["capture_status"],
            "reversed")

    def test_garbage_live_created_at_unconfigured(self):
        for value in ("2026-06-15", None, 123, ["x"]):
            with self.subTest(value=repr(value)):
                data = _compute(_row(created_at=value))
                self.assertEqual(
                    data["orders_data"][0]["created_at"],
                    "")

    def test_sound_live_row_and_absent_pins_kept(self):
        data = _compute(_row())
        served = data["orders_data"][0]
        self.assertEqual(served["total"], 110.0)
        self.assertEqual(served["delivery_fee"], 10.0)
        self.assertEqual(served["commission_amount"], 11.0)
        self.assertEqual(served["commission_captured"], 11.0)
        self.assertEqual(
            served["commission_rate_applied"], 0.1)
        self.assertEqual(served["tip_amount"], 5.0)
        self.assertEqual(served["net_payout"], 84.0)
        self.assertEqual(served["capture_status"], "captured")
        self.assertTrue(
            served["created_at"].startswith("2026-06-15"))
        self.assertEqual(
            data["summary"]["total_revenue"], 110.0)
        row = _row()
        del row.commission_captured
        del row.tip_amount
        del row.payment_status
        served = _compute(row)["orders_data"][0]
        self.assertEqual(served["commission_captured"], 0.0)
        self.assertEqual(served["tip_amount"], 0.0)
        self.assertEqual(served["payment_status"], "")
        self.assertFalse(served["is_cod"])
        # _capture_status plain decimal text pin kept;
        # garbage figures read zero, never crash.
        from menu.commission_statement import (
            _capture_status)

        self.assertEqual(
            _capture_status("10.00", "10.00"), "captured")
        self.assertEqual(
            _capture_status("garbage", "10.00"), "pending")
        self.assertEqual(
            _capture_status(None, None), "reversed")
