"""Kepoli next52 Track B: strict checkout parsers huge-value crash.

Fresh: strict_tip_amount quantize()d without a guard, so a huge
exponent tip ("1e999", a 30-digit amount) raised
decimal.InvalidOperation -- a 500 at both checkouts instead of
the invalid_tip_amount refusal. strict_redeem_points int()ed any
digit string, so a >4300-digit redeem raised ValueError the same
way. Both refuse cleanly (None); clean spellings unchanged.
Wallet OFF.
"""
from decimal import Decimal

from django.test import TransactionTestCase


class Next52BTests(TransactionTestCase):
    def test_huge_tip_refused_not_crash(self):
        from menu.order_service import strict_tip_amount

        for bad in ("1e999", "1e100", "9" * 30 + ".00",
                    10 ** 30, float("inf")):
            with self.subTest(tip=bad):
                self.assertIsNone(
                    strict_tip_amount(bad, Decimal("100.00")))
        # Clean spellings still parse; cap still applies.
        self.assertEqual(
            strict_tip_amount("10.00", Decimal("100.00")),
            Decimal("10.00"))
        self.assertEqual(
            strict_tip_amount("200.00", Decimal("100.00")),
            Decimal("100.00"))
        self.assertEqual(
            strict_tip_amount(0, Decimal("100.00")), Decimal("0"))

    def test_huge_redeem_digit_string_refused_not_crash(self):
        from menu.order_service import strict_redeem_points

        for bad in ("9" * 5000, "9" * 100, "1" + "0" * 20):
            with self.subTest(length=len(bad)):
                self.assertIsNone(strict_redeem_points(bad))
        self.assertEqual(strict_redeem_points("120"), 120)
        self.assertEqual(strict_redeem_points(120), 120)
        self.assertEqual(strict_redeem_points(None), 0)
        self.assertIsNone(strict_redeem_points(-1))
        self.assertIsNone(strict_redeem_points(1.5))
