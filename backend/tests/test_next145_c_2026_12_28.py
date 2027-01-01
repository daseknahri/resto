"""Kepoli next145 Track C: driver/payout/P1.

Fresh-eyes lead verified on base (stored-statement
lane): the drift amount reader belted respelled text
(next144), but a sub-cent / over-precision amount
("100.001", Decimal("100.001"), a 5000-digit fraction)
or a negative zero still read as a sound figure,
compared equal to the live amount (no drift flagged)
and served verbatim in the drift dict -- the write
shape is decimal_places=2. Exact 2dp plain amount
only now; garbage reads unconfigured (None, flags
as drift). The _capture_status plain-text pin is
untouched. Wallet OFF.
"""
from decimal import Decimal

from django.test import SimpleTestCase


def _amount(value):
    from menu.commission_statement import _decimal_or_none

    return _decimal_or_none(value)


class Next145CDriftAmountPrecisionTests(SimpleTestCase):
    def test_subcent_amount_reads_unconfigured(self):
        for value in ("100.001", "0.001", "-5.555",
                      "100." + "0" * 100 + "1",
                      "1." + "1" * 5000,
                      Decimal("100.001"),
                      Decimal("0.0001"),
                      100.001, 0.001):
            with self.subTest(value=repr(value)[:32]):
                self.assertIsNone(_amount(value))

    def test_negative_zero_reads_unconfigured(self):
        for value in ("-0", "-0.0", "-0.00",
                      Decimal("-0.00"), -0.0):
            with self.subTest(value=repr(value)):
                self.assertIsNone(_amount(value))

    def test_sound_amount_kept(self):
        self.assertEqual(
            _amount(Decimal("100.00")), Decimal("100.00"))
        self.assertEqual(_amount(100), Decimal("100"))
        self.assertEqual(_amount(0), Decimal("0"))
        self.assertEqual(_amount("0.00"), Decimal("0.00"))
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
