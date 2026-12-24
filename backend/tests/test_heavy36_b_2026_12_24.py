"""Kepoli heavy36 Track B: qty/tip/fee unicode-digit spellings.

heavy35-B refused Arabic-Indic/superscript digit strings in the id and
points lanes, but the money/qty lanes still parsed them: Python's
Decimal()/int() and DRF Integer/Decimal fields accept Arabic-Indic and
fullwidth digits (and underscore spellings like "1_0"), so a tip, qty,
qty_decimal, drawer float, promo/loyalty decimal, admin money value or
delivery fee typed in a respelling nobody typed in ASCII moved real
money, and the checkout fingerprint canonicalised the respelling onto
the clean order (same-key replay returned it instead of mismatching).
The guest-COD duplicate fingerprint also ignored qty_decimal (0.5kg ==
2kg duplicate) and crashed int() on a superscript qty. Marketplace
fingerprint qty still modelled the pre-heavy32C lane (True/1.9 -> 1)
although execution now refuses both. Wallet OFF incl. legacy; the
wallet amount parser is guarded as the same shape, no lane enabled.
"""
from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase

AR = {"0": "\u0660", "1": "\u0661", "2": "\u0662", "3": "\u0663",
      "5": "\u0665"}
AR5 = AR["5"]
AR05 = AR["0"] + "." + AR["5"]
AR10 = AR["1"] + AR["0"]
FULLWIDTH_5 = "\uff15"
SUPERSCRIPT_2 = "\u00b2"


class TipSpellingTests(SimpleTestCase):
    def test_strict_tip_refuses_unicode_and_underscore(self):
        from menu.order_service import strict_tip_amount

        for bad in (AR5, FULLWIDTH_5, "1_0", AR05):
            self.assertIsNone(
                strict_tip_amount(bad, Decimal("100")), bad)
        self.assertEqual(
            strict_tip_amount("5.00", Decimal("100")), Decimal("5.00"))
        self.assertEqual(
            strict_tip_amount(5, Decimal("100")), Decimal("5.00"))

    def test_compute_order_tip_absorbs_unicode_as_no_tip(self):
        from menu.order_service import compute_order_tip

        self.assertEqual(
            compute_order_tip(AR5, Decimal("100")), Decimal("0"))
        self.assertEqual(
            compute_order_tip("5.00", Decimal("100")), Decimal("5.00"))


class FingerprintSpellingTests(SimpleTestCase):
    def _fp(self, data, source="direct"):
        from menu.order_service import checkout_idempotency_fingerprint

        return checkout_idempotency_fingerprint(data, source=source)

    def test_unicode_qty_tip_redeem_course_qty_decimal_distinct(self):
        clean = {"items": [{"slug": "x", "qty": 2, "course": 1,
                            "qty_decimal": "0.5"}],
                 "tip_amount": "5.00", "redeem_points": 10}
        for mutate in (
                {"items": [{"slug": "x", "qty": AR["2"], "course": 1,
                            "qty_decimal": "0.5"}]},
                {"items": [{"slug": "x", "qty": 2, "course": AR["1"],
                            "qty_decimal": "0.5"}]},
                {"items": [{"slug": "x", "qty": 2, "course": 1,
                            "qty_decimal": AR05}]},
                {"tip_amount": AR5},
                {"tip_amount": "1_0"},
                {"redeem_points": AR10},
        ):
            respelled = {**clean, **mutate}
            self.assertNotEqual(
                self._fp(clean), self._fp(respelled), mutate)
        # Clean respellings still replay.
        self.assertEqual(self._fp(clean), self._fp(
            {"items": [{"slug": "x", "qty": "2", "course": "1",
                        "qty_decimal": "0.500"}],
             "tip_amount": "5", "redeem_points": "10"}))

    def test_marketplace_qty_refused_spellings_distinct(self):
        clean = {"items": [{"slug": "x", "qty": 1}]}
        for bad_qty in (True, 1.9, AR["1"], "1_0", SUPERSCRIPT_2):
            self.assertNotEqual(
                self._fp(clean, "marketplace"),
                self._fp({"items": [{"slug": "x", "qty": bad_qty}]},
                         "marketplace"),
                bad_qty)
        # Lane-accepted spellings still replay (int clamp, integral
        # float, digit string).
        for ok_qty in (1, 1.0, "1", "+1"):
            self.assertEqual(
                self._fp(clean, "marketplace"),
                self._fp({"items": [{"slug": "x", "qty": ok_qty}]},
                         "marketplace"),
                ok_qty)


class QtyDecimalSpellingTests(SimpleTestCase):
    def test_parse_qty_decimal_refuses_unicode_underscore(self):
        from menu.shop_pricing import parse_qty_decimal

        for bad in (AR05, "0_5", FULLWIDTH_5):
            with self.assertRaises(ValueError, msg=bad):
                parse_qty_decimal(bad)
        self.assertEqual(parse_qty_decimal("0.5"), Decimal("0.500"))

    def test_pack_qty_refuses_unicode_underscore(self):
        from menu.shop_pricing import validate_pack_qty

        dish = SimpleNamespace(pack_step_qty=None, pack_min_qty=None)
        for bad in (AR["3"], "1_0"):
            with self.assertRaises(ValueError, msg=bad):
                validate_pack_qty(dish, bad)
        self.assertEqual(validate_pack_qty(dish, "3"), 3)


class OrderItemSerializerSpellingTests(SimpleTestCase):
    def test_unicode_item_lanes_refuse(self):
        from menu.views import OrderItemInputSerializer

        for data in (
                {"slug": "x", "qty": AR["2"]},
                {"slug": "x", "qty": 1, "qty_decimal": AR05},
                {"slug": "x", "qty": 1, "course": AR["1"]},
                {"slug": "x", "qty": 1, "option_ids": [AR["3"]]},
                {"slug": "x", "qty": "1_0"},
        ):
            ser = OrderItemInputSerializer(data=data)
            self.assertFalse(ser.is_valid(), data)
        ser = OrderItemInputSerializer(
            data={"slug": "x", "qty": "2", "qty_decimal": "0.5",
                  "course": "1", "option_ids": ["3"]})
        self.assertTrue(ser.is_valid(), ser.errors)


class MoneyLaneSpellingTests(SimpleTestCase):
    def test_admin_strict_money_refuses_unicode_underscore(self):
        from accounts.views import _strict_money_value

        self.assertIsNone(_strict_money_value(AR10))
        self.assertIsNone(_strict_money_value("1_0"))
        self.assertEqual(_strict_money_value("10.00"), Decimal("10.00"))

    def test_promo_decimal_refuses_unicode_underscore(self):
        from menu.views import _strict_promo_decimal

        self.assertIsNone(_strict_promo_decimal(AR10))
        self.assertIsNone(_strict_promo_decimal("1_0"))
        self.assertEqual(
            _strict_promo_decimal("10.00"), Decimal("10.00"))

    def test_wallet_amount_parser_refuses_unicode_underscore(self):
        from accounts.wallet_service import parse_cent_exact_amount

        for bad in (AR10, "1_0"):
            with self.assertRaises(ValueError, msg=bad):
                parse_cent_exact_amount(bad)
        self.assertEqual(
            parse_cent_exact_amount("10.00"), Decimal("10.00"))

    def test_drawer_money_field_refuses_unicode_underscore(self):
        from menu.serializers import DrawerAmountSerializer

        for bad in (AR10, "1_0"):
            ser = DrawerAmountSerializer(data={"amount": bad})
            self.assertFalse(ser.is_valid(), bad)
        ser = DrawerAmountSerializer(data={"amount": "10.00"})
        self.assertTrue(ser.is_valid(), ser.errors)

    def test_combo_qty_and_component_refuse_garbage_spellings(self):
        from menu.serializers import DishSerializer

        validate = DishSerializer().validate_combo_components
        for entry in ({"component_id": AR["1"], "qty": 1},
                      {"component_id": 1, "qty": AR["2"]},
                      {"component_id": 1, "qty": 1.9},
                      {"component_id": True, "qty": 1},
                      {"component_id": 1, "qty": True}):
            with self.assertRaises(Exception, msg=str(entry)):
                validate([entry])


class GuestCodFingerprintTests(SimpleTestCase):
    def test_weight_qty_counts_and_garbage_distinct_not_crash(self):
        from menu.guest_cod import _items_fingerprint

        half = _items_fingerprint(
            [{"slug": "x", "qty": 1, "qty_decimal": "0.5"}])
        two = _items_fingerprint(
            [{"slug": "x", "qty": 1, "qty_decimal": "2"}])
        self.assertNotEqual(half, two)
        # Stored line (Decimal qty_decimal) matches the request spelling.
        stored = [SimpleNamespace(
            dish_slug="x", qty=1, qty_decimal=Decimal("0.500"),
            options=[])]
        self.assertEqual(half, _items_fingerprint(stored))
        clean = _items_fingerprint([{"slug": "x", "qty": 2}])
        for bad in ({"slug": "x", "qty": SUPERSCRIPT_2},
                    {"slug": "x", "qty": AR["2"]},
                    {"slug": "x", "qty": 2,
                     "option_ids": [SUPERSCRIPT_2]}):
            self.assertNotEqual(
                clean, _items_fingerprint([bad]), bad)
