"""Kepoli next62 Track A: delivery radius strictness.

Fresh (next61 A residual): both delivery_radius_km doors (owner
PATCH and admin tenant-delivery PATCH) parsed with float(), so
underscore text ("1_0" -> 10 km), non-ASCII digit text and
exponent text silently became a radius the operator never typed
-- the garbage-text family next61 closed for the decimal fields
beside it. Refuse garbage, never coerce; plain numbers in
[0, 100] still parse. Wallet OFF.
"""
from django.test import TransactionTestCase


class Next62ATests(TransactionTestCase):
    def test_radius_garbage_text_refused(self):
        from tenancy.delivery_pricing import _strict_delivery_radius_km

        for bad in ("1_0", "٥", "٥.٥", "inf", "-inf", "nan",
                    "10,5", "5e1", "0x10", "", "abc", "5 km",
                    True, False, [5], {"v": 5}, None):
            with self.subTest(value=str(bad)[:20]):
                self.assertIsNone(_strict_delivery_radius_km(bad))

    def test_radius_bounds_and_plain_numbers(self):
        from tenancy.delivery_pricing import _strict_delivery_radius_km

        for bad in (-1, "-0.5", 100.01, "100.001",
                    float("nan"), float("inf"), float("-inf")):
            with self.subTest(value=str(bad)[:20]):
                self.assertIsNone(_strict_delivery_radius_km(bad))
        self.assertEqual(_strict_delivery_radius_km(0), 0.0)
        self.assertEqual(_strict_delivery_radius_km("0"), 0.0)
        self.assertEqual(_strict_delivery_radius_km(5), 5.0)
        self.assertEqual(_strict_delivery_radius_km(" 5.5 "), 5.5)
        self.assertEqual(_strict_delivery_radius_km("0.25"), 0.25)
        self.assertEqual(_strict_delivery_radius_km(100), 100.0)
        self.assertEqual(_strict_delivery_radius_km("100.00"), 100.0)
