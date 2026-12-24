"""Kepoli next55 Track B: checkout option-id / reference strictness.

Carried (next54 B residual): marketplace option_ids prefetch and
the shared price_line_options int()ed any isdigit() entry, so an
Arabic-Indic id parsed onto a real option and charged its
price_delta, a >4300-digit id crashed int() as a 500, and a
string container "12" was read char-by-char as options 1+2.
Reference filters (super_category / dish) had the same isdigit
lane. Garbage now refuses as stale_options / reads as a slug
(no match) instead of mapping or crashing; clean ints and ASCII
digit strings still work. Wallet OFF.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TransactionTestCase

AR1 = "\u0661"


def _dish():
    return SimpleNamespace(name="Soup", slug="soup")


def _options():
    opt = SimpleNamespace(id=1, name="Extra", price_delta=Decimal("5.00"),
                          dish=SimpleNamespace(slug="soup"))
    opt2 = SimpleNamespace(id=2, name="Big", price_delta=Decimal("7.00"),
                           dish=SimpleNamespace(slug="soup"))
    return {1: opt, 2: opt2}


class Next55BTests(TransactionTestCase):
    def _price(self, option_ids):
        from menu.order_service import price_line_options

        with patch("menu.views._validate_option_group_selections",
                   return_value=None):
            return price_line_options(_dish(), option_ids, _options(),
                                      Decimal("10.00"))

    def test_garbage_option_ids_refused_not_charged(self):
        for bad in ("12", 12, {"1": 1}, [AR1], ["9" * 5000], [1.9],
                    [True], [0], [-1], [2 ** 63], [None], ["x"],
                    [1, AR1]):
            with self.subTest(option_ids=str(bad)[:30]):
                unit, snapshots, err = self._price(bad)
                self.assertIsNone(unit)
                self.assertIsNone(snapshots)
                self.assertEqual(err["code"], "stale_options")

    def test_clean_option_ids_still_price(self):
        unit, snapshots, err = self._price([1, "2", 1])
        self.assertIsNone(err)
        self.assertEqual(unit, Decimal("22.00"))
        self.assertEqual([s["id"] for s in snapshots], [1, 2])
        unit, snapshots, err = self._price([])
        self.assertIsNone(err)
        self.assertEqual(unit, Decimal("10.00"))

    def test_reference_filter_garbage_reads_as_slug(self):
        from menu.views import _filter_by_reference

        for raw, kwargs in (
                ("12", {"super_category_id": 12}),
                (AR1, {"super_category__slug": AR1}),
                ("9" * 5000, {"super_category__slug": "9" * 5000}),
                ("9" * 19, {"super_category__slug": "9" * 19}),
                ("soup", {"super_category__slug": "soup"})):
            with self.subTest(raw=str(raw)[:20]):
                qs = MagicMock()
                _filter_by_reference(
                    qs, raw, id_field="super_category_id",
                    slug_field="super_category__slug")
                qs.filter.assert_called_once_with(**kwargs)

    def test_option_id_serializer_bigint_bound(self):
        from menu.views import OrderItemInputSerializer

        bad = OrderItemInputSerializer(
            data={"slug": "soup", "qty": 1, "option_ids": [2 ** 63]})
        self.assertFalse(bad.is_valid())
        good = OrderItemInputSerializer(
            data={"slug": "soup", "qty": 1, "option_ids": [1]})
        self.assertTrue(good.is_valid(), good.errors)
