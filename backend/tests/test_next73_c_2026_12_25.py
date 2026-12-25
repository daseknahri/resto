"""Kepoli next73 Track C: cash_service stored-money plain-text.

Fresh (next72 C residual): accounts.cash_service._row_money
parsed stored cash values with Decimal(str(...)), so respelled
text (underscore 1_0, exponent 1e1, Arabic-Indic/fullwidth
digits) counted as driver cash in the FIFO oldest-outstanding
read that drives the overdue block, while driver_service
(next72) and delivery_scale (next71) already read respelled
stored money as 0. Plain decimal text only for string values;
respelled stored cash reads 0. Plain/Decimal/int/float
unchanged. Wallet OFF.
"""
from decimal import Decimal

from django.test import SimpleTestCase

RESPELLED = ("1_0", "10.0_0", "1e1", "1E1",
             "\u0661\u0660", "\uff11\uff10",
             "\u0661\u0660.\u0660\u0660")


class Next73CTests(SimpleTestCase):
    def test_respelled_stored_cash_reads_zero(self):
        from accounts.cash_service import _row_money

        for raw in RESPELLED:
            with self.subTest(raw=raw):
                self.assertEqual(_row_money(raw), Decimal("0"))

    def test_plain_stored_cash_still_passes(self):
        from accounts.cash_service import _row_money

        self.assertEqual(_row_money("10.00"), Decimal("10.00"))
        self.assertEqual(_row_money(" 10.5 "), Decimal("10.5"))
        self.assertEqual(_row_money(10), Decimal("10"))
        self.assertEqual(_row_money(10.5), Decimal("10.5"))
        self.assertEqual(_row_money(Decimal("10.00")), Decimal("10.00"))
        # Existing pins unchanged.
        self.assertEqual(_row_money("-5"), Decimal("0"))
        self.assertEqual(_row_money("nan"), Decimal("0"))
        self.assertEqual(_row_money(True), Decimal("0"))
        self.assertEqual(_row_money(None), Decimal("0"))
        self.assertEqual(_row_money("abc"), Decimal("0"))
