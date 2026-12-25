"""Kepoli next67 Track B: admin strict-money plain-text strictness.

Fresh (next66 B residual lane): _strict_money_value -- the shared
door for admin wallet credits/charges, float funding, settlement
and platform settings incl. ride fare cfg -- parsed text with
Decimal(str(...)), so respelled text (underscore 1_0, exponent
1e1, Arabic-Indic/fullwidth digits) moved money / set fare cfg at
an amount never typed in plain form, while sub-cent plain text
already refused (next35). Plain decimal text only for string
money; int/float JSON numbers unchanged. Wallet OFF.
"""
from decimal import Decimal

from django.test import SimpleTestCase


class Next67BTests(SimpleTestCase):
    def test_respelled_strict_money_refused(self):
        from accounts.views import _strict_money_value

        for raw in ("1_0", "1_0.00", "1e1", "1E1", "-1_0",
                    "\u0661\u0660", "\uff11\uff10",
                    "\u0661\u0660.\u0660\u0660", "10.00\n5"):
            with self.subTest(raw=raw):
                self.assertIsNone(_strict_money_value(raw))

    def test_plain_strict_money_still_passes(self):
        from accounts.views import _strict_money_value

        self.assertEqual(_strict_money_value("10.00"), Decimal("10.00"))
        self.assertEqual(_strict_money_value(" 10.5 "), Decimal("10.50"))
        self.assertEqual(_strict_money_value("10.500"), Decimal("10.50"))
        self.assertEqual(_strict_money_value("-10.00"), Decimal("-10.00"))
        self.assertEqual(_strict_money_value(10), Decimal("10.00"))
        self.assertEqual(_strict_money_value(10.5), Decimal("10.50"))
        # Sub-cent plain text still refuses (next35 pin).
        self.assertIsNone(_strict_money_value("10.005"))
