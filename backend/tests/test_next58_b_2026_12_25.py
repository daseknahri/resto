"""Kepoli next58 Track B: per-line option selection count bound.

Fresh: direct checkout caps option_ids at 25 per line
(OrderItemInputSerializer max_length=25) but the shared
price_line_options -- the marketplace / staff-append lane --
accepted an unbounded distinct selection, folding every
price_delta into the unit price and building an unbounded
snapshot. Distinct selections past 25 refuse as stale_options
(duplicates still dedupe to one charge, exactly as before);
the fingerprint already keeps a 26-selection distinct from a
25-selection, so a refused replay never returns a clean order.
Wallet OFF.
"""
from decimal import Decimal
from types import SimpleNamespace

from django.test import TransactionTestCase


class Next58BTests(TransactionTestCase):
    def _dish(self):
        return SimpleNamespace(
            name="Tagine", slug="tagine",
            option_groups=SimpleNamespace(all=lambda: []))

    def _options(self, n):
        dish = self._dish()
        return dish, {
            i: SimpleNamespace(
                id=i, name=f"opt{i}", price_delta=Decimal("1.00"),
                dish=dish)
            for i in range(1, n + 1)}

    def test_option_selection_count_bounded_25(self):
        from menu.order_service import price_line_options

        dish, options = self._options(30)
        unit, snaps, err = price_line_options(
            dish, list(range(1, 26)), options, Decimal("50.00"))
        self.assertIsNone(err)
        self.assertEqual(unit, Decimal("75.00"))
        self.assertEqual(len(snaps), 25)
        # Duplicates dedupe: 26 copies of one option charge once.
        unit, snaps, err = price_line_options(
            dish, [5] * 26, options, Decimal("50.00"))
        self.assertIsNone(err)
        self.assertEqual(unit, Decimal("51.00"))
        self.assertEqual(len(snaps), 1)
        for ids in (list(range(1, 27)), list(range(1, 31)),
                    [str(i) for i in range(1, 27)]):
            with self.subTest(count=len(ids)):
                unit, snaps, err = price_line_options(
                    dish, ids, options, Decimal("50.00"))
                self.assertIsNone(unit)
                self.assertIsNone(snaps)
                self.assertEqual(err["code"], "stale_options")

    def test_fingerprint_26_selection_distinct_from_25(self):
        from menu.order_service import (
            checkout_idempotency_fingerprint as fp)

        base = {"items": [{"slug": "tagine", "qty": 1,
                           "option_ids": list(range(1, 26))}],
                "fulfillment_type": "pickup", "restaurant": "demo"}
        clean = fp(base, source="marketplace")
        over = {**base, "items": [{"slug": "tagine", "qty": 1,
                                   "option_ids": list(range(1, 27))}]}
        self.assertNotEqual(fp(over, source="marketplace"), clean)
        self.assertNotEqual(fp(over, source="direct"), clean)
