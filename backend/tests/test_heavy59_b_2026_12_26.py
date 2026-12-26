"""Heavy59-B money: outbox __decimal__ decode plain cent-exact
fail-closed + flash-sale discount_pct format parity."""
from decimal import Decimal

import pytest
from django.test import SimpleTestCase

from accounts import tasks


class OutboxDecimalDecodeTests(SimpleTestCase):
    def test_plain_cent_exact_round_trip(self):
        for text in ("12.50", "0.00", "7", "-5.25", "+3.10", "1000000.99"):
            with self.subTest(text=text):
                self.assertEqual(tasks._decode_arg({"__decimal__": text}), Decimal(text))
        self.assertEqual(tasks._encode_arg(Decimal("12.50")), {"__decimal__": "12.50"})

    def test_respelled_subcent_nonfinite_huge_refused(self):
        bad = ["1e2", "1E+2", " 12.50 ", "12.345", "NaN", "Infinity", "-Infinity",
               "1_000.00", "", "12.", ".50", "999999999999999999999.99",
               "0x10", "12,50", True, False, 12.5, 12, None, ["12.50"]]
        for value in bad:
            with self.subTest(value=value):
                with pytest.raises((ValueError, TypeError)):
                    tasks._decode_arg({"__decimal__": value})

    def test_encode_refuses_nonfinite_subcent_huge(self):
        for value in (Decimal("NaN"), Decimal("Infinity"), Decimal("1.234"),
                      Decimal("999999999999999999999.99"), Decimal("1E+30")):
            with self.subTest(value=str(value)):
                with pytest.raises((ValueError, TypeError)):
                    tasks._encode_arg(value)

    def test_non_decimal_args_unchanged(self):
        self.assertEqual(tasks._decode_arg({"__decimal__": "1", "x": 2}),
                         {"__decimal__": "1", "x": 2})
        self.assertEqual(tasks._decode_arg("hi"), "hi")
        self.assertEqual(tasks._encode_arg(7), 7)


class FlashSaleDiscountFormatTests(SimpleTestCase):
    def test_format_lane_plain_cent_exact(self):
        from accounts.views import _format_flash_sale_discount
        self.assertEqual(_format_flash_sale_discount(Decimal("15.00")), "15")
        for bad in ("1e1", "12.345", "NaN", True, "999999999999999999999.99"):
            with self.subTest(bad=bad):
                self.assertEqual(_format_flash_sale_discount(bad), "0")
