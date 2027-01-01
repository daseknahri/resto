"""Kepoli next144 Track C: driver/payout/P1.

Fresh-eyes lead verified on base (stored-statement
lane): the drift check's amount reader coerced stored
figures through Decimal(str(...)), so a respelled
string amount ("1e3", " 12.50 ", "+12.50", huge) read
as a sound figure, compared equal to the live amount
(no drift flagged) and served verbatim in the drift
dict. Plain finite amount only now (Decimal/int/float
or plain decimal text, the sibling money cap);
garbage reads unconfigured (None, flags as drift).
The _capture_status plain-text pin is untouched.
Wallet OFF.
"""
from decimal import Decimal

from django.test import SimpleTestCase


def _amount(value):
    from menu.commission_statement import _decimal_or_none

    return _decimal_or_none(value)


class Next144CDriftAmountTests(SimpleTestCase):
    def test_respelled_amount_reads_unconfigured(self):
        for value in ("1e3", "1E3", " 12.50 ", "+12.50",
                      "012.50", "12.", ".5", "NaN",
                      "Infinity", "-Infinity", "abc",
                      "1,000.00", "9" * 40,
                      "9" * 40 + ".00", True, False,
                      None, [12], {"a": 1},
                      float("nan"), float("inf"),
                      10 ** 16, Decimal("1E+16"),
                      Decimal("NaN")):
            with self.subTest(value=repr(value)[:32]):
                self.assertIsNone(_amount(value))

    def test_sound_amount_kept(self):
        self.assertEqual(
            _amount(Decimal("100.00")), Decimal("100.00"))
        self.assertEqual(_amount(100), Decimal("100"))
        self.assertEqual(_amount(0), Decimal("0"))
        self.assertEqual(
            _amount("100.00"), Decimal("100.00"))
        self.assertEqual(_amount("110"), Decimal("110"))
        self.assertEqual(
            _amount("-5.50"), Decimal("-5.50"))
        self.assertEqual(
            _amount(12.5), Decimal("12.5"))
        # Scientific stored Decimal serves plain.
        self.assertEqual(
            str(_amount(Decimal("1E+3"))), "1000")
