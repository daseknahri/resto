"""Kepoli next146 Track C: driver/payout/P1.

Fresh-eyes lead verified on base (stored-statement lane):
the drift amount reader belted sub-cent/negative-zero
figures (next145), but the served statement money cleaners
still served them verbatim -- a sub-cent or negative-zero
summary/per-currency/frozen/live figure (100.001, -0.0,
Decimal("100.001")) read as sound money in the payload
and PDF. Exact 2dp only now, no negative zero; garbage
reads zero. The sub-precision rate pin (0.125, next138)
is kept. The _capture_status
plain decimal text pin is untouched for sound figures.
Frozen tip_amount column not touched (migration eye
decision). Wallet OFF.
"""
import math
from decimal import Decimal

from django.test import SimpleTestCase


class Next146CStatementMoneyPrecisionTests(SimpleTestCase):
    def test_subcent_summary_money_reads_zero(self):
        from menu.commission_statement import (
            clean_per_currency, clean_summary)

        summary = clean_summary({
            "order_count": 1, "total_revenue": 100.001,
            "total_commission": 0.001,
            "total_commission_captured": -0.0,
            "total_tips": 1.005, "net_payout": -5.555,
            "currency": "MAD"})
        self.assertEqual(summary["total_revenue"], 0.0)
        self.assertEqual(summary["total_commission"], 0.0)
        self.assertEqual(
            summary["total_commission_captured"], 0.0)
        self.assertFalse(math.copysign(
            1.0, summary["total_commission_captured"]) < 0)
        self.assertEqual(summary["total_tips"], 0.0)
        self.assertEqual(summary["net_payout"], 0.0)
        bucket = clean_per_currency([{
            "currency": "MAD", "order_count": 1,
            "total_revenue": 100.001,
            "net_payout": -0.0}])[0]
        self.assertEqual(bucket["total_revenue"], 0.0)
        self.assertFalse(
            math.copysign(1.0, bucket["net_payout"]) < 0)

    def test_subcent_frozen_live_rate_reads_zero(self):
        from menu.commission_statement import (
            _clean_frozen_money, _clean_live_money_decimal,
            _clean_rate)

        for value in (Decimal("100.001"), Decimal("-0.00"),
                      100.001, -0.0):
            with self.subTest(value=repr(value)):
                self.assertEqual(
                    _clean_frozen_money(value), 0.0)
                self.assertEqual(
                    _clean_live_money_decimal(value),
                    Decimal("0"))
        for rate in (-0.0, Decimal("-0.00")):
            with self.subTest(rate=repr(rate)):
                self.assertEqual(_clean_rate(rate), 0.0)

    def test_sound_money_and_rate_kept(self):
        from menu.commission_statement import (
            _capture_status, _clean_frozen_money,
            _clean_live_money_decimal, _clean_rate,
            clean_summary)

        summary = clean_summary({
            "order_count": 2, "total_revenue": 100.10,
            "total_commission": 10,
            "total_commission_captured": 0,
            "total_tips": 0.0, "net_payout": -5.50,
            "currency": "MAD"})
        self.assertEqual(summary["total_revenue"], 100.10)
        self.assertEqual(summary["total_commission"], 10.0)
        self.assertEqual(summary["net_payout"], -5.50)
        self.assertEqual(
            _clean_frozen_money(Decimal("100.00")), 100.0)
        self.assertEqual(
            _clean_live_money_decimal(Decimal("12.5")),
            Decimal("12.5"))
        self.assertEqual(_clean_rate(Decimal("0.10")), 0.10)
        self.assertEqual(_clean_rate(1), 1.0)
        # Sub-precision rate pin kept (next138: 0.125).
        self.assertEqual(
            _clean_rate(Decimal("0.125")), 0.125)
        self.assertEqual(_clean_rate(0), 0.0)
        # _capture_status plain decimal text pin kept.
        self.assertEqual(
            _capture_status("10.00", "10.00"), "captured")
        self.assertEqual(
            _capture_status("5", "10.00"), "partial")
