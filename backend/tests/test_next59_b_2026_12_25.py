"""Kepoli next59 Track B: promo max_uses bound + guest-COD
fingerprint garbage lanes.

Fresh: _strict_promo_max_uses crashed int() on a >4300-digit
string and accepted >int32 values the PositiveIntegerField
column cannot store. _items_fingerprint (guest-COD duplicate
guard) int()-coerced raw qty/option ids (True/1.9/"2" collapsed
onto a clean cart, garbage crashed) and str()-coerced the slug
-- the next58 B residual. Garbage lanes stay distinct and never
crash; a clean request cart still matches its stored order.
Wallet OFF.
"""
from types import SimpleNamespace

from django.test import TransactionTestCase


class Next59BTests(TransactionTestCase):
    def test_promo_max_uses_bounded_int32(self):
        from menu.views import _strict_promo_max_uses

        for bad in ("9" * 5000, "9" * 20, 2 ** 31, 2 ** 63, 0, -3,
                    1.9, True, [5], "x"):
            with self.subTest(value=str(bad)[:30]):
                self.assertEqual(_strict_promo_max_uses(bad), (None, False))
        self.assertEqual(_strict_promo_max_uses(None), (None, True))
        self.assertEqual(_strict_promo_max_uses(""), (None, True))
        self.assertEqual(_strict_promo_max_uses(5), (5, True))
        self.assertEqual(_strict_promo_max_uses(" 5 "), (5, True))
        self.assertEqual(
            _strict_promo_max_uses(2 ** 31 - 1), (2 ** 31 - 1, True))

    def test_guest_cod_fingerprint_garbage_distinct_no_crash(self):
        from menu.guest_cod import _items_fingerprint as fp

        clean = [{"slug": "tagine", "qty": 2, "option_ids": [3, 1]}]
        stored = [SimpleNamespace(
            dish_slug="tagine", qty=2,
            options=[{"id": 1}, {"id": 3}])]
        # Clean request cart still matches the stored order.
        self.assertEqual(fp(clean), fp(stored))
        self.assertEqual(fp(clean), fp(
            [{"slug": "tagine", "qty": 2, "option_ids": [1, 3]}]))
        for garbage in (
                [{"slug": "tagine", "qty": True, "option_ids": [1, 3]}],
                [{"slug": "tagine", "qty": 2.0, "option_ids": [1, 3]}],
                [{"slug": "tagine", "qty": "2", "option_ids": [1, 3]}],
                [{"slug": "tagine", "qty": 0, "option_ids": [1, 3]}],
                [{"slug": "tagine", "qty": 2, "option_ids": ["1", 3]}],
                [{"slug": "tagine", "qty": 2, "option_ids": [True, 3]}],
                [{"slug": 123, "qty": 2, "option_ids": [1, 3]}],
                [{"slug": "tagine", "qty": "9" * 5000,
                  "option_ids": [1, 3]}],
                [{"slug": "tagine", "qty": 2, "option_ids": "13"}],
                [{"slug": "tagine", "qty": 2, "option_ids": 13}],
                [{"slug": "tagine", "qty": [2], "option_ids": [1, 3]}],
                ["tagine"],
                [None],
        ):
            with self.subTest(value=str(garbage)[:40]):
                self.assertNotEqual(fp(garbage), fp(clean))
        # Distinct garbage stays distinct from other garbage.
        self.assertNotEqual(
            fp([{"slug": "tagine", "qty": "2", "option_ids": []}]),
            fp([{"slug": "tagine", "qty": 2.0, "option_ids": []}]))
