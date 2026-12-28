"""Heavy54 B money strictness: fresh stored-money lanes.

Base heavy53 integrate e79c7e76. Disjoint from heavy53-B
(delivery_scale/recompute/commission/guest-cod/pricing/promo)
and next75/76 areas (business-hours, OTP phone, zone point):

1. Reconcile commands ``_money`` (platform + wallet): bare
   ``Decimal(str(...)).quantize`` coerced respelled stored text
   and HALF_UP/HALF_EVEN-rounded sub-cent text, masking the very
   drift these commands exist to detect; True read as 1.00.
2. sweep_delivery_jobs ``_refund_amount_text``: respelled /
   sub-cent / bool stored text named a refund amount in the
   owner alert, NaN crashed the comparison, Infinity printed.
3. reconcile_topups Stripe ``amount_total``: bool credited
   0.01, fractional/respelled cents rounded into a wallet
   credit (already_paid lane; wallet otherwise OFF).
4. order_service ``price_line_options`` option money: respelled
   / sub-cent stored ``price_absolute`` / ``price_delta`` text
   folded into the charged unit price.
5. Table-session pay doors: a huge plain tender crashed
   quantize (500, not bad_amount) and ``_valid_int`` int()-parsed
   respelled shares/covers/item-id text onto a split count.

House rule: plain-decimal text only, regex
``[+-]?[0-9]+(\\.[0-9]+)?`` after strip, cent-exact for money
strings, huge refused; plain text incl. trailing-zero
"10.500", JSON numbers, Decimal and None unchanged.
"""
from decimal import Decimal, InvalidOperation
from types import SimpleNamespace

from django.test import SimpleTestCase

RESPELLED = (
    "١٠", "１０", "1_0", "1e1", ".5", "10.", "+.5", " 1_0 ",
)
SUBCENT = ("10.505", "0.001")
PLAIN_BAD = ("NaN", "Infinity", "-Infinity", "inf")
HUGE = "9" * 40


class ReconcileMoneyTests(SimpleTestCase):
    def test_respelled_subcent_reads_zero(self):
        from accounts.management.commands.reconcile_platform_balance import (
            _money as platform_money)
        from accounts.management.commands.reconcile_wallet_balances import (
            _money as wallet_money)

        for fn in (platform_money, wallet_money):
            for bad in RESPELLED + SUBCENT + PLAIN_BAD + (HUGE,):
                with self.subTest(fn=fn.__module__, value=bad):
                    self.assertEqual(fn(bad), Decimal("0.00"))
            for bad in (True, float("nan"), float("inf"), ["10"]):
                with self.subTest(fn=fn.__module__, value=repr(bad)):
                    self.assertEqual(fn(bad), Decimal("0.00"))
            self.assertEqual(fn("10.50"), Decimal("10.50"))
            self.assertEqual(fn(" 10.500 "), Decimal("10.50"))
            self.assertEqual(fn("-10.50"), Decimal("-10.50"))
            self.assertEqual(fn(Decimal("10.50")), Decimal("10.50"))
            self.assertEqual(fn(10), Decimal("10.00"))
            self.assertEqual(fn(10.5), Decimal("10.50"))
            self.assertEqual(fn(None), Decimal("0.00"))


class RefundAmountTextTests(SimpleTestCase):
    def test_respelled_subcent_names_no_amount(self):
        from accounts.management.commands.sweep_delivery_jobs import (
            _refund_amount_text)

        for bad in RESPELLED + SUBCENT + PLAIN_BAD + (HUGE,):
            with self.subTest(value=bad):
                self.assertIsNone(_refund_amount_text(bad))
        for bad in (True, float("nan"), float("inf"), ["10"], None,
                    "0", "-5.00", 0):
            with self.subTest(value=repr(bad)):
                self.assertIsNone(_refund_amount_text(bad))
        self.assertEqual(_refund_amount_text("10.50"), "10.50")
        self.assertEqual(_refund_amount_text(" 10.500 "), "10.50")
        self.assertEqual(_refund_amount_text(Decimal("10.50")), "10.50")
        self.assertEqual(_refund_amount_text(10), "10.00")


class StripeTopupAmountTests(SimpleTestCase):
    def test_only_plain_integer_cents_credit(self):
        from accounts.management.commands.reconcile_topups import (
            _stripe_amount_value)

        for bad in (True, 100.5, "1_0000", "1e4", "١٠٠٠٠", ".5",
                    "100.00", -100, 10 ** 30, float("nan"), ["100"],
                    None, ""):
            with self.subTest(value=repr(bad)):
                self.assertIsNone(_stripe_amount_value(bad))
        self.assertEqual(_stripe_amount_value(10000), Decimal("100.00"))
        self.assertEqual(_stripe_amount_value("10000"), Decimal("100.00"))
        self.assertEqual(_stripe_amount_value(0), Decimal("0.00"))
        self.assertEqual(_stripe_amount_value(1), Decimal("0.01"))


class OptionMoneyTests(SimpleTestCase):
    def _price(self, **opt_kw):
        from menu.order_service import price_line_options

        dish = SimpleNamespace(
            name="Tagine", slug="tagine",
            option_groups=SimpleNamespace(all=lambda: []))
        opt = SimpleNamespace(id=1, name="large", dish=dish, **opt_kw)
        return price_line_options(
            dish, [1], {1: opt}, Decimal("50.00"))

    def test_respelled_subcent_delta_refused(self):
        for bad in RESPELLED + SUBCENT + PLAIN_BAD + (HUGE,):
            with self.subTest(kind="delta", value=bad):
                unit, snaps, err = self._price(price_delta=bad)
                self.assertIsNone(unit)
                self.assertEqual(err["code"], "variant_price_invalid")
            with self.subTest(kind="absolute", value=bad):
                unit, snaps, err = self._price(
                    price_delta=Decimal("0"), price_absolute=bad)
                self.assertIsNone(unit)
                self.assertEqual(err["code"], "variant_price_invalid")
        for bad in (True, float("nan"), ["10"]):
            with self.subTest(kind="delta", value=repr(bad)):
                unit, snaps, err = self._price(price_delta=bad)
                self.assertIsNone(unit)
                self.assertEqual(err["code"], "variant_price_invalid")
        unit, snaps, err = self._price(price_delta="10.50")
        self.assertIsNone(err)
        self.assertEqual(unit, Decimal("60.50"))
        unit, snaps, err = self._price(price_delta=Decimal("-5.00"))
        self.assertIsNone(err)
        self.assertEqual(unit, Decimal("45.00"))
        unit, snaps, err = self._price(
            price_delta=Decimal("0"), price_absolute="80.00")
        self.assertIsNone(err)
        self.assertEqual(unit, Decimal("80.00"))


class TableSessionPayTests(SimpleTestCase):
    def test_huge_tender_refused_not_crash(self):
        from menu.table_session_service import _finite_money
        from menu.table_session_views import _parse_pay_amount

        for bad in (HUGE, "-" + HUGE, "1" + "0" * 30 + ".00"):
            with self.subTest(value=bad[:12]):
                self.assertIsNone(_finite_money(bad))
                with self.assertRaises(InvalidOperation):
                    _parse_pay_amount(bad)
        self.assertEqual(_finite_money("10.50"), Decimal("10.50"))
        self.assertEqual(_parse_pay_amount("10.50"), Decimal("10.50"))
        self.assertEqual(_parse_pay_amount(10.5), Decimal("10.5"))
        self.assertIsNone(_parse_pay_amount(None))

    def test_valid_int_plain_text_only(self):
        from menu.table_session_service import _valid_int

        for bad in ("1_0", "١٠", "１０", "10.0", "+.5", True, 2.5,
                    ["10"], None):
            with self.subTest(value=repr(bad)):
                self.assertIsNone(_valid_int(bad, 1, 50))
        self.assertEqual(_valid_int("10", 1, 50), 10)
        self.assertEqual(_valid_int(10, 1, 50), 10)
        # Union 28 Dec: next92 plain-int refuses float ids/counts.
        self.assertIsNone(_valid_int(10.0, 1, 50))
        self.assertIsNone(_valid_int("51", 1, 50))
