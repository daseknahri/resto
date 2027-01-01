"""Kepoli next147 Track C: driver/payout/P1.

Fresh-eyes lead verified on base (stored-statement lane):
clean_per_currency merges duplicate currency buckets
(never computed, next129), but the merged sums were
served verbatim -- two at-cap buckets merged past the
money cap (2 x 10**15), a signed net_payout merged past
the negative cap, and order_count merged past its cap,
so stored garbage read as sound money in the payload
and PDF. Merged figures re-clean through the sibling
money/count caps now; garbage reads zero, a sound
duplicate merge and a single at-cap bucket kept. The
sub-precision rate pin (0.125, next138) and the
_capture_status plain decimal text pin are untouched.
Frozen tip_amount column not touched (migration eye
decision). Wallet OFF.
"""
from decimal import Decimal

from django.test import SimpleTestCase


class Next147CPerCurrencyMergeCapTests(SimpleTestCase):
    def test_merged_money_over_cap_reads_zero(self):
        from menu.commission_statement import (
            clean_per_currency)

        bucket = clean_per_currency([
            {"currency": "MAD", "order_count": 1,
             "total_revenue": 10 ** 15,
             "total_delivery_fees": 6 * 10 ** 14,
             "net_payout": -(10 ** 15)},
            {"currency": "MAD", "order_count": 1,
             "total_revenue": 10 ** 15,
             "total_delivery_fees": 6 * 10 ** 14,
             "net_payout": -(10 ** 15)}])[0]
        self.assertEqual(bucket["total_revenue"], 0.0)
        self.assertEqual(
            bucket["total_delivery_fees"], 0.0)
        self.assertEqual(bucket["net_payout"], 0.0)

    def test_merged_count_over_cap_reads_zero(self):
        from menu.commission_statement import (
            clean_per_currency)

        bucket = clean_per_currency([
            {"currency": "MAD",
             "order_count": 10 ** 9,
             "total_revenue": 100.00},
            {"currency": "MAD",
             "order_count": 10 ** 9,
             "total_revenue": 50.00}])[0]
        self.assertEqual(bucket["order_count"], 0)
        # Sound merged money in the same bucket kept.
        self.assertEqual(bucket["total_revenue"], 150.0)

    def test_sound_merge_and_pins_kept(self):
        from menu.commission_statement import (
            _capture_status, _clean_rate,
            clean_per_currency)

        # Sound duplicate merge kept (next129 pin).
        bucket = clean_per_currency([
            {"currency": "MAD", "order_count": 2,
             "total_revenue": 100.10,
             "net_payout": -5.50},
            {"currency": "MAD", "order_count": 3,
             "total_revenue": 50.20,
             "net_payout": 10.00}])[0]
        self.assertEqual(bucket["order_count"], 5)
        self.assertEqual(bucket["total_revenue"], 150.30)
        self.assertEqual(bucket["net_payout"], 4.50)
        # Single at-cap bucket kept.
        bucket = clean_per_currency([
            {"currency": "MAD", "order_count": 10 ** 9,
             "total_revenue": 10 ** 15}])[0]
        self.assertEqual(bucket["order_count"], 10 ** 9)
        self.assertEqual(
            bucket["total_revenue"], float(10 ** 15))
        # Distinct currencies never merge.
        buckets = clean_per_currency([
            {"currency": "MAD", "total_revenue": 10.00},
            {"currency": "EUR", "total_revenue": 20.00}])
        self.assertEqual(len(buckets), 2)
        # Sub-precision rate pin kept (next138: 0.125).
        self.assertEqual(
            _clean_rate(Decimal("0.125")), 0.125)
        # _capture_status plain decimal text pin kept.
        self.assertEqual(
            _capture_status("10.00", "10.00"), "captured")
        self.assertEqual(
            _capture_status("5", "10.00"), "partial")
