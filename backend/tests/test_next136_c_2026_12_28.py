"""Kepoli next136 Track C: driver/payout/P1.

Residual leads verified on base: statement identity was
cleaned for control/invisible text (next128) but a padded
or overlong stored order_number (>20) / customer_name
(>80) still served verbatim in live, frozen and drift
rows; and issue_statement froze rows through
datetime.fromisoformat(row created_at), so the garbage
created_at the live row now cleans to "" (next135)
crashed the freeze (a garbage order_id likewise reached
the non-null line column). Plain write shape only;
garbage identity reads unconfigured and an unfreezable
row refuses the issue cleanly. Sound rows, absent
captured/tip/payment pins and the _capture_status plain
decimal text pin kept. Wallet OFF.
"""
import contextlib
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


def _frozen(line):
    from menu.commission_statement import frozen_orders_data

    stmt = SimpleNamespace(
        lines=SimpleNamespace(all=lambda: [line]))
    return frozen_orders_data(stmt)[0]


class Next136CStatementIdentityTests(SimpleTestCase):
    def test_padded_overlong_live_identity_unconfigured(self):
        for field, values in (
                ("order_number",
                 (" ORD-1", "ORD-1 ", "O" * 21)),
                ("customer_name",
                 (" Sara", "Sara ", "S" * 81))):
            for value in values:
                with self.subTest(field=field,
                                  value=repr(value)[:24]):
                    served = _compute(
                        _row(**{field: value})
                    )["orders_data"][0]
                    self.assertEqual(served[field], "")

    def test_padded_overlong_frozen_identity_unconfigured(self):
        line = _row(
            sort_order=0, capture_status="captured",
            net_payout=Decimal("84"),
            order_number=" ORD-1", customer_name="S" * 81)
        served = _frozen(line)
        self.assertEqual(served["order_number"], "")
        self.assertEqual(served["customer_name"], "")
        line = _row(
            sort_order=0, capture_status="captured",
            net_payout=Decimal("84"),
            order_number="O" * 21, customer_name=" Sara ")
        served = _frozen(line)
        self.assertEqual(served["order_number"], "")
        self.assertEqual(served["customer_name"], "")

    def test_sound_identity_and_absent_pins_kept(self):
        served = _compute(_row())["orders_data"][0]
        self.assertEqual(served["order_number"], "ORD-1")
        self.assertEqual(served["customer_name"], "Sara")
        served = _compute(_row(
            order_number="O" * 20,
            customer_name="S" * 80))["orders_data"][0]
        self.assertEqual(served["order_number"], "O" * 20)
        self.assertEqual(served["customer_name"], "S" * 80)
        served = _compute(
            _row(customer_name=""))["orders_data"][0]
        self.assertEqual(served["customer_name"], "")
        row = _row()
        del row.commission_captured
        del row.tip_amount
        del row.payment_status
        served = _compute(row)["orders_data"][0]
        self.assertEqual(served["commission_captured"], 0.0)
        self.assertEqual(served["tip_amount"], 0.0)
        self.assertEqual(served["payment_status"], "")
        from menu.commission_statement import _capture_status

        self.assertEqual(
            _capture_status("10.00", "10.00"), "captured")


class Next136CIssueUnfreezableTests(SimpleTestCase):
    def _issue(self, orders_data, order_ids):
        from menu import commission_statement as cs

        computed = {
            "orders_data": orders_data,
            "order_ids": order_ids,
            "per_currency": [], "summary": {},
            "tz_name": "UTC"}
        with patch.object(cs, "transaction") as txn, \
                patch.object(cs, "CommissionStatement") as Stmt, \
                patch.object(
                    cs, "CommissionStatementLine") as Line, \
                patch.object(cs, "compute_statement",
                             return_value=computed):
            txn.atomic.return_value = contextlib.nullcontext()
            Stmt.Status.ISSUED = "issued"
            Stmt.objects.select_for_update.return_value \
                .filter.return_value.order_by.return_value \
                .first.return_value = None
            stmt = cs.issue_statement(
                None, 2026, 6, issued_by=42)
            return stmt, Line

    def _served_row(self, **over):
        row = {
            "order_number": "ORD-1",
            "created_at": "2026-06-15T00:00:00+00:00",
            "customer_name": "Sara", "total": 110.0,
            "delivery_fee": 10.0,
            "commission_amount": 11.0,
            "commission_captured": 11.0,
            "capture_status": "captured",
            "commission_rate_applied": 0.1,
            "net_payout": 84.0, "currency": "MAD",
            "status": "completed",
            "payment_status": "paid"}
        row.update(over)
        return row

    def test_unfreezable_row_refuses_issue(self):
        from menu.commission_statement import (
            StatementRowUnfreezable)

        for row, order_id in (
                (self._served_row(created_at=""), 1),
                (self._served_row(created_at="garbage"), 1),
                (self._served_row(created_at=None), 1),
                (self._served_row(), None),
                (self._served_row(), "1"),
                (self._served_row(), True),
        ):
            with self.subTest(row=str(row)[:40],
                              order_id=repr(order_id)):
                with self.assertRaises(
                        StatementRowUnfreezable):
                    self._issue([row], [order_id])

    def test_sound_row_still_issues(self):
        stmt, Line = self._issue([self._served_row()], [1])
        self.assertIsNotNone(stmt)
        self.assertTrue(Line.objects.bulk_create.called)
