"""Kepoli next72 Track C: driver_service stored-money plain-text.

Fresh (next71 C residual): driver_service._row_money /
_summary_money parsed stored values with Decimal(str(...)), so
respelled text (1_0, 1e1, Arabic-Indic/fullwidth digits) counted
as earned/owed driver money never typed in plain form, while
delivery_scale (next71) already reads respelled cash as 0.
Plain decimal text only for string values; respelled stored
money reads 0. Plain/Decimal/int/float unchanged, including a
plain negative summary balance. Wallet OFF.
"""
from decimal import Decimal

from django.test import SimpleTestCase


class Next72CTests(SimpleTestCase):
    def test_respelled_stored_money_reads_zero(self):
        from accounts.driver_service import _row_money, _summary_money

        for raw in ("1_0", "10.0_0", "1e1", "1E1", "١٠", "１０",
                    "١٠.٠٠"):
            with self.subTest(raw=raw):
                self.assertEqual(_row_money(raw), Decimal("0"))
                self.assertEqual(_summary_money(raw), Decimal("0.00"))

    def test_plain_stored_money_still_passes(self):
        from accounts.driver_service import _row_money, _summary_money

        self.assertEqual(_row_money("10.00"), Decimal("10.00"))
        self.assertEqual(_row_money(" 10.5 "), Decimal("10.5"))
        self.assertEqual(_row_money(10), Decimal("10"))
        self.assertEqual(_row_money(10.5), Decimal("10.5"))
        self.assertEqual(_row_money(Decimal("10.00")), Decimal("10.00"))
        self.assertEqual(_summary_money("10.00"), Decimal("10.00"))
        self.assertEqual(_summary_money(Decimal("10.00")), Decimal("10.00"))
        self.assertEqual(_summary_money("-5"), Decimal("-5.00"))
        # Existing pins unchanged.
        self.assertEqual(_row_money("-5"), Decimal("0"))
        self.assertEqual(_row_money("nan"), Decimal("0"))
        self.assertEqual(_row_money(True), Decimal("0"))
        self.assertEqual(_row_money(None), Decimal("0"))
        self.assertEqual(_row_money("abc"), Decimal("0"))
        self.assertEqual(_summary_money("nan"), Decimal("0.00"))
        self.assertEqual(_summary_money(True), Decimal("0.00"))
        self.assertEqual(_summary_money(None), Decimal("0.00"))
