"""Heavy56 B money strictness: fresh stored-money lanes.

Base heavy55 integrate e6e9fca0. Disjoint from heavy49-55-B and
next78 (profile email / HappyHour days / radius):

1. menu/views void/comp paid-cash guards, transfer/merge source
   payment guard, void/comp refund inputs, staff-pay order total /
   existing-payment equality / wallet-paid increment, list ledger
   batch sums + _safe_ledger, owner-list outstanding wallet leg,
   _order_payment_methods, checkout promo-strip wallet recheck,
   order-status outstanding, append-loyalty subtotal sum and the
   loyalty moved/proportional/discount reads: bare
   Decimal(str(...)) coerced respelled/sub-cent stored text,
   True read as 1, NaN crashed comparisons/quantize, huge
   crashed quantize. Unreadable wallet-paid fails closed
   (void/comp/transfer/merge/staff-pay refuse), unreadable
   collected/display reads 0.
2. order_service resolve_prepay_and_wallet wallet balance (x2):
   respelled stored text covered the order, NaN crashed.
   Unreadable balance reads 0 (covers nothing).
3. shop_pricing reprice_weight_line unit price + reorder
   absolute/delta/base: respelled/sub-cent text priced the line,
   huge crashed quantize. Plain cent-exact only.
4. sales prorated_upgrade_amount current/target: respelled /
   sub-cent text priced the upgrade, huge crashed quantize.
   Unreadable charges 0 (sellability guard refuses the change).

House rule: plain-decimal text only, regex
[+-]?[0-9]+(\\.[0-9]+)? after strip, cent-exact for money
strings, huge refused; plain text incl. trailing-zero
"10.500", JSON numbers, Decimal and None unchanged.
"""
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase

RESPELLED = (
    "١٠", "１０", "1_0", "1e1", ".5", "10.", "+.5", " 1_0 ",
)
SUBCENT = ("10.505", "0.001")
PLAIN_BAD = ("NaN", "Infinity", "-Infinity", "inf")
HUGE = "9" * 40
BAD = RESPELLED + SUBCENT + PLAIN_BAD + (HUGE,)


class StoredMoneyValueOrNoneTests(SimpleTestCase):
    def test_unreadable_is_none_not_coerced(self):
        from menu.views import _stored_money_value_or_none

        for bad in BAD:
            with self.subTest(value=bad):
                self.assertIsNone(_stored_money_value_or_none(bad))
        for bad in (True, False, float("nan"), float("inf"), ["10"]):
            with self.subTest(value=repr(bad)):
                self.assertIsNone(_stored_money_value_or_none(bad))
        self.assertEqual(_stored_money_value_or_none(None), Decimal("0"))
        self.assertEqual(_stored_money_value_or_none(""), Decimal("0"))
        self.assertEqual(_stored_money_value_or_none("10.50"),
                         Decimal("10.50"))
        self.assertEqual(_stored_money_value_or_none(" 10.500 "),
                         Decimal("10.500"))
        self.assertEqual(_stored_money_value_or_none(Decimal("10.50")),
                         Decimal("10.50"))
        self.assertEqual(_stored_money_value_or_none(10.5),
                         Decimal("10.5"))
        self.assertEqual(_stored_money_value_or_none(0), Decimal("0"))

    def test_payment_methods_respelled_wallet_not_wallet(self):
        from menu.views import _order_payment_methods

        for bad in BAD + (True, float("nan")):
            order = SimpleNamespace(
                id=1, wallet_amount_paid=bad, payment_status="unpaid")
            with self.subTest(value=repr(bad)):
                self.assertEqual(_order_payment_methods(order, {}), [])
        order = SimpleNamespace(
            id=1, wallet_amount_paid="10.50", payment_status="unpaid")
        self.assertEqual(_order_payment_methods(order, {}), ["wallet"])


class LoyaltyMovedMoneyTests(SimpleTestCase):
    def test_moved_subtotal_respelled_moves_no_points(self):
        from menu.views import _loyalty_points_for_moved_subtotal

        for bad in BAD + (True, float("nan")):
            with self.subTest(value=repr(bad)):
                self.assertEqual(
                    _loyalty_points_for_moved_subtotal(
                        10, bad, Decimal("100")), 0)
                self.assertEqual(
                    _loyalty_points_for_moved_subtotal(
                        10, Decimal("50"), bad), 0)
        self.assertEqual(
            _loyalty_points_for_moved_subtotal(
                10, "50.00", "100.00"), 5)

    def test_proportional_points_respelled_part_whole(self):
        from menu.views import _proportional_points

        for bad in BAD + (True, float("nan")):
            with self.subTest(value=repr(bad)):
                self.assertEqual(
                    _proportional_points(10, bad, Decimal("100")), 0)
                self.assertEqual(
                    _proportional_points(10, Decimal("50"), bad), 0)
        for bad_earned in (True, "1_0", "١٠", float("nan")):
            with self.subTest(earned=repr(bad_earned)):
                self.assertEqual(
                    _proportional_points(
                        bad_earned, Decimal("50"), Decimal("100")), 0)
        self.assertEqual(
            _proportional_points(10, "50.00", "100.00"), 5)

    def test_move_discount_respelled_does_not_move(self):
        from menu.views import _move_loyalty_points_to_destination

        fields = dict(points_earned=0, first_order_bonus_points_granted=0,
                      birthday_bonus_points_granted=0,
                      referral_reward_points_granted=0,
                      redeemed_loyalty_points=0)
        for bad in BAD + (True, float("nan")):
            src = SimpleNamespace(loyalty_discount=bad, **fields)
            dest = SimpleNamespace(
                loyalty_discount=Decimal("5.00"), **fields)
            with self.subTest(value=repr(bad)):
                self.assertFalse(
                    _move_loyalty_points_to_destination(src, dest))
                self.assertEqual(dest.loyalty_discount, Decimal("5.00"))
        src = SimpleNamespace(loyalty_discount="10.50", **fields)
        dest = SimpleNamespace(loyalty_discount="5.00", **fields)
        self.assertTrue(_move_loyalty_points_to_destination(src, dest))
        self.assertEqual(dest.loyalty_discount, Decimal("15.50"))
        self.assertEqual(src.loyalty_discount, Decimal("0"))


class OrderServiceWalletBalanceTests(SimpleTestCase):
    def test_balance_value_unreadable_reads_zero(self):
        from menu.order_service import _wallet_balance_value

        for bad in BAD:
            with self.subTest(value=bad):
                self.assertEqual(_wallet_balance_value(bad), Decimal("0"))
        for bad in (True, float("nan"), float("inf"), ["10"], None, ""):
            with self.subTest(value=repr(bad)):
                self.assertEqual(_wallet_balance_value(bad), Decimal("0"))
        self.assertEqual(_wallet_balance_value("10.50"), Decimal("10.50"))
        self.assertEqual(_wallet_balance_value(Decimal("10.50")),
                         Decimal("10.50"))

    def test_respelled_balance_covers_nothing(self):
        from menu.order_service import resolve_prepay_and_wallet

        for bad in ("1_0", "١٠٠", "100.505", True, float("nan"), HUGE):
            customer = SimpleNamespace(id=1, wallet_balance=bad)
            with self.subTest(value=repr(bad)):
                _rp, _cod, use_wallet, deduction, err = \
                    resolve_prepay_and_wallet(
                        user=SimpleNamespace(
                            is_authenticated=True, role=None),
                        linked_customer=customer,
                        profile=SimpleNamespace(),
                        fulfillment_type="pickup",
                        total=Decimal("50.00"), is_scheduled=False,
                        payment_method=None, use_wallet_flag=None)
                self.assertFalse(use_wallet)
                self.assertEqual(deduction, Decimal("0"))
                self.assertIsNotNone(err)
                self.assertEqual(err[1], 402)
                self.assertEqual(err[0]["code"], "wallet_insufficient")


class ShopPricingStoredMoneyTests(SimpleTestCase):
    def test_reprice_unit_price_plain_cent_exact_only(self):
        from menu.shop_pricing import reprice_weight_line

        for bad in BAD + (True, float("nan"), None, ["40"]):
            with self.subTest(value=repr(bad)):
                with self.assertRaises(ValueError):
                    reprice_weight_line(
                        unit_price=bad, estimated_low=None,
                        estimated_high=None, actual_kg="0.500",
                        customer_confirmed=True)
        out = reprice_weight_line(
            unit_price="40.00", estimated_low=None, estimated_high=None,
            actual_kg="0.500")
        self.assertEqual(out["subtotal"], Decimal("20.00"))

    def test_reorder_absolute_delta_base_plain_only(self):
        from menu.shop_pricing import reorder_resolved_price

        dish = SimpleNamespace(
            selling_mode="piece", slug="cleaner-1l", name="Cleaner 1L",
            price_visibility="public", price=Decimal("40.00"),
            is_demo=False)
        for bad in BAD + (float("nan"),):
            with self.subTest(value=bad):
                self.assertIsNone(reorder_resolved_price(
                    dish,
                    [SimpleNamespace(price_delta=Decimal("0"),
                                     price_absolute=bad)],
                    Decimal("40.00")))
                self.assertIsNone(reorder_resolved_price(
                    dish,
                    [SimpleNamespace(price_delta=bad,
                                     price_absolute=None)],
                    Decimal("40.00")))
                self.assertIsNone(reorder_resolved_price(dish, [], bad))
        self.assertEqual(
            reorder_resolved_price(
                dish,
                [SimpleNamespace(price_delta=Decimal("0"),
                                 price_absolute="95.00"),
                 SimpleNamespace(price_delta="5.00",
                                 price_absolute=None)],
                Decimal("40.00")),
            Decimal("100.00"))
        self.assertEqual(
            reorder_resolved_price(dish, [], "40.00"), Decimal("40.00"))


class ProratedUpgradeStoredMoneyTests(SimpleTestCase):
    def test_respelled_subcent_huge_charges_nothing(self):
        from sales.billing import prorated_upgrade_amount

        start, end, today = date(2026, 12, 1), date(2026, 12, 31), \
            date(2026, 12, 16)
        for bad in BAD + (True, float("nan"), ["99"], None):
            with self.subTest(value=repr(bad)):
                self.assertEqual(
                    prorated_upgrade_amount(
                        bad, Decimal("249"), start, end, today),
                    Decimal("0.00"))
                self.assertEqual(
                    prorated_upgrade_amount(
                        Decimal("99"), bad, start, end, today),
                    Decimal("0.00"))
        self.assertEqual(
            prorated_upgrade_amount(
                "99.00", "249.00", start, end, today),
            Decimal("75.00"))
