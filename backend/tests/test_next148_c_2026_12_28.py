"""Kepoli next148 Track C: driver/payout/P1.

Fresh-eyes lead verified on base (stored-statement
lane): clean_per_currency re-cleans merged duplicate
buckets through the money/count caps (next147), but the
live compute_statement sums per-currency buckets from
rows without re-cleaning the sums -- two at-cap rows
summed past the money cap (2 x 10**15) in the served
per_currency/summary (and froze that way at issue, only
to read zero on the frozen read), and a row net_payout
computed past the negative cap served verbatim.
Computed bucket/summary figures and row net_payout
re-clean through the sibling caps now; garbage reads
zero, a sound sum and a single at-cap row kept. The
sub-precision rate pin (0.125, next138) and the
_capture_status plain decimal text pin are untouched.
Frozen tip_amount column not touched (migration eye
decision). Wallet OFF.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase


def _row(**over):
    row = SimpleNamespace(
        id=1, order_number="A-1", created_at=None,
        customer_name="Karim", total=Decimal("100.00"),
        delivery_fee=Decimal("0.00"),
        commission_amount=Decimal("10.00"),
        commission_captured=Decimal("10.00"),
        tip_amount=Decimal("0.00"), currency="MAD",
        status="completed", payment_status="paid",
        commission_rate_applied=Decimal("0.10"))
    for key, value in over.items():
        setattr(row, key, value)
    return row


class _FakeQS:
    def __init__(self, rows):
        self._rows = rows

    def filter(self, **kwargs):
        return self

    def order_by(self, *args):
        return self

    def only(self, *args):
        return self

    def __iter__(self):
        return iter(self._rows)


def _compute(rows):
    from menu import commission_statement as cs

    fake_order = SimpleNamespace(
        Source=SimpleNamespace(MARKETPLACE="marketplace"),
        objects=SimpleNamespace(
            filter=lambda **kwargs: _FakeQS(rows)))
    with patch.object(cs, "_order_model",
                      return_value=fake_order):
        return cs.compute_statement(None, 2026, 12)


class Next148CComputedSumCapTests(SimpleTestCase):
    def test_summed_bucket_over_cap_reads_zero(self):
        cap = Decimal(10 ** 15)
        result = _compute([
            _row(id=1, total=cap,
                 delivery_fee=Decimal(6 * 10 ** 14),
                 commission_amount=Decimal("0.00"),
                 commission_captured=Decimal("0.00")),
            _row(id=2, total=cap,
                 delivery_fee=Decimal(6 * 10 ** 14),
                 commission_amount=Decimal("0.00"),
                 commission_captured=Decimal("0.00"))])
        bucket = result["per_currency"][0]
        self.assertEqual(bucket["total_revenue"], 0.0)
        self.assertEqual(
            bucket["total_delivery_fees"], 0.0)
        self.assertEqual(
            result["summary"]["total_revenue"], 0.0)
        self.assertEqual(bucket["order_count"], 2)

    def test_row_net_payout_past_cap_reads_zero(self):
        cap = Decimal(10 ** 15)
        result = _compute([_row(
            total=Decimal("0.00"), delivery_fee=cap,
            commission_amount=cap,
            commission_captured=Decimal("0.00"),
            tip_amount=cap)])
        self.assertEqual(
            result["orders_data"][0]["net_payout"], 0.0)

    def test_sound_sums_and_pins_kept(self):
        from menu.commission_statement import (
            _capture_status, _clean_rate)

        result = _compute([
            _row(id=1, total=Decimal("100.10")),
            _row(id=2, total=Decimal("50.20"),
                 commission_amount=Decimal("5.02"),
                 commission_captured=Decimal("5.02"))])
        bucket = result["per_currency"][0]
        self.assertEqual(bucket["order_count"], 2)
        self.assertEqual(bucket["total_revenue"], 150.30)
        self.assertEqual(
            result["summary"]["total_revenue"], 150.30)
        self.assertEqual(
            result["orders_data"][0]["net_payout"], 90.10)
        # Single at-cap row kept.
        result = _compute([_row(
            total=Decimal(10 ** 15),
            commission_amount=Decimal("0.00"),
            commission_captured=Decimal("0.00"))])
        self.assertEqual(
            result["per_currency"][0]["total_revenue"],
            float(10 ** 15))
        # Sub-precision rate pin kept (next138: 0.125).
        self.assertEqual(
            _clean_rate(Decimal("0.125")), 0.125)
        # _capture_status plain decimal text pin kept.
        self.assertEqual(
            _capture_status("10.00", "10.00"), "captured")
        self.assertEqual(
            _capture_status("5", "10.00"), "partial")
