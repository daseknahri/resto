"""W11-C (no-PG): R11-M3 seat-split allocation helper + R11-M5 shared-base
contract, as pure unit tests (no DB).

_allocate_seat_payables is pure arithmetic, so it is tested directly.
_recompute_order_totals is exercised with a stub order (a SimpleNamespace
items manager) so the "compute the base once" return contract is pinned
without Postgres: it returns the non-voided/non-comped food sum.
"""
from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase

from menu.views import _allocate_seat_payables, _recompute_order_totals

D = Decimal


def _alloc(seat_foods, total, **kw):
    return _allocate_seat_payables(
        [(s, D(str(f))) for s, f in seat_foods],
        total=D(str(total)),
        **{k: D(str(v)) for k, v in kw.items()},
    )


def _sum(payables):
    return sum(payables.values(), D("0"))


class AllocateSeatPayablesTests(SimpleTestCase):
    def test_chain_a_promo_split(self):
        """Chain A: 2x30 food, promo -10, tip 0 -> 25.00 + 25.00, sum 50.00."""
        out = _alloc([(1, "30"), (2, "30")], "50", promo="10")
        self.assertEqual(out, {1: D("25.00"), 2: D("25.00")})
        self.assertEqual(_sum(out), D("50.00"))

    def test_chain_b_ui_leg(self):
        """Chain B: food 130, promo -10, tip +13 -> 66.50 + 66.50, sum 133.00."""
        out = _alloc([(1, "65"), (2, "65")], "133", promo="10", tip="13")
        self.assertEqual(out, {1: D("66.50"), 2: D("66.50")})
        self.assertEqual(_sum(out), D("133.00"))

    def test_remainder_goes_to_largest_seat(self):
        """Food 10/40/10, promo 7, total 53: the two 10-food seats quantize
        to 8.83 each, so the largest seat (seat 2, food 40) takes 35.34 --
        not its raw 35.33 -- and the sum is exactly 53.00. A
        remainder-to-first implementation would give seat 1 the 35.34."""
        out = _alloc([(1, "10"), (2, "40"), (3, "10")], "53", promo="7")
        self.assertEqual(out[1], D("8.83"))
        self.assertEqual(out[2], D("35.34"))
        self.assertEqual(out[3], D("8.83"))
        self.assertEqual(_sum(out), D("53.00"))

    def test_tie_remainder_goes_to_lowest_seat(self):
        """Food 10/10/10, promo 10, total 20: each raw share is 6.666...,
        so two seats quantize to 6.67 and the tied-largest seat with the
        lowest number (seat 1) takes 6.66. Sum is exactly 20.00."""
        out = _alloc([(1, "10"), (2, "10"), (3, "10")], "20", promo="10")
        self.assertEqual(out, {1: D("6.66"), 2: D("6.67"), 3: D("6.67")})
        self.assertEqual(_sum(out), D("20.00"))

    def test_no_adjustments_payable_equals_subtotal(self):
        """Regression: with no promo/tip/loyalty/fee, payable == subtotal."""
        out = _alloc([(1, "40"), (2, "60")], "100")
        self.assertEqual(out, {1: D("40.00"), 2: D("60.00")})

    def test_single_seat_bills_whole_total(self):
        """One seat bills the whole order total (incl. adjustments)."""
        out = _alloc([(1, "80")], "70", promo="10")
        self.assertEqual(out, {1: D("70.00")})

    def test_zero_food_seats_split_equally(self):
        """All-comped (0-food) seats split the remaining total equally:
        tip 10 over two seats -> 5.00 + 5.00."""
        out = _alloc([(1, "0"), (2, "0")], "10", tip="10")
        self.assertEqual(out, {1: D("5.00"), 2: D("5.00")})

    def test_loyalty_and_delivery_fee_shares(self):
        """Promo 10 + loyalty 5 + tip 10 + fee 5 on food 50/50, total 100:
        each seat is 50 - 5 - 2.50 + 5 + 2.50 = 50.00."""
        out = _alloc([(1, "50"), (2, "50")], "100",
                     promo="10", loyalty="5", tip="10", delivery_fee="5")
        self.assertEqual(out, {1: D("50.00"), 2: D("50.00")})

    def test_empty_seats(self):
        self.assertEqual(_alloc([], "0"), {})


class RecomputeOrderTotalsReturnTests(SimpleTestCase):
    def _stub_order(self, items, **kw):
        ns_items = [SimpleNamespace(subtotal=D(str(s)), is_voided=v, is_comped=c)
                    for s, v, c in items]
        return SimpleNamespace(
            items=SimpleNamespace(all=lambda: ns_items),
            promotion_discount=D(str(kw.get("promo", "0"))),
            loyalty_discount=D(str(kw.get("loyalty", "0"))),
            delivery_fee=D(str(kw.get("fee", "0"))),
            tip_amount=D(str(kw.get("tip", "0"))),
            total=None,
        )

    def test_returns_non_voided_non_comped_food_sum(self):
        """R11-M5 contract: the returned base excludes BOTH voided and
        comped lines (live 40 only), and total still follows the same
        formula (40 - 10 promo + 5 tip = 35.00)."""
        order = self._stub_order(
            [("40", False, False), ("60", False, True), ("25", True, False)],
            promo="10", tip="5")
        base = _recompute_order_totals(order)
        self.assertEqual(base, D("40"))
        self.assertEqual(order.total, D("35.00"))
