"""Kepoli next72 Track A: tiering sellable stored-price plain-text.

Fresh (next71 A residual): plan_not_sellable_reason parsed the
stored price with Decimal(str(...)), so respelled stored text
(underscore 9_9, exponent 9.9e1, Arabic-Indic/fullwidth digits)
read as sellable while plan_amount (next71) reads the same text
as 0.00 unpriced -- a sellable-but-unpriced tier every selling
surface would offer and then invoice at nothing. Plain decimal
text only for string prices; respelled stored price is
plan_unpriced. Numbers/Decimal/plain unchanged. Wallet OFF.
"""
from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase


def _plan(price):
    return SimpleNamespace(
        is_active=True, price_monthly=price,
        currency="MAD", billing_period="monthly")


class Next72ATests(SimpleTestCase):
    def test_respelled_stored_price_not_sellable(self):
        from tenancy.tiering import is_plan_sellable, plan_not_sellable_reason

        for raw in ("9_9", "99.0_0", "9.9e1", "9.9E1", "٩٩", "９９",
                    "٩٩.٠٠"):
            with self.subTest(raw=raw):
                self.assertEqual(
                    plan_not_sellable_reason(_plan(raw)), "plan_unpriced")
                self.assertFalse(is_plan_sellable(_plan(raw)))
                self.assertEqual(
                    plan_not_sellable_reason({
                        "is_active": True, "price_monthly": raw,
                        "currency": "MAD", "billing_period": "monthly"}),
                    "plan_unpriced")

    def test_plain_stored_price_still_sellable(self):
        from tenancy.tiering import plan_not_sellable_reason

        self.assertIsNone(plan_not_sellable_reason(_plan("99.00")))
        self.assertIsNone(plan_not_sellable_reason(_plan(" 99.00 ")))
        self.assertIsNone(plan_not_sellable_reason(_plan(Decimal("149"))))
        self.assertIsNone(plan_not_sellable_reason(_plan(99)))
        self.assertIsNone(plan_not_sellable_reason(_plan(99.5)))
        # Existing pins unchanged.
        self.assertEqual(
            plan_not_sellable_reason(_plan(None)), "plan_unpriced")
        self.assertEqual(
            plan_not_sellable_reason(_plan(True)), "plan_unpriced")
        self.assertEqual(
            plan_not_sellable_reason(_plan("0")), "plan_unpriced")
        self.assertEqual(
            plan_not_sellable_reason(_plan("-5")), "plan_unpriced")
        self.assertEqual(
            plan_not_sellable_reason(_plan("abc")), "plan_unpriced")
