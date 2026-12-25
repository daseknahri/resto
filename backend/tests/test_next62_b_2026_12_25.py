"""Kepoli next62 Track B: platform flash-sale strictness.

Fresh (next61 B residual): flash-sale name/description had no
length bound at create/PATCH (overlong text hit the varchar
column as a 500), discount_value Decimal()-parsed underscore /
non-ASCII text and sub-cent percentages (10.005% silently
rounded by the numeric(5,2) column, 100.004 rounding into the
bound), and max_redemptions int()-parsed underscore/non-ASCII
text and accepted values past the PositiveIntegerField column.
Refuse, never coerce/round; at-bound values still pass.
Wallet OFF.
"""
from decimal import Decimal

from django.test import TransactionTestCase


class Next62BTests(TransactionTestCase):
    def test_flash_sale_text_refuses_overlong(self):
        from accounts.views import _strict_flash_sale_text

        for bound in (100, 300):
            with self.subTest(bound=bound):
                self.assertIsNone(
                    _strict_flash_sale_text("x" * (bound + 1), bound))
                self.assertEqual(
                    _strict_flash_sale_text("x" * bound, bound),
                    "x" * bound)
                self.assertEqual(
                    _strict_flash_sale_text(
                        "  " + "x" * bound + "  ", bound),
                    "x" * bound)
        self.assertEqual(_strict_flash_sale_text(None, 100), "")
        for bad in (123, ["x"], {"v": "x"}, True):
            with self.subTest(value=str(bad)[:20]):
                self.assertIsNone(_strict_flash_sale_text(bad, 100))

    def test_flash_sale_discount_and_cap_strict(self):
        from accounts.views import (
            _FLASH_SALE_MAX_REDEMPTIONS_INVALID,
            _parse_flash_sale_discount,
            _parse_flash_sale_max_redemptions,
        )

        for bad in ("10.005", "0.001", "100.004", "1_0", "١٥",
                    True, [10], {"v": 10}, "NaN", "Infinity",
                    0, "-5", "100.01", None, ""):
            with self.subTest(discount=str(bad)[:20]):
                self.assertIsNone(_parse_flash_sale_discount(bad))
        self.assertEqual(
            _parse_flash_sale_discount("15.00"), Decimal("15.00"))
        self.assertEqual(
            _parse_flash_sale_discount("0.5"), Decimal("0.50"))
        self.assertEqual(
            _parse_flash_sale_discount(100), Decimal("100.00"))

        for bad in ("1_0", "٥", "+5", "-5", "5.0", 0, -1, True,
                    2 ** 31, "2147483648", [5], {"v": 5}):
            with self.subTest(cap=str(bad)[:20]):
                self.assertIs(
                    _parse_flash_sale_max_redemptions(bad),
                    _FLASH_SALE_MAX_REDEMPTIONS_INVALID)
        self.assertIsNone(_parse_flash_sale_max_redemptions(None))
        self.assertIsNone(_parse_flash_sale_max_redemptions(""))
        self.assertEqual(_parse_flash_sale_max_redemptions(5), 5)
        self.assertEqual(_parse_flash_sale_max_redemptions("5"), 5)
        self.assertEqual(
            _parse_flash_sale_max_redemptions(2 ** 31 - 1),
            2 ** 31 - 1)
