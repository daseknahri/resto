"""Heavy58 B money strictness: marketplace promo stored-money parity.

Base heavy57 integrate ab9cdd18. Fresh cluster (heavy55/57-B
residuals, disjoint from heavy43-57-B and next81):

1. Marketplace checkout auto-promo ``min_order_amount`` gate
   (accounts/views) read the stored threshold with bare
   ``Decimal(str(_p.min_order_amount or "0"))`` while the direct
   checkout lanes (code + auto promo, heavy55 B) use
   ``menu.views._stored_threshold_value``. Respelled stored text
   (Arabic-Indic/fullwidth, underscore, exponent, ".5"/"10."
   shorthand) and sub-cent text coerced into the threshold, True
   read as a 1 MAD minimum, so a promo whose minimum was never
   typed in plain cent-exact form applied on the marketplace
   while the same row was refused direct. Unreadable now fails
   closed (promo skipped), plain/Decimal/None unchanged.
2. ``_promo_badge_from_denorm`` discount format: bare
   ``Decimal(str(discount_value))`` rendered respelled/sub-cent
   denorm text as a clean badge ("1_0" -> "10% off",
   "12.345" -> "12% off", fixed "-1_0 off" / "-10.005 off"),
   the heavy57-B flash-sale format sibling. Plain cent-exact
   only via ``_stored_money_value``; unreadable keeps scanning
   for a usable promo, plain badges byte-identical.

House rule: plain-decimal text only, regex
[+-]?[0-9]+(\\.[0-9]+)? after strip, cent-exact for money
strings, huge refused; plain text incl. trailing-zero
"10.500", JSON numbers, Decimal and None unchanged.
"""
from decimal import Decimal
from datetime import datetime
from zoneinfo import ZoneInfo

from django.test import SimpleTestCase

RESPELLED = (
    "١٠", "１０", "1_0", "1e1", ".5", "10.", "+.5", " 1_0 ",
)
SUBCENT = ("10.505", "0.001")
PLAIN_BAD = ("NaN", "Infinity", "-Infinity", "inf")
HUGE = "9" * 40
BAD = RESPELLED + SUBCENT + PLAIN_BAD + (HUGE,)


def _denorm(promo_type, discount_value):
    return {
        "promo_type": promo_type,
        "discount_value": discount_value,
        "days": [],
        "time_start": "",
        "time_end": "",
        "active_from": None,
        "active_until": None,
    }


class PromoBadgeStoredMoneyTests(SimpleTestCase):
    def _badge(self, promos):
        from accounts.views import _promo_badge_from_denorm

        now = datetime(2026, 12, 26, 12, 0, tzinfo=ZoneInfo("UTC"))
        return _promo_badge_from_denorm(promos, now_local=now)

    def test_percentage_respelled_subcent_no_badge(self):
        for bad in BAD + (True, float("nan"), float("inf")):
            with self.subTest(value=repr(bad)):
                self.assertIsNone(
                    self._badge([_denorm("percentage", bad)]))

    def test_fixed_respelled_subcent_no_badge(self):
        for bad in BAD + (True, float("nan"), float("inf")):
            with self.subTest(value=repr(bad)):
                self.assertIsNone(
                    self._badge([_denorm("fixed", bad)]))

    def test_unreadable_badge_keeps_scanning(self):
        promos = [_denorm("percentage", "1_0"),
                  _denorm("percentage", "15.00")]
        self.assertEqual(self._badge(promos), "15% off")

    def test_plain_badges_unchanged(self):
        self.assertEqual(
            self._badge([_denorm("percentage", "20.00")]), "20% off")
        self.assertEqual(
            self._badge([_denorm("percentage", "12.50")]), "12% off")
        self.assertEqual(
            self._badge([_denorm("percentage", "10.500")]), "10% off")
        self.assertEqual(
            self._badge([_denorm("fixed", "5.00")]), "-5.00 off")
        self.assertEqual(
            self._badge([_denorm("fixed", 5)]), "-5 off")
        self.assertEqual(
            self._badge([_denorm("fixed", Decimal("5.00"))]),
            "-5.00 off")
        self.assertEqual(
            self._badge([_denorm("free_delivery", "1_0")]),
            "Free delivery")
        self.assertIsNone(self._badge([_denorm("percentage", "0")]))
        self.assertIsNone(self._badge([_denorm("percentage", None)]))
        self.assertIsNone(self._badge([_denorm("percentage", "")]))


class MarketplacePromoMinOrderTests(SimpleTestCase):
    """The marketplace gate must judge the stored minimum with the
    same plain cent-exact threshold reader as direct checkout."""

    def test_threshold_reader_is_the_direct_lane_reader(self):
        import inspect

        from accounts import views as accounts_views

        src = inspect.getsource(accounts_views)
        self.assertIn("_stored_threshold_value", src)
        self.assertNotIn("min_order_amount or", src)

    def test_unreadable_minimum_fails_closed(self):
        from menu.views import _stored_threshold_value

        for bad in BAD + (True, float("nan"), float("inf"), ""):
            with self.subTest(value=repr(bad)):
                self.assertIsNone(_stored_threshold_value(bad))

    def test_plain_minimum_unchanged(self):
        from menu.views import _stored_threshold_value

        self.assertEqual(_stored_threshold_value(None), Decimal("0"))
        self.assertEqual(
            _stored_threshold_value("10.50"), Decimal("10.50"))
        self.assertEqual(
            _stored_threshold_value("10.500"), Decimal("10.500"))
        self.assertEqual(
            _stored_threshold_value(Decimal("10.50")),
            Decimal("10.50"))
        self.assertEqual(_stored_threshold_value(0), Decimal("0"))
