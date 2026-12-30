"""Kepoli next134 Track C: driver/payout/P1.

Residual leads verified on base: the stored statement
issued_by was never served on GET (the tz_name/
reissue_reason lane, next133 -- the owner could not see
who issued the frozen month), and frozen_orders_data
dropped the tip_amount row shape compute_statement
serves live, so a frozen row read a different shape
than the preview row it froze. issued_meta now serves
issued_by cleaned (plain id, garbage/absent/superseded
reads unconfigured 0) and frozen rows serve tip_amount
cleaned like their sibling money (garbage/absent 0).
Drift and identity pins kept. Wallet OFF.
"""
from datetime import datetime, timezone as dt_tz
from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase


def _stmt(**over):
    stmt = SimpleNamespace(
        summary={}, per_currency=[], revision=2,
        year=2026, month=6, status="issued",
        issued_at=datetime(2026, 6, 2, tzinfo=dt_tz.utc),
        lines=SimpleNamespace(all=lambda: []))
    for key, value in over.items():
        setattr(stmt, key, value)
    return stmt


class Next134CIssuedByTests(SimpleTestCase):
    def _meta(self, **over):
        from menu.commission_statement import issued_meta

        return issued_meta(_stmt(**over))

    def test_issued_by_served_cleaned(self):
        self.assertEqual(
            self._meta(issued_by=42)["issued_by"], 42)
        self.assertEqual(
            self._meta(issued_by=1)["issued_by"], 1)
        for value in (0, -1, True, 42.0, "42", None,
                      [42], 10 ** 19):
            with self.subTest(issued_by=repr(value)):
                self.assertEqual(
                    self._meta(issued_by=value)
                    ["issued_by"], 0)
        # Absent issued_by reads unconfigured.
        self.assertEqual(self._meta()["issued_by"], 0)

    def test_issued_by_only_when_issued(self):
        meta = self._meta(status="superseded", issued_by=42)
        self.assertFalse(meta["issued"])
        self.assertEqual(meta["issued_by"], 0)
        self.assertIsNone(meta["issued_at"])

    def test_meta_pins_kept(self):
        meta = self._meta(
            issued_by=42, tz_name="Africa/Casablanca",
            reissue_reason="void corrected")
        self.assertTrue(meta["issued"])
        self.assertEqual(meta["revision"], 2)
        self.assertEqual(
            meta["tz_name"], "Africa/Casablanca")
        self.assertEqual(
            meta["reissue_reason"], "void corrected")


def _line(**over):
    base = dict(
        id=1, sort_order=0, order_number="ORD-1",
        created_at=datetime(2026, 6, 1, tzinfo=dt_tz.utc),
        customer_name="Karim", total=Decimal("100.00"),
        delivery_fee=Decimal("10.00"),
        commission_amount=Decimal("10.00"),
        commission_captured=Decimal("10.00"),
        capture_status="captured",
        commission_rate_applied=Decimal("10"),
        net_payout=Decimal("80.00"), currency="MAD",
        status="completed", payment_status="paid")
    base.update(over)
    return SimpleNamespace(**base)


class Next134CFrozenTipTests(SimpleTestCase):
    def _rows(self, lines):
        from menu.commission_statement import (
            frozen_orders_data)

        stmt = _stmt(lines=SimpleNamespace(
            all=lambda: lines))
        return frozen_orders_data(stmt)

    def test_frozen_tip_amount_served_cleaned(self):
        rows = self._rows([
            _line(tip_amount=Decimal("20.00"))])
        self.assertEqual(rows[0]["tip_amount"], 20.0)
        rows = self._rows([_line(tip_amount=5)])
        self.assertEqual(rows[0]["tip_amount"], 5.0)
        for value in ("20", True, None, Decimal("NaN"),
                      Decimal("Infinity"), [20],
                      10 ** 16):
            with self.subTest(tip=repr(value)[:24]):
                rows = self._rows([
                    _line(tip_amount=value)])
                self.assertEqual(rows[0]["tip_amount"], 0.0)
        # Absent tip (pre-shape frozen line) reads zero,
        # the commission_captured absent pin shape.
        rows = self._rows([_line()])
        self.assertEqual(rows[0]["tip_amount"], 0.0)

    def test_frozen_row_pins_kept(self):
        rows = self._rows([
            _line(tip_amount=Decimal("20.00"))])
        self.assertEqual(rows[0]["order_number"], "ORD-1")
        self.assertEqual(rows[0]["total"], 100.0)
        self.assertEqual(rows[0]["net_payout"], 80.0)
        self.assertEqual(rows[0]["currency"], "MAD")
        self.assertFalse(rows[0]["is_cod"])
