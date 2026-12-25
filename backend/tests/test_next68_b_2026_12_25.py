"""Kepoli next68 Track B: shared-wallet amount plain-text strictness.

Fresh (next67 B residual): shared_wallet._amount -- the door for
counter top-up, reversal and owner payout amounts -- parsed text
with Decimal(str(...)), so respelled text (underscore 1_0,
exponent 1e1, Arabic-Indic/fullwidth digits) moved shared-wallet
money at an amount never typed in plain form, while sub-cent
plain text already refused (next43). Plain decimal text only for
string amounts; int/float/Decimal and trailing-zero 10.500
unchanged. Wallet OFF (licence gate untouched).
"""
from decimal import Decimal

from django.test import SimpleTestCase


class Next68BTests(SimpleTestCase):
    def test_respelled_shared_amount_refused(self):
        from accounts.shared_wallet import _amount
        from accounts.wallet_service import WalletError

        for raw in ("1_0", "1_0.00", "1e1", "1E1", "-1_0",
                    "\u0661\u0660", "\uff11\uff10", "\u0661\u0660.\u0660\u0660", "10.00\n5"):
            with self.subTest(raw=raw):
                with self.assertRaises(WalletError):
                    _amount(raw)

    def test_plain_shared_amount_still_passes(self):
        from accounts.shared_wallet import _amount
        from accounts.wallet_service import WalletError

        self.assertEqual(_amount("10.00"), Decimal("10.00"))
        self.assertEqual(_amount(" 10.5 "), Decimal("10.50"))
        self.assertEqual(_amount("10.500"), Decimal("10.50"))
        self.assertEqual(_amount("-10.00"), Decimal("-10.00"))
        self.assertEqual(_amount(10), Decimal("10.00"))
        self.assertEqual(_amount(10.5), Decimal("10.50"))
        self.assertEqual(_amount(Decimal("10.00")), Decimal("10.00"))
        # Sub-cent plain text still refuses (next43 pin).
        with self.assertRaises(WalletError):
            _amount("10.005")
