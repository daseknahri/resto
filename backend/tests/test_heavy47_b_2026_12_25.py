"""Heavy47 B money/idempotency: plain-text residuals.

Fresh vs heavy46-B/next66/next67 (heal amount, admin
_strict_money_value, admin delivery fee/payout plain lanes are
next67's, not duplicated):

1. ``parse_cent_exact_amount`` (core client-money parser behind
   admin bonus/fund and sibling doors) refused respelled/
   underscore text (heavy36) but Decimal() still parsed exponent
   ("1e2" -> 100.00), ".5" and "10." spellings onto an amount
   never typed in plain form. String money is plain decimal text
   only (house regex); JSON numbers/Decimal unchanged.
2. Flash-sale ``_parse_flash_sale_discount`` same residual:
   "1e1" -> 10% discount, ".5"/"10." accepted. Plain text only.
3. Coordinate/radius parsers feeding delivery-fee distance and
   zone eligibility (``_parse_coord``, ``_validate_radius``,
   ``_valid_polygon``, driver-destination ``radius_km``) float()-
   parsed respelled/underscore/exponent text ("33_5" is garbage
   but Arabic-Indic/fullwidth digits and "3.35e1" parsed) onto
   coordinates/radii never typed in plain form. Plain text only
   for strings; JSON numbers unchanged. Wallet OFF incl. legacy.
"""
from decimal import Decimal

from django.test import SimpleTestCase

AR33 = "٣٣.٥"      # Arabic-Indic 33.5
FW10 = "１０"        # fullwidth 10
PLAIN_BAD = ("1e2", "1E2", ".5", "10.", "1_0", " 1e1 ")


class ParseCentExactPlainTests(SimpleTestCase):
    def test_exponent_and_shorthand_refused(self):
        from accounts.wallet_service import parse_cent_exact_amount

        for bad in PLAIN_BAD + ("9.9e1", "1e-2"):
            with self.subTest(amount=bad):
                with self.assertRaises(ValueError):
                    parse_cent_exact_amount(bad)

    def test_plain_and_numbers_unchanged(self):
        from accounts.wallet_service import parse_cent_exact_amount

        self.assertEqual(parse_cent_exact_amount("10.00"),
                         Decimal("10.00"))
        self.assertEqual(parse_cent_exact_amount(" 10.00 "),
                         Decimal("10.00"))
        self.assertEqual(parse_cent_exact_amount("-5"),
                         Decimal("-5.00"))
        self.assertEqual(parse_cent_exact_amount(10), Decimal("10.00"))
        self.assertEqual(parse_cent_exact_amount(10.5),
                         Decimal("10.50"))
        self.assertEqual(parse_cent_exact_amount(Decimal("1E+2")),
                         Decimal("100.00"))


class FlashDiscountPlainTests(SimpleTestCase):
    def test_exponent_and_shorthand_refused(self):
        from accounts.views import _parse_flash_sale_discount

        for bad in ("1e1", "1E1", ".5", "10.", "5e-1"):
            with self.subTest(discount=bad):
                self.assertIsNone(_parse_flash_sale_discount(bad))

    def test_plain_unchanged(self):
        from accounts.views import _parse_flash_sale_discount

        self.assertEqual(_parse_flash_sale_discount("15"),
                         Decimal("15"))
        self.assertEqual(_parse_flash_sale_discount("12.50"),
                         Decimal("12.50"))
        self.assertEqual(_parse_flash_sale_discount(15), Decimal("15"))


class CoordRadiusPlainTests(SimpleTestCase):
    def test_parse_coord_respelled_refused(self):
        from accounts.views import _parse_coord

        for bad in (AR33, FW10, "3.35e1", "1_0", ".5", "33."):
            with self.subTest(coord=bad):
                self.assertIsNone(_parse_coord(bad, -90, 90))
        self.assertEqual(_parse_coord("33.5", -90, 90), 33.5)
        self.assertEqual(_parse_coord(33.5, -90, 90), 33.5)
        self.assertEqual(_parse_coord("-7.6", -180, 180), -7.6)

    def test_validate_radius_respelled_refused(self):
        from accounts.views import _validate_radius

        for bad in (FW10, "1e1", "1_0", ".5", "10."):
            with self.subTest(radius=bad):
                radius, error = _validate_radius(bad)
                self.assertIsNone(radius)
                self.assertIsNotNone(error)
        self.assertEqual(_validate_radius("10"), (10.0, None))
        self.assertEqual(_validate_radius(10), (10.0, None))

    def test_valid_polygon_respelled_refused(self):
        from accounts.views import _valid_polygon

        good = [{"lat": 33.5, "lng": -7.6}] * 3
        self.assertTrue(_valid_polygon(good))
        self.assertTrue(_valid_polygon(
            [{"lat": "33.5", "lng": "-7.6"}] * 3))
        for bad_pt in ({"lat": AR33, "lng": -7.6},
                       {"lat": "3.35e1", "lng": -7.6},
                       {"lat": 33.5, "lng": "-7_6"}):
            with self.subTest(pt=str(bad_pt)):
                self.assertFalse(_valid_polygon([bad_pt] * 3))
