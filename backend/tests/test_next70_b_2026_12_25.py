"""Kepoli next70 Track B: table-session pay amount plain-text.

Fresh (next69 B residual): staff pay + guest pay-wallet parsed the
amount with Decimal(str(raw)), so respelled text (underscore 1_0,
exponent 1e1, Arabic-Indic/fullwidth digits) paid a table session
at an amount never typed in plain form, while wallet-service
_money already refuses it (next69). Plain decimal text only for
string amounts via one shared helper; JSON numbers, None and
trailing-zero 10.500 unchanged. Wallet OFF.
"""
from decimal import Decimal, InvalidOperation

from django.test import SimpleTestCase


class Next70BTests(SimpleTestCase):
    def test_respelled_pay_amount_refused(self):
        from menu.table_session_views import _parse_pay_amount

        for raw in ("1_0", "1_0.00", "1e1", "1E1", "-1_0",
                    "١٠", "１０", "١٠.٠٠", True):
            with self.subTest(raw=raw):
                with self.assertRaises(InvalidOperation):
                    _parse_pay_amount(raw)

    def test_plain_pay_amount_still_passes(self):
        from menu.table_session_views import _parse_pay_amount

        self.assertEqual(_parse_pay_amount("10.00"), Decimal("10.00"))
        self.assertEqual(_parse_pay_amount(" 10.5 "), Decimal("10.5"))
        self.assertEqual(_parse_pay_amount("10.500"), Decimal("10.500"))
        self.assertEqual(_parse_pay_amount(10), Decimal("10"))
        self.assertEqual(_parse_pay_amount(10.5), Decimal("10.5"))
        self.assertIsNone(_parse_pay_amount(None))
        with self.assertRaises(InvalidOperation):
            _parse_pay_amount("abc")
        with self.assertRaises(InvalidOperation):
            _parse_pay_amount("inf")
