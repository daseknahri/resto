"""Kepoli next65 Track B: checkout tip/redeem plain-text strictness.

Fresh: strict_tip_amount / compute_order_tip parsed text with
Decimal(str(...)) and strict_redeem_points int()ed any isdigit()
text, so respelled checkout values -- underscore (1_0),
exponent (1e1), Arabic-Indic/fullwidth digits -- were charged /
redeemed as amounts the customer never typed in plain form,
upstream of the money lanes that now refuse those spellings.
Plain decimal/digit text only; float/int and the subtotal cap
unchanged. Wallet OFF.
"""
from decimal import Decimal

from django.test import TransactionTestCase


class Next65BTests(TransactionTestCase):
    def test_respelled_tip_refused(self):
        from menu.order_service import strict_tip_amount

        for bad in ("1_0", "1_0.00", "1e1", "1E1",
                    "\u0661\u0660", "\uff11\uff10",
                    "\u0661\u0660.\u0660\u0660", "10.00\n5"):
            with self.subTest(value=bad):
                self.assertIsNone(
                    strict_tip_amount(bad, Decimal("50.00")))

    def test_plain_tip_still_passes(self):
        from menu.order_service import strict_tip_amount

        self.assertEqual(
            strict_tip_amount("10.00", Decimal("50.00")),
            Decimal("10.00"))
        self.assertEqual(
            strict_tip_amount(" 10.5 ", Decimal("50.00")),
            Decimal("10.50"))
        self.assertEqual(
            strict_tip_amount("+10", Decimal("50.00")),
            Decimal("10.00"))
        self.assertEqual(
            strict_tip_amount(5.5, Decimal("50.00")),
            Decimal("5.50"))
        self.assertEqual(
            strict_tip_amount("80.00", Decimal("50.00")),
            Decimal("50.00"))

    def test_respelled_redeem_refused(self):
        from menu.order_service import strict_redeem_points

        for bad in ("\u0661\u0662\u0660", "\uff11\uff12\uff10",
                    "1_20", "+120"):
            with self.subTest(value=bad):
                self.assertIsNone(strict_redeem_points(bad))
        self.assertEqual(strict_redeem_points("120"), 120)
        self.assertEqual(strict_redeem_points(" 120 "), 120)
        self.assertEqual(strict_redeem_points(120), 120)

    def test_respelled_compute_tip_is_no_tip(self):
        from menu.order_service import compute_order_tip

        for bad in ("1_0", "1e1", "\u0661\u0660"):
            with self.subTest(value=bad):
                self.assertEqual(
                    compute_order_tip(bad, Decimal("50.00")),
                    Decimal("0"))
        self.assertEqual(
            compute_order_tip("5.00", Decimal("50.00")),
            Decimal("5.00"))
