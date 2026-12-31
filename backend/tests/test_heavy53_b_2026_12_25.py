"""Heavy53 B money strictness: heavy52-B residual stored-money lanes.

Fresh vs heavy52 integrate 6d642dd9 (next74 NOT in base,
integrator merges it). Disjoint residuals named in heavy52-B:

1. delivery_scale ``_money`` shorthand/sub-cent: the next71-C
   isdigit() body check still counted ".5" / "10." / "+.5" and
   sub-cent "10.505" stored cash text toward the driver cash cap.
2. menu/views ``_recompute_order_totals`` nested ``_money`` (+
   the ``_allocate_seat_payables`` / ``_recompute_marketplace_
   commission`` cluster): bare ``Decimal(str(...))`` coerced
   respelled stored subtotal/discount/fee/tip/rate text into the
   recomputed bill / seat split / commission; NaN crashed.
3. commission_statement row ``float()`` reads: float() coerced
   respelled/sub-cent/bool/inf stored row text into the owner
   statement rows (compute + frozen) and PDF captured figure;
   string rows crashed the net_payout arithmetic outright.
4. guest_cod ``cod_cap_error`` total read (+ duplicate total
   equality, guest-lane raw ``int()`` cfg reads the trusted lane
   already routes through ``_profile_int``): a respelled total
   under the cap passed, NaN/list crashed the guard, respelled
   quota/threshold/window cfg silently moved the guard.
5. Stored-price readers outside tiering/billing: menu/pricing
   ``effective_unit_price`` dish price and menu/promos
   ``promo_discount_amount`` discount/subtotal/fee reads coerced
   respelled stored text into the charged price / discount.

House rule: plain-decimal text only, regex
``[+-]?[0-9]+(\\.[0-9]+)?`` after strip, cent-exact for money
strings (rates/percent sub-cent plain text keeps); plain text
incl. trailing-zero "10.500", JSON numbers, Decimal and None
unchanged. Guards fail closed (COD cap refuses an unreadable
total), never widen.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

from django.test import SimpleTestCase

RESPELLED = (
    "\u0661\u0660", "\uff11\uff10", "1_0", "1e1", ".5", "10.",
    "+.5", " 1_0 ",
)
SUBCENT = ("10.505",)
PLAIN_BAD = ("NaN", "Infinity", "-Infinity", "inf")


class DeliveryScaleMoneyTests(SimpleTestCase):
    def test_shorthand_subcent_cash_reads_zero(self):
        from accounts.delivery_scale import _money

        for bad in (".5", "10.", "+.5", "-.5", "10.505", "0.001"):
            with self.subTest(value=bad):
                self.assertEqual(_money(bad), Decimal("0.00"))
        # Plain cent-exact text / stored types unchanged.
        self.assertEqual(_money("10.50"), Decimal("10.50"))
        self.assertEqual(_money(" 10.500 "), Decimal("10.500"))
        self.assertEqual(_money(Decimal("10.505")), Decimal("10.505"))
        self.assertEqual(_money(10.5), Decimal("10.5"))
        self.assertEqual(_money("-10.50"), Decimal("0.00"))


class RecomputeMoneyTests(SimpleTestCase):
    def _order(self, **kw):
        item = SimpleNamespace(
            subtotal=kw.pop("subtotal", "100.00"),
            is_voided=False, is_comped=False)
        order = SimpleNamespace(
            items=MagicMock(all=MagicMock(return_value=[item])),
            promotion_discount=kw.pop("promotion_discount", "0"),
            loyalty_discount=kw.pop("loyalty_discount", "0"),
            delivery_fee=kw.pop("delivery_fee", "0"),
            tip_amount=kw.pop("tip_amount", "0"),
            total=None, **kw)
        return order

    def test_respelled_stored_money_reads_zero_in_recompute(self):
        from menu.views import _recompute_order_totals

        for bad in RESPELLED + SUBCENT + PLAIN_BAD:
            with self.subTest(value=bad):
                order = self._order(subtotal=bad)
                self.assertEqual(
                    _recompute_order_totals(order), Decimal("0"))
                self.assertEqual(order.total, Decimal("0"))
        for bad in (True, float("nan"), ["10"]):
            with self.subTest(value=repr(bad)):
                order = self._order(delivery_fee=bad)
                _recompute_order_totals(order)
                self.assertEqual(order.total, Decimal("100.00"))
        order = self._order(subtotal="100.00", delivery_fee="10.50",
                            promotion_discount="5.00", tip_amount=2)
        self.assertEqual(_recompute_order_totals(order),
                         Decimal("100.00"))
        self.assertEqual(order.total, Decimal("107.50"))

    def test_respelled_seat_allocation_reads_zero(self):
        from menu.views import _allocate_seat_payables

        for bad in RESPELLED + SUBCENT + PLAIN_BAD:
            with self.subTest(value=bad):
                out = _allocate_seat_payables(
                    [(1, bad), (2, "50.00")], total="50.00")
                self.assertEqual(out[1], Decimal("0"))
                self.assertEqual(out[2], Decimal("50.00"))
        out = _allocate_seat_payables(
            [(1, "50.00"), (2, Decimal("50.00"))], total="90.00",
            promo="10.00")
        self.assertEqual(out, {1: Decimal("45.00"),
                               2: Decimal("45.00")})

    def test_respelled_commission_rate_reads_zero(self):
        from menu.models import Order
        from menu.views import _recompute_marketplace_commission

        for bad in RESPELLED + PLAIN_BAD:
            with self.subTest(value=bad):
                order = SimpleNamespace(
                    source=Order.Source.MARKETPLACE,
                    commission_rate_applied=bad,
                    promotion_discount="0", loyalty_discount="0",
                    commission_amount=Decimal("7.00"))
                self.assertFalse(_recompute_marketplace_commission(
                    order, Decimal("100.00")))
                self.assertEqual(order.commission_amount,
                                 Decimal("7.00"))
        # Plain sub-cent rate keeps (rate is not cent money).
        order = SimpleNamespace(
            source=Order.Source.MARKETPLACE,
            commission_rate_applied="0.105",
            promotion_discount="0", loyalty_discount="0",
            commission_amount=Decimal("0"))
        self.assertTrue(_recompute_marketplace_commission(
            order, Decimal("100.00")))
        self.assertEqual(order.commission_amount, Decimal("10.50"))


class CommissionRowFloatTests(SimpleTestCase):
    def _line(self, **kw):
        base = dict(
            order_number="A1", customer_name="x", total="100.00",
            delivery_fee="10.00", commission_amount="5.00",
            commission_captured="5.00", capture_status="captured",
            commission_rate_applied="0.05", net_payout="85.00",
            currency="MAD", status="completed",
            payment_status="paid")
        base.update(kw)
        from datetime import datetime, timezone
        base["created_at"] = datetime(2026, 12, 1, tzinfo=timezone.utc)
        return SimpleNamespace(**base)

    def test_respelled_frozen_row_reads_zero(self):
        from menu.commission_statement import frozen_orders_data

        for bad in RESPELLED + SUBCENT + PLAIN_BAD:
            with self.subTest(value=bad):
                stmt = SimpleNamespace(lines=MagicMock(
                    all=MagicMock(return_value=[
                        self._line(total=bad,
                                   commission_captured=bad)])))
                row = frozen_orders_data(stmt)[0]
                self.assertEqual(row["total"], 0.0)
                self.assertEqual(row["commission_captured"], 0.0)
        for bad in (True, float("inf"), ["10"]):
            with self.subTest(value=repr(bad)):
                stmt = SimpleNamespace(lines=MagicMock(
                    all=MagicMock(return_value=[
                        self._line(total=bad)])))
                self.assertEqual(
                    frozen_orders_data(stmt)[0]["total"], 0.0)
        # Combined integrator (next137 merge): the next-line
        # frozen-money rule wins over the heavy53 plain-text
        # pin -- frozen money is stored Decimal, so a plain
        # string reads zero like any garbage shape
        # (next131/135 C); sound Decimal rows keep.
        stmt = SimpleNamespace(lines=MagicMock(
            all=MagicMock(return_value=[self._line()])))
        row = frozen_orders_data(stmt)[0]
        self.assertEqual(row["total"], 0.0)
        self.assertEqual(row["net_payout"], 0.0)
        stmt = SimpleNamespace(lines=MagicMock(
            all=MagicMock(return_value=[self._line(
                total=Decimal("100.00"),
                net_payout=Decimal("85.00"),
                commission_rate_applied=Decimal("0.105"))])))
        row = frozen_orders_data(stmt)[0]
        self.assertEqual(row["total"], 100.0)
        self.assertEqual(row["net_payout"], 85.0)
        self.assertEqual(row["commission_rate_applied"], 0.105)


class GuestCodTotalTests(SimpleTestCase):
    def test_unreadable_total_refuses_cap_lane(self):
        from menu.guest_cod import cod_cap_error

        profile = SimpleNamespace(
            guest_cod_max_total="300", cod_max_total="1000.00")
        for bad in RESPELLED + SUBCENT + PLAIN_BAD:
            with self.subTest(value=bad):
                err = cod_cap_error(profile, lane="guest", total=bad)
                self.assertIsNotNone(err)
                self.assertEqual(err["code"],
                                 "guest_cod_cap_exceeded")
        for bad in (True, None, float("nan"), ["10"]):
            with self.subTest(value=repr(bad)):
                err = cod_cap_error(
                    profile, lane="trusted", total=bad)
                self.assertIsNotNone(err)
                self.assertEqual(err["code"],
                                 "trusted_cod_cap_exceeded")
        self.assertIsNone(cod_cap_error(
            profile, lane="guest", total=Decimal("100.00")))
        self.assertIsNone(cod_cap_error(
            profile, lane="guest", total="100.00"))
        self.assertIsNotNone(cod_cap_error(
            profile, lane="guest", total="400.00"))
        # Cap off: unreadable total is not this guard's refusal.
        off = SimpleNamespace(guest_cod_max_total=None)
        self.assertIsNone(cod_cap_error(
            off, lane="guest", total="1e2"))


class StoredPriceReaderTests(SimpleTestCase):
    def test_respelled_dish_price_reads_zero(self):
        from menu.pricing import effective_unit_price

        for bad in RESPELLED + SUBCENT + PLAIN_BAD:
            with self.subTest(value=bad):
                dish = SimpleNamespace(price=bad, category_id=None)
                price, rule = effective_unit_price(dish, [])
                self.assertEqual(price, Decimal("0.00"))
                self.assertIsNone(rule)
        dish = SimpleNamespace(price="10.50", category_id=None)
        self.assertEqual(effective_unit_price(dish, [])[0],
                         Decimal("10.50"))
        dish = SimpleNamespace(price=Decimal("10.505"),
                               category_id=None)
        self.assertEqual(effective_unit_price(dish, [])[0],
                         Decimal("10.505"))

    def test_respelled_promo_discount_reads_zero(self):
        from menu.promos import promo_discount_amount

        for bad in RESPELLED + PLAIN_BAD:
            with self.subTest(value=bad):
                self.assertEqual(promo_discount_amount(
                    "fixed", bad, "100.00", "10.00"), Decimal("0.00"))
                self.assertEqual(promo_discount_amount(
                    "percentage", bad, "100.00", "10.00"),
                    Decimal("0.00"))
                self.assertEqual(promo_discount_amount(
                    "free_delivery", None, "100.00", bad),
                    Decimal("0"))
        # Sub-cent fixed/subtotal string refuses; pct keeps.
        self.assertEqual(promo_discount_amount(
            "fixed", "10.505", "100.00", "0"), Decimal("0.00"))
        self.assertEqual(promo_discount_amount(
            "percentage", "10.5", "100.00", "0"), Decimal("10.50"))
        self.assertEqual(promo_discount_amount(
            "fixed", "10.00", "100.00", "0"), Decimal("10.00"))
        self.assertEqual(promo_discount_amount(
            "free_delivery", None, "100.00", "12.50"),
            Decimal("12.50"))
