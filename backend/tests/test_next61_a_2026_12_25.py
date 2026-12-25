"""Kepoli next61 Track A: admin delivery-pricing strictness.

Fresh: the admin tenant-delivery PATCH quantize()d raw input, so a
sub-cent delivery fee / commission the admin typed (10.005 -> 10.00,
marketplace fraction 0.105 -> 0.10/0.11, a whole percent of platform
take) was silently repriced instead of refused -- the sub-cent
family next60 closed at the promo door, missed at this settings
door. Decimal() also accepted underscore / non-ASCII digit text,
and delivery_zone_description truncated at 200. Refuse, never
round/coerce/truncate; exact-cent values still parse. Wallet OFF.
"""
from decimal import Decimal

from django.test import TransactionTestCase


class Next61ATests(TransactionTestCase):
    def test_admin_delivery_decimal_subcent_refused(self):
        from sales.views import _strict_admin_delivery_decimal

        for bad in ("10.005", "10.015", "0.001", "999999.991",
                    10.005, "0.105", "-1.005"):
            with self.subTest(value=bad):
                self.assertIsNone(_strict_admin_delivery_decimal(
                    bad, Decimal("999999.99")))
        # Marketplace fraction bound is 1: 1.005 must not round
        # down into the allowed range.
        self.assertIsNone(_strict_admin_delivery_decimal(
            "1.005", Decimal("1")))
        self.assertIsNone(_strict_admin_delivery_decimal(
            "100.005", Decimal("100")))

    def test_admin_delivery_decimal_garbage_and_bounds(self):
        from sales.views import _strict_admin_delivery_decimal

        for bad in ("1_0.00", "١٠.٠٠", "10,00", "NaN", "Infinity",
                    True, False, [10], {"v": 10}, None, "", "abc",
                    "-0.01", "1000000.00"):
            with self.subTest(value=str(bad)[:20]):
                self.assertIsNone(_strict_admin_delivery_decimal(
                    bad, Decimal("999999.99")))
        self.assertEqual(
            _strict_admin_delivery_decimal("10.00", Decimal("999999.99")),
            Decimal("10.00"))
        self.assertEqual(
            _strict_admin_delivery_decimal(" 10.5 ", Decimal("100")),
            Decimal("10.50"))
        self.assertEqual(
            _strict_admin_delivery_decimal(0, Decimal("1")),
            Decimal("0.00"))
        self.assertEqual(
            _strict_admin_delivery_decimal("0.15", Decimal("1")),
            Decimal("0.15"))
        self.assertEqual(
            _strict_admin_delivery_decimal(
                "999999.99", Decimal("999999.99")),
            Decimal("999999.99"))
