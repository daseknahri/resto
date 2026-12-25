"""Kepoli next71 Track C: delivery_scale cash money strictness.

Fresh (next70 C residual): delivery_scale._money parsed stored cash
with bare Decimal(str(...)) -- respelled text (1_0, 1e1, Arabic-
Indic/fullwidth digits) counted toward the driver cash cap, a
negative expected-cash row reduced the projected sum (widening the
hard cap), and NaN made candidate_cash > 0 false so the cap check
was skipped entirely. Mirror cash_service._row_money plus plain-
text: only finite positive plain money counts; drift reads 0.
Wallet OFF.
"""
from decimal import Decimal

from django.test import SimpleTestCase


class Next71CTests(SimpleTestCase):
    def test_drift_cash_money_reads_zero(self):
        from accounts.delivery_scale import _money

        for raw in ("1_0", "10.0_0", "1e1", "١٠", "１０", "-5",
                    "nan", "inf", "-inf", float("nan"), float("inf"),
                    True, [10], {"a": 1}, "abc", None, ""):
            with self.subTest(raw=raw):
                self.assertEqual(_money(raw), Decimal("0.00"))

    def test_plain_cash_money_still_passes(self):
        from accounts.delivery_scale import _money

        self.assertEqual(_money("10.00"), Decimal("10.00"))
        self.assertEqual(_money(" 10.5 "), Decimal("10.5"))
        self.assertEqual(_money(10), Decimal("10"))
        self.assertEqual(_money(10.5), Decimal("10.5"))
        self.assertEqual(_money(Decimal("10.00")), Decimal("10.00"))
        self.assertEqual(_money(0), Decimal("0.00"))
