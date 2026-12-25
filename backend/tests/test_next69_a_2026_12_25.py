"""Kepoli next69 Track A: admin delivery decimal plain-text strictness.

Fresh: _strict_admin_delivery_decimal (next61) refused underscore /
non-ASCII text but Decimal() still coerced exponent text (1e1,
1.05e1), so an admin delivery fee / commission / marketplace
fraction was set at a value never typed in plain form, while
record-payment tender and heal-invoice already refuse respelled
text (next67/68). Plain decimal text only for string values;
JSON numbers and trailing-zero 10.500 unchanged. Wallet OFF.
"""
from decimal import Decimal

from django.test import SimpleTestCase


class Next69ATests(SimpleTestCase):
    def test_exponent_admin_delivery_decimal_refused(self):
        from sales.views import _strict_admin_delivery_decimal

        for bad in ("1e1", "1E1", "1.05e1", "10e0", "+1e1",
                    "1e-2", "0.15e0", " 1e1 "):
            with self.subTest(value=bad):
                self.assertIsNone(_strict_admin_delivery_decimal(
                    bad, Decimal("999999.99")))
        # Marketplace fraction bound is 1: 1.5e-1 must not land
        # inside the allowed range via exponent respelling.
        self.assertIsNone(_strict_admin_delivery_decimal(
            "1.5e-1", Decimal("1")))

    def test_plain_admin_delivery_decimal_still_passes(self):
        from sales.views import _strict_admin_delivery_decimal

        self.assertEqual(
            _strict_admin_delivery_decimal("10.00", Decimal("999999.99")),
            Decimal("10.00"))
        self.assertEqual(
            _strict_admin_delivery_decimal(" 10.5 ", Decimal("100")),
            Decimal("10.50"))
        self.assertEqual(
            _strict_admin_delivery_decimal("10.500", Decimal("100")),
            Decimal("10.50"))
        self.assertEqual(
            _strict_admin_delivery_decimal("0.15", Decimal("1")),
            Decimal("0.15"))
        self.assertEqual(
            _strict_admin_delivery_decimal(10, Decimal("100")),
            Decimal("10.00"))
        self.assertEqual(
            _strict_admin_delivery_decimal(10.5, Decimal("100")),
            Decimal("10.50"))
        # Sub-cent plain text still refuses (next61 pin).
        self.assertIsNone(_strict_admin_delivery_decimal(
            "10.005", Decimal("999999.99")))
