"""Kepoli next60 Track B: promo decimal sub-cent refusal.

Fresh: _strict_promo_decimal quantize()d raw input, so a sub-cent
discount/min-order the owner typed (10.005 -> 10.00, 10.015 ->
10.02, 999999.991 -> 999999.99 inside the bound check) was
silently repriced instead of refused -- the sub-cent family
next33-36/52 closed at other money doors, missed at the promo
door. Decimal() also silently accepted underscore / non-ASCII
digit text ("1_0.00", Arabic-Indic digits) as money. Sub-cent
and garbage-text money refuse (None -> existing 400); exact-cent
values still parse. Wallet OFF.
"""
from decimal import Decimal

from django.test import TransactionTestCase


class Next60BTests(TransactionTestCase):
    def test_promo_decimal_subcent_refused(self):
        from menu.views import _strict_promo_decimal

        for bad in ("10.005", "10.015", "0.001", "999999.991",
                    10.005, "10.0001", "-1.005"):
            with self.subTest(value=bad):
                self.assertIsNone(_strict_promo_decimal(bad))

    def test_promo_decimal_garbage_text_refused_clean_parses(self):
        from menu.views import _strict_promo_decimal

        for bad in ("1_0.00", "١٠.٠٠", "10,00", "NaN", "Infinity",
                    True, [10], {"v": 10}, None, "", "abc"):
            with self.subTest(value=str(bad)[:20]):
                self.assertIsNone(_strict_promo_decimal(bad))
        self.assertEqual(
            _strict_promo_decimal("10.00"), Decimal("10.00"))
        self.assertEqual(
            _strict_promo_decimal("10.5"), Decimal("10.50"))
        self.assertEqual(_strict_promo_decimal(10), Decimal("10.00"))
        self.assertEqual(
            _strict_promo_decimal(" 10.25 "), Decimal("10.25"))
        self.assertEqual(
            _strict_promo_decimal("0"), Decimal("0.00"))
