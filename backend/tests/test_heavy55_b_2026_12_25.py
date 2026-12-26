"""Heavy55 B money strictness: fresh stored-money lanes.

Base heavy54 integrate 9307129a. Disjoint from heavy54-B
(reconcile/sweep-refund/stripe-topup/option/table-pay) and
next77 areas (not merged here):

1. sweep_unverified_wallets balance read: bare
   Decimal(str(...)).quantize coerced respelled stored text and
   rounded sub-cent text into the debit that zeroes the wallet;
   True debited 1.00, NaN crashed the <= comparison, huge
   crashed quantize.
2. fetch_currency_rates rate parse: float() coerced respelled /
   bool rate text, inf inverted to a stored 0 rate, NaN stored
   as NaN, a tiny rate inverted past the column width.
3. Marketplace checkout stored reads (accounts/views):
   delivery minimum, marketplace commission rate and wallet
   balance bare Decimal(str(...)) -- True read as a 100%
   commission rate, respelled wallet text covered the order,
   NaN crashed comparisons.
4. Direct checkout stored reads (menu/views): delivery
   minimum + promo min_order_amount respelled text moved the
   guards, delivery_per_km respelled read as distance-priced.
5. Loyalty sizing/earning: points_value / points_per_unit /
   tier multiplier respelled stored text minted discount /
   points, NaN crashed, huge earned overflowed the points
   column; _loyalty_points_int truncated respelled text.
6. menu _finite_money collected/refund reads: respelled /
   sub-cent stored text counted as collected money.
7. guest_cod flag no_show_count int() reads (heavy53/54-B
   residual): respelled text moved the block guard, garbage
   crashed it / read 0 and loosened it. Unreadable now fails
   closed (sentinel), never 0.

House rule: plain-decimal text only, regex
[+-]?[0-9]+(\\.[0-9]+)? after strip, cent-exact for money
strings, huge refused; plain text incl. trailing-zero
"10.500", JSON numbers, Decimal and None unchanged. Rate /
percent plain sub-cent keeps.
"""
from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase

RESPELLED = (
    "\u0661\u0660", "\uff11\uff10", "1_0", "1e1", ".5", "10.",
    "+.5", " 1_0 ",
)
SUBCENT = ("10.505", "0.001")
PLAIN_BAD = ("NaN", "Infinity", "-Infinity", "inf")
HUGE = "9" * 40


class SweepUnverifiedAmountTests(SimpleTestCase):
    def test_respelled_subcent_names_no_debit(self):
        from accounts.management.commands.sweep_unverified_wallets import (
            _sweep_amount)

        for bad in RESPELLED + SUBCENT + PLAIN_BAD + (HUGE,):
            with self.subTest(value=bad):
                self.assertIsNone(_sweep_amount(bad))
        for bad in (True, float("nan"), float("inf"), ["10"], None,
                    "0", "0.00", "-10.50", 0, Decimal("0")):
            with self.subTest(value=repr(bad)):
                self.assertIsNone(_sweep_amount(bad))
        self.assertEqual(_sweep_amount("10.50"), Decimal("10.50"))
        self.assertEqual(_sweep_amount(" 10.500 "), Decimal("10.50"))
        self.assertEqual(_sweep_amount(Decimal("10.50")), Decimal("10.50"))
        self.assertEqual(_sweep_amount(10), Decimal("10.00"))
        self.assertEqual(_sweep_amount(10.5), Decimal("10.50"))


class CurrencyRateParseTests(SimpleTestCase):
    def test_respelled_bool_nonfinite_rate_refused(self):
        from menu.management.commands.fetch_currency_rates import (
            _mad_per_unit)

        for bad in RESPELLED + PLAIN_BAD + (HUGE,):
            with self.subTest(value=bad):
                self.assertIsNone(_mad_per_unit(bad))
        for bad in (True, float("nan"), float("inf"), ["0.09"], None,
                    0, -0.09, "0", 1e-9, 1e9):
            with self.subTest(value=repr(bad)):
                self.assertIsNone(_mad_per_unit(bad))
        # Plain rate text / JSON numbers unchanged (6dp inverse).
        self.assertEqual(_mad_per_unit(0.0917), Decimal("10.905125"))
        self.assertEqual(_mad_per_unit("0.0917"), Decimal("10.905125"))
        self.assertEqual(_mad_per_unit(1), Decimal("1.000000"))
        self.assertEqual(_mad_per_unit(Decimal("0.3745")),
                         Decimal("2.670227"))


class MarketplaceStoredReadTests(SimpleTestCase):
    def test_wallet_and_minimum_reads(self):
        from accounts.views import _stored_money_value

        for bad in RESPELLED + SUBCENT + PLAIN_BAD + (HUGE,):
            with self.subTest(value=bad):
                self.assertEqual(_stored_money_value(bad), Decimal("0"))
        for bad in (True, float("nan"), float("inf"), ["10"], None):
            with self.subTest(value=repr(bad)):
                self.assertEqual(_stored_money_value(bad), Decimal("0"))
        self.assertEqual(_stored_money_value("10.50"), Decimal("10.50"))
        self.assertEqual(_stored_money_value(" 10.500 "), Decimal("10.50"))
        self.assertEqual(_stored_money_value(Decimal("10.50")),
                         Decimal("10.50"))
        self.assertEqual(_stored_money_value(10.5), Decimal("10.5"))

    def test_marketplace_rate_reads(self):
        from accounts.views import _marketplace_rate_value

        default = Decimal("0.10")
        for bad in RESPELLED + PLAIN_BAD + (HUGE,):
            with self.subTest(value=bad):
                self.assertEqual(_marketplace_rate_value(bad), default)
        for bad in (True, float("nan"), float("inf"), ["0.1"], None,
                    "-0.10", "1.50", 2, -1):
            with self.subTest(value=repr(bad)):
                self.assertEqual(_marketplace_rate_value(bad), default)
        self.assertEqual(_marketplace_rate_value("0.15"), Decimal("0.15"))
        self.assertEqual(_marketplace_rate_value("0.105"),
                         Decimal("0.105"))
        self.assertEqual(_marketplace_rate_value(Decimal("0.10")),
                         Decimal("0.10"))
        self.assertEqual(_marketplace_rate_value(0), Decimal("0"))
        self.assertEqual(_marketplace_rate_value("0"), Decimal("0"))


class DirectCheckoutStoredReadTests(SimpleTestCase):
    def test_threshold_reads_fail_closed(self):
        from menu.views import _stored_threshold_value

        for bad in RESPELLED + SUBCENT + PLAIN_BAD + (HUGE,):
            with self.subTest(value=bad):
                self.assertIsNone(_stored_threshold_value(bad))
        for bad in (True, float("nan"), float("inf"), ["10"]):
            with self.subTest(value=repr(bad)):
                self.assertIsNone(_stored_threshold_value(bad))
        self.assertEqual(_stored_threshold_value(None), Decimal("0"))
        self.assertEqual(_stored_threshold_value("50.00"),
                         Decimal("50.00"))
        self.assertEqual(_stored_threshold_value(" 50.500 "),
                         Decimal("50.50"))
        self.assertEqual(_stored_threshold_value(Decimal("50.00")),
                         Decimal("50.00"))
        self.assertEqual(_stored_threshold_value(0), Decimal("0"))


class LoyaltyStoredReadTests(SimpleTestCase):
    def test_points_earned_respelled_reads_zero(self):
        from menu.views import _loyalty_points_earned

        for bad in RESPELLED + PLAIN_BAD + (HUGE,):
            with self.subTest(value=bad):
                self.assertEqual(
                    _loyalty_points_earned(bad, 10, Decimal("1")), 0)
                self.assertEqual(
                    _loyalty_points_earned(Decimal("100"), bad,
                                           Decimal("1")), 0)
                self.assertEqual(
                    _loyalty_points_earned(Decimal("100"), 10, bad), 0)
        for bad in (True, float("nan"), float("inf"), ["10"], None):
            with self.subTest(value=repr(bad)):
                self.assertEqual(
                    _loyalty_points_earned(Decimal("100"), bad,
                                           Decimal("1")), 0)
        self.assertEqual(
            _loyalty_points_earned(Decimal("100.00"), 10,
                                   Decimal("1.50")), 1500)
        self.assertEqual(
            _loyalty_points_earned("100.00", "10", "1.50"), 1500)
        # Huge plain inputs cannot overflow the points column.
        self.assertLessEqual(
            _loyalty_points_earned(Decimal("99999999999"), 100000,
                                   Decimal("99.99")),
            2000000000)

    def test_redemption_sizing_respelled_value_disabled(self):
        from menu.views import _size_loyalty_redemption

        def cfg(**kw):
            base = dict(enabled=True, points_value=Decimal("0.0100"),
                        redeem_threshold=100)
            base.update(kw)
            return SimpleNamespace(**base)

        for bad in RESPELLED + PLAIN_BAD + (HUGE,):
            with self.subTest(value=bad):
                discount, spent, err = _size_loyalty_redemption(
                    cfg(points_value=bad), 1000, 500, Decimal("100"))
                self.assertEqual((discount, spent), (Decimal("0"), 0))
                self.assertEqual(err, "loyalty_disabled")
        for bad in (True, float("nan"), float("inf")):
            with self.subTest(value=repr(bad)):
                discount, spent, err = _size_loyalty_redemption(
                    cfg(points_value=bad), 1000, 500, Decimal("100"))
                self.assertEqual(err, "loyalty_disabled")
        # Plain sub-cent points_value keeps (4dp column).
        discount, spent, err = _size_loyalty_redemption(
            cfg(points_value="0.0100"), 1000, 500, Decimal("100"))
        self.assertEqual((discount, spent, err),
                         (Decimal("5.00"), 500, None))
        # Respelled requested/threshold/avail counts never move.
        discount, spent, err = _size_loyalty_redemption(
            cfg(), 1000, "5_00", Decimal("100"))
        self.assertEqual((discount, spent, err), (Decimal("0"), 0, None))
        discount, spent, err = _size_loyalty_redemption(
            cfg(redeem_threshold="1_00"), 1000, 500, Decimal("100"))
        self.assertEqual(err, "loyalty_disabled")

    def test_loyalty_points_int_plain_only(self):
        from menu.views import _loyalty_points_int

        for bad in RESPELLED + PLAIN_BAD + (HUGE, "10.9", "-0.5"):
            with self.subTest(value=bad):
                self.assertEqual(_loyalty_points_int(bad), 0)
        for bad in (True, float("nan"), Decimal("NaN"),
                    Decimal("10.9"), ["10"], None):
            with self.subTest(value=repr(bad)):
                self.assertEqual(_loyalty_points_int(bad), 0)
        self.assertEqual(_loyalty_points_int(10), 10)
        self.assertEqual(_loyalty_points_int("10"), 10)
        self.assertEqual(_loyalty_points_int("10.0"), 10)
        self.assertEqual(_loyalty_points_int(Decimal("10")), 10)
        self.assertEqual(_loyalty_points_int(-5), -5)


class FiniteMoneyStoredReadTests(SimpleTestCase):
    def test_respelled_subcent_reads_zero(self):
        from menu.views import _finite_money

        for bad in RESPELLED + SUBCENT + PLAIN_BAD + (HUGE,):
            with self.subTest(value=bad):
                self.assertEqual(_finite_money(bad), Decimal("0"))
        for bad in (True, float("nan"), float("inf"), ["10"], None):
            with self.subTest(value=repr(bad)):
                self.assertEqual(_finite_money(bad), Decimal("0"))
        self.assertEqual(_finite_money("10.50"), Decimal("10.50"))
        self.assertEqual(_finite_money(" 10.500 "), Decimal("10.50"))
        self.assertEqual(_finite_money("-10.50"), Decimal("-10.50"))
        self.assertEqual(_finite_money(Decimal("10.50")),
                         Decimal("10.50"))
        self.assertEqual(_finite_money(10.5), Decimal("10.5"))


class GuestCodNoShowCountTests(SimpleTestCase):
    def test_unreadable_count_fails_closed(self):
        from menu.guest_cod import _flag_no_show_count

        for bad in RESPELLED + PLAIN_BAD + (HUGE, "3.5", "-1"):
            with self.subTest(value=bad):
                count = _flag_no_show_count(
                    SimpleNamespace(no_show_count=bad))
                self.assertGreaterEqual(count, 3)
        for bad in (True, float("nan"), float("inf"), ["3"], 2.9):
            with self.subTest(value=repr(bad)):
                count = _flag_no_show_count(
                    SimpleNamespace(no_show_count=bad))
                self.assertGreaterEqual(count, 3)
        self.assertEqual(_flag_no_show_count(
            SimpleNamespace(no_show_count=0)), 0)
        self.assertEqual(_flag_no_show_count(
            SimpleNamespace(no_show_count=2)), 2)
        self.assertEqual(_flag_no_show_count(
            SimpleNamespace(no_show_count="2")), 2)
        self.assertEqual(_flag_no_show_count(
            SimpleNamespace(no_show_count=None)), 0)
        self.assertEqual(_flag_no_show_count(None), 0)
