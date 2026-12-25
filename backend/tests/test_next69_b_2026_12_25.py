"""Kepoli next69 Track B: wallet-service _money plain-text strictness.

Fresh (next68 B residual): wallet_service._money -- the service
boundary for credit/debit/float/transfer/commission/settlement/
cash amounts -- parsed text with Decimal(str(...)), so respelled
text (underscore 1_0, exponent 1e1, Arabic-Indic/fullwidth
digits) moved wallet money at an amount never typed in plain
form, while shared-wallet _amount already refuses it (next68)
and sub-cent plain text already refused here (next33). Plain
decimal text only for string amounts; int/float/Decimal/None
and trailing-zero 10.500 unchanged. Wallet OFF.
"""
from decimal import Decimal

from django.test import SimpleTestCase


class Next69BTests(SimpleTestCase):
    def test_respelled_money_refused(self):
        from accounts.wallet_service import WalletError, _money

        for raw in ("1_0", "1_0.00", "1e1", "1E1", "-1_0",
                    "\u0661\u0660", "\uff11\uff10", "\u0661\u0660.\u0660\u0660", "10.00\n5"):
            with self.subTest(raw=raw):
                with self.assertRaises(WalletError):
                    _money(raw)

    def test_plain_money_still_passes(self):
        from accounts.wallet_service import WalletError, _money

        self.assertEqual(_money("10.00"), Decimal("10.00"))
        self.assertEqual(_money(" 10.5 "), Decimal("10.50"))
        self.assertEqual(_money("10.500"), Decimal("10.50"))
        self.assertEqual(_money("-10.00"), Decimal("-10.00"))
        self.assertEqual(_money(10), Decimal("10.00"))
        self.assertEqual(_money(10.5), Decimal("10.50"))
        self.assertEqual(_money(Decimal("10.00")), Decimal("10.00"))
        self.assertEqual(_money(None), Decimal("0.00"))
        # Sub-cent plain text still refuses (next33 pin).
        with self.assertRaises(WalletError):
            _money("10.005")
