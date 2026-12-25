"""Kepoli next71 Track A: stored billing money plain-text strictness.

Fresh (next70 A residual): plan_amount / invoice_amount_value parsed
stored values with Decimal(str(...)), so respelled stored text
(underscore 9_9, exponent 9.9e1, Arabic-Indic/fullwidth digits) read
as a billable plan price / collectable invoice amount never typed in
plain form, while the tender/heal doors already refuse respelled
text (next67/68). Plain decimal text only for string values;
respelled stored money is unpriced/uncollectable (0.00, heal/void
path), JSON numbers/Decimal unchanged. Wallet OFF.
"""
from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase


class Next71ATests(SimpleTestCase):
    def test_respelled_stored_money_not_billable_or_collectable(self):
        from sales.billing import invoice_amount_value, plan_amount

        for raw in ("9_9", "99.0_0", "9.9e1", "9.9E1", "٩٩", "９９",
                    "٩٩.٠٠"):
            with self.subTest(raw=raw):
                self.assertEqual(
                    plan_amount(SimpleNamespace(price_monthly=raw)),
                    Decimal("0.00"))
                self.assertEqual(
                    invoice_amount_value(raw), Decimal("0.00"))

    def test_plain_stored_money_still_passes(self):
        from sales.billing import invoice_amount_value, plan_amount

        self.assertEqual(
            plan_amount(SimpleNamespace(price_monthly="99.00")),
            Decimal("99.00"))
        self.assertEqual(
            plan_amount(SimpleNamespace(price_monthly=Decimal("149"))),
            Decimal("149"))
        self.assertEqual(invoice_amount_value(" 99.00 "), Decimal("99.00"))
        self.assertEqual(invoice_amount_value(99), Decimal("99"))
        self.assertEqual(invoice_amount_value(99.5), Decimal("99.5"))
        # Existing pins unchanged.
        self.assertEqual(invoice_amount_value(None), Decimal("0.00"))
        self.assertEqual(invoice_amount_value(True), Decimal("0.00"))
        self.assertEqual(invoice_amount_value("-5"), Decimal("0.00"))
        self.assertEqual(invoice_amount_value("abc"), Decimal("0.00"))
        self.assertEqual(
            plan_amount(SimpleNamespace(price_monthly=None)),
            Decimal("0.00"))
