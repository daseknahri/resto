"""Kepoli next67 Track A: heal-invoice amount plain-text strictness.

Carried (next66 A residual): heal_invoice_amount parsed the admin
amount with Decimal(str(...)), so respelled text -- underscore
(9_9), exponent (1e1), Arabic-Indic/fullwidth digits -- healed an
uncollectable invoice to an amount never typed in plain form,
while sub-cent/huge plain text already refused (next32). Plain
decimal text only for string amounts; int/float JSON numbers and
trailing-zero 99.500 unchanged. Wallet OFF.
"""
from django.test import TransactionTestCase


class Next67ATests(TransactionTestCase):
    def _heal(self, amount):
        from sales.billing import heal_invoice_amount

        return heal_invoice_amount(
            999999, actor=None, amount=amount, reason="legacy drift")

    def test_respelled_heal_amount_refused(self):
        for amount in ("9_9", "9_9.00", "1e1", "1E1",
                       "\u0669\u0669", "\uff19\uff19",
                       "\u0669\u0669.\u0660\u0660", "99.00\n5"):
            with self.subTest(amount=amount):
                with self.assertRaises(ValueError) as ctx:
                    self._heal(amount)
                self.assertIn("positive decimal", str(ctx.exception))

    def test_plain_heal_amount_reaches_lookup(self):
        # Plain forms pass amount validation and fail only on the
        # missing invoice -- validation behaviour unchanged.
        for amount in ("99.00", " 99.5 ", "99.500", 99, 99.5):
            with self.subTest(amount=amount):
                with self.assertRaises(ValueError) as ctx:
                    self._heal(amount)
                self.assertIn("Invoice not found", str(ctx.exception))
