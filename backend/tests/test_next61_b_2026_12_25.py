"""Kepoli next61 Track B: promo text refuse-overlong.

Fresh (next60 B residual): promo name/description/code truncated
at 100/200/20 on create+PATCH -- a typed code was silently
shortened (the duplicate guard then judged the truncated code, and
customers typing the full code never matched), and an overlong
name/description silently lost its tail. Bounded promo text
refuses overlong (stripped/upper length, column parity) at both
doors; at-bound text still passes. Wallet OFF.
"""
from django.test import TransactionTestCase


class Next61BTests(TransactionTestCase):
    def test_promo_text_refuses_overlong(self):
        from menu.views import _strict_promo_text

        for bound in (100, 200, 20):
            with self.subTest(bound=bound):
                self.assertIsNone(
                    _strict_promo_text("x" * (bound + 1), bound))
                self.assertEqual(
                    _strict_promo_text("x" * bound, bound),
                    "x" * bound)
                # Padded at-bound still passes (strip first, as
                # the stored value is stripped).
                self.assertEqual(
                    _strict_promo_text(
                        "  " + "x" * bound + "  ", bound),
                    "x" * bound)

    def test_promo_code_upper_and_garbage(self):
        from menu.views import _strict_promo_text

        self.assertEqual(
            _strict_promo_text(" save10 ", 20, upper=True), "SAVE10")
        self.assertIsNone(
            _strict_promo_text("x" * 21, 20, upper=True))
        # Upper-casing can expand text (sharp s -> SS): the bound
        # judges the stored (upper) length, never truncates it.
        self.assertIsNone(
            _strict_promo_text("ß" * 11, 20, upper=True))
        self.assertEqual(_strict_promo_text(None, 100), "")
        self.assertEqual(_strict_promo_text("", 100), "")
        for bad in (123, ["x"], {"v": "x"}, True):
            with self.subTest(value=str(bad)[:20]):
                self.assertIsNone(_strict_promo_text(bad, 100))
