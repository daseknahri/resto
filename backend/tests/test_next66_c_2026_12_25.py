"""Kepoli next66 Track C: payout cfg money plain-text strictness.

Carried (next65 C residual): delivery_config _money/_cfg_money
parsed cfg text with Decimal(str(...)).quantize(HALF_UP), so
respelled cfg -- underscore (2_0 min payout), exponent (1e1),
Arabic-Indic digits -- and sub-cent text (20.005) silently moved
driver min-payout / return-pct to a rounded value never typed in
plain exact form, while _as_float/_as_int beside them require
plain text (next65/next15). Respelled/sub-cent string cfg falls
back to the flagged default (or zero for _money); plain text,
int/float and computed Decimal quantize unchanged. Wallet OFF.
"""
from decimal import Decimal

from django.test import TransactionTestCase


class Next66CTests(TransactionTestCase):
    def test_respelled_cfg_money_defaults(self):
        from accounts.delivery_config import (
            driver_min_payout, return_payout_pct)

        self.assertEqual(
            driver_min_payout({"driver_min_payout": "2_0"}),
            Decimal("10.00"))
        self.assertEqual(
            driver_min_payout({"driver_min_payout": "2e1"}),
            Decimal("10.00"))
        self.assertEqual(
            driver_min_payout({"driver_min_payout": "\u0662\u0660"}),
            Decimal("10.00"))
        self.assertEqual(
            return_payout_pct({"return_payout_pct": "7_5"}),
            Decimal("50.00"))
        self.assertEqual(
            return_payout_pct({"return_payout_pct": "\uff17\uff15"}),
            Decimal("50.00"))

    def test_subcent_cfg_money_text_defaults_not_rounded(self):
        from accounts.delivery_config import (
            driver_min_payout, return_payout_pct)

        self.assertEqual(
            driver_min_payout({"driver_min_payout": "20.005"}),
            Decimal("10.00"))
        self.assertEqual(
            return_payout_pct({"return_payout_pct": "75.005"}),
            Decimal("50.00"))

    def test_plain_cfg_money_still_passes(self):
        from accounts.delivery_config import (
            driver_min_payout, effective_payout, return_payout_pct)

        self.assertEqual(
            driver_min_payout({"driver_min_payout": "20.50"}),
            Decimal("20.50"))
        self.assertEqual(
            driver_min_payout({"driver_min_payout": " 20.5 "}),
            Decimal("20.50"))
        self.assertEqual(
            driver_min_payout({"driver_min_payout": 20}),
            Decimal("20.00"))
        self.assertEqual(
            return_payout_pct({"return_payout_pct": "75"}),
            Decimal("75.00"))
        # Computed Decimal payout still quantizes (internal math,
        # not typed cfg text).
        self.assertEqual(
            effective_payout(Decimal("20.005"),
                             {"driver_min_payout": "10"}),
            Decimal("20.01"))
