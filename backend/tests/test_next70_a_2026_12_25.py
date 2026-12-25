"""Kepoli next70 Track A: sales paging int plain-text strictness.

Fresh (next69 A residual): _parse_positive_int parsed limit/page/
page_size text with int(), so respelled text (underscore 1_0,
Arabic-Indic/fullwidth digits) paged at a number never typed in
plain form, while settings-import _int and profile strict-int
already refuse respelled text. Plain ASCII integer text only;
respelled falls back to the existing default, clamps unchanged.
Wallet OFF.
"""
from django.test import SimpleTestCase


class Next70ATests(SimpleTestCase):
    def test_respelled_paging_int_falls_back_to_default(self):
        from sales.views import _parse_positive_int

        for bad in ("1_0", "2_5", "١٠", "１０", "1٠", "+1_0", "-1_0"):
            with self.subTest(value=bad):
                self.assertEqual(
                    _parse_positive_int(bad, default=30, max_value=200), 30)

    def test_plain_paging_int_still_passes(self):
        from sales.views import _parse_positive_int

        self.assertEqual(_parse_positive_int("10", default=30), 10)
        self.assertEqual(_parse_positive_int(" 25 ", default=30), 25)
        self.assertEqual(_parse_positive_int("+10", default=30), 10)
        self.assertEqual(_parse_positive_int("", default=30), 30)
        self.assertEqual(_parse_positive_int(None, default=30), 30)
        self.assertEqual(_parse_positive_int("abc", default=30), 30)
        self.assertEqual(_parse_positive_int("0", default=30), 1)
        self.assertEqual(
            _parse_positive_int("999", default=30, max_value=200), 200)
