"""Heavy57 B money strictness: fresh stored-money lanes.

Base heavy56 integrate 9736f92f. Disjoint from heavy49-56-B and
next80 (HappyHour percent / admin email / min_rating):

1. menu/views remaining bare Decimal(str(...)) stored reads:
   transfer pro-rata line money, seat-split subtotal, promotion
   + tip movers, loyalty-restore discount gate, commission-
   captured cancel reversal, K2 complete guard total, cancel
   cash-collected warning sum, weight-reprice wallet guard,
   mark-paid / charge-request / instant-charge / drawer replay
   amount equalities, payment-correction wallet reversal
   counter+row, wallet-charge outstanding total (validate +
   bill sync). Respelled/sub-cent stored text coerced, True
   read as 1, NaN crashed comparisons/quantize, huge crashed
   quantize. Unreadable fails closed per lane (move/restore/
   display reads 0, complete/reprice blocked, correction 409
   money_unreadable, commission reversal raises inside the
   cancel atomic, outstanding unreadable -> strict 503 / sync
   defer, replay equality mismatch).
2. accounts flash-sale discount format: respelled/sub-cent/
   bool/NaN/huge stored discount rendered as a clean percent.
   Unreadable reads "0".
3. accounts shared_wallet counter-top-up balance-cap read:
   respelled/sub-cent stored balance coerced into the cap
   check, NaN crashed it. Unreadable balance fails the cap
   closed (wallet OFF incl. legacy; code lane only).

House rule: plain-decimal text only, regex
[+-]?[0-9]+(\\.[0-9]+)? after strip, cent-exact for money
strings, huge refused; plain text incl. trailing-zero
"10.500", JSON numbers, Decimal and None/"" unchanged.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase

RESPELLED = (
    "١٠", "１０", "1_0", "1e1", ".5", "10.", "+.5", " 1_0 ",
)
SUBCENT = ("10.505", "0.001")
PLAIN_BAD = ("NaN", "Infinity", "-Infinity", "inf")
HUGE = "9" * 40
BAD = RESPELLED + SUBCENT + PLAIN_BAD + (HUGE,)


class PromotionTipMoveTests(SimpleTestCase):
    def test_promotion_respelled_does_not_move(self):
        from menu.views import _move_promotion_to_destination

        for bad in BAD + (True, float("nan")):
            src = SimpleNamespace(
                promotion_discount=bad, applied_promotion_id=None,
                merged_promotion_ids=[], applied_flash_sale_id=None,
                applied_promotion_name="")
            dest = SimpleNamespace(
                promotion_discount=Decimal("5.00"),
                applied_promotion_id=None, merged_promotion_ids=[],
                applied_flash_sale_id=None, applied_promotion_name="")
            with self.subTest(value=repr(bad)):
                self.assertFalse(
                    _move_promotion_to_destination(src, dest))
                self.assertEqual(dest.promotion_discount,
                                 Decimal("5.00"))

    def test_promotion_dest_unreadable_reads_zero(self):
        from menu.views import _move_promotion_to_destination

        src = SimpleNamespace(
            promotion_discount="10.50", applied_promotion_id=None,
            merged_promotion_ids=[], applied_flash_sale_id=None,
            applied_promotion_name="")
        dest = SimpleNamespace(
            promotion_discount="1_0", applied_promotion_id=None,
            merged_promotion_ids=[], applied_flash_sale_id=None,
            applied_promotion_name="")
        self.assertTrue(_move_promotion_to_destination(src, dest))
        self.assertEqual(dest.promotion_discount, Decimal("10.50"))
        self.assertEqual(src.promotion_discount, Decimal("0"))

    def test_tip_respelled_does_not_move(self):
        from menu.views import _move_tip_to_destination

        for bad in BAD + (True, float("nan")):
            src = SimpleNamespace(tip_amount=bad)
            dest = SimpleNamespace(tip_amount=Decimal("2.00"))
            with self.subTest(value=repr(bad)):
                self.assertFalse(_move_tip_to_destination(src, dest))
                self.assertEqual(dest.tip_amount, Decimal("2.00"))
        src = SimpleNamespace(tip_amount="3.50")
        dest = SimpleNamespace(tip_amount="2.00")
        self.assertTrue(_move_tip_to_destination(src, dest))
        self.assertEqual(dest.tip_amount, Decimal("5.50"))


class LoyaltyRestoreDiscountTests(SimpleTestCase):
    def _order(self, discount):
        saved = []
        return SimpleNamespace(
            items=SimpleNamespace(all=lambda: []),
            customer_id=7, redeemed_loyalty_points=0,
            loyalty_discount=discount,
            save=lambda **kw: saved.append(kw)), saved

    def test_discount_only_unreadable_restores_nothing(self):
        from menu.views import (
            _restore_redeemed_loyalty_for_emptied_order)

        for bad in BAD + (True, float("nan")):
            order, saved = self._order(bad)
            with self.subTest(value=repr(bad)):
                self.assertFalse(
                    _restore_redeemed_loyalty_for_emptied_order(order))
                self.assertEqual(saved, [])

    def test_discount_only_plain_clears(self):
        from menu.views import (
            _restore_redeemed_loyalty_for_emptied_order)

        order, saved = self._order("10.50")
        self.assertTrue(
            _restore_redeemed_loyalty_for_emptied_order(order))
        self.assertEqual(order.loyalty_discount, Decimal("0"))
        self.assertEqual(len(saved), 1)


class WalletChargeOutstandingTests(SimpleTestCase):
    def _validate(self, total, amount, strict=True):
        from menu.models import Order
        from menu.views import _validate_wallet_charge_order

        order = SimpleNamespace(
            id=1, total=total, wallet_amount_paid=Decimal("0"),
            status=Order.Status.CONFIRMED,
            payment_status=Order.PaymentStatus.UNPAID,
            confirmation_state="none", is_guest_cod=False)
        with mock.patch(
                "menu.views._order_collected_net",
                return_value=Decimal("0")):
            return _validate_wallet_charge_order(
                "ORD-1", amount, order=order, tenant_id=1,
                strict=strict)

    def test_unreadable_total_strict_503(self):
        for bad in BAD + (True, float("nan")):
            with self.subTest(value=repr(bad)):
                resp = self._validate(bad, Decimal("10.00"))
                self.assertIsNotNone(resp)
                self.assertEqual(resp.status_code, 503)
                self.assertEqual(resp.data["code"],
                                 "order_unreadable")

    def test_plain_total_overpay_and_ok(self):
        resp = self._validate("50.00", Decimal("60.00"))
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "overpay")
        self.assertIsNone(self._validate("50.00", Decimal("40.00")))
        self.assertIsNone(
            self._validate(Decimal("50.00"), Decimal("50.00")))


class StoredMoneyMatchesTests(SimpleTestCase):
    def test_replay_equality_plain_only(self):
        from menu.views import _stored_money_matches

        for bad in BAD + (True, float("nan"), None, ["10"]):
            with self.subTest(value=repr(bad)):
                self.assertFalse(
                    _stored_money_matches(bad, Decimal("10.00")))
        self.assertTrue(
            _stored_money_matches("10.00", Decimal("10.00")))
        self.assertTrue(
            _stored_money_matches(" 10.500 ", Decimal("10.50")))
        self.assertTrue(
            _stored_money_matches(Decimal("10.00"), Decimal("10.00")))
        self.assertFalse(
            _stored_money_matches("10.00", Decimal("11.00")))


class FlashSaleDiscountFormatTests(SimpleTestCase):
    def test_unreadable_discount_reads_zero(self):
        from accounts.views import _format_flash_sale_discount

        for bad in BAD + (True, float("nan"), None, "", ["15"]):
            with self.subTest(value=repr(bad)):
                self.assertEqual(
                    _format_flash_sale_discount(bad), "0")

    def test_plain_discount_unchanged(self):
        from accounts.views import _format_flash_sale_discount

        self.assertEqual(_format_flash_sale_discount("15.00"), "15")
        self.assertEqual(_format_flash_sale_discount("12.50"), "12.5")
        self.assertEqual(
            _format_flash_sale_discount(Decimal("15.00")), "15")
        self.assertEqual(_format_flash_sale_discount(15), "15")


class SharedWalletBalanceValueTests(SimpleTestCase):
    def test_unreadable_balance_is_none(self):
        from accounts.shared_wallet import _stored_balance_value

        for bad in BAD + (True, float("nan"), ["10"]):
            with self.subTest(value=repr(bad)):
                self.assertIsNone(_stored_balance_value(bad))
        self.assertEqual(_stored_balance_value(None), Decimal("0"))
        self.assertEqual(_stored_balance_value(""), Decimal("0"))
        self.assertEqual(
            _stored_balance_value("4990.50"), Decimal("4990.50"))
        self.assertEqual(
            _stored_balance_value(Decimal("4990.50")),
            Decimal("4990.50"))
