"""Heavy48 B money: shorthand/exponent plain-text residuals.

Fresh vs heavy47-B (parse_cent_exact_amount / flash discount /
coord-radius plain regex) and next65/66/67: the sibling guards
written as ``body.count(".") <= 1 and body.replace(".", "", 1)
.isdigit()`` refuse respelled/exponent text but still accept the
``.5`` / ``10.`` shorthand spellings, and several typed doors had
no plain-text guard at all (fee tiers, shop kg qty, DRF strict
decimal/float fields, table-session tender, photo-import price).
House rule: plain decimal text only for string money/qty
(``[+-]?[0-9]+(\\.[0-9]+)?``); JSON numbers unchanged.
Wallet OFF incl. legacy.
"""
from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase, TransactionTestCase
from rest_framework import serializers

SHORTHAND = (".5", "10.", "-.5", "+10.", " .5 ", "10. ")
EXPONENT = ("1e1", "1E1", "5e-1")


class StrictMoneyShorthandTests(SimpleTestCase):
    def test_shorthand_refused_plain_unchanged(self):
        from accounts.views import _strict_money_value

        for raw in SHORTHAND:
            with self.subTest(raw=raw):
                self.assertIsNone(_strict_money_value(raw))
        self.assertEqual(_strict_money_value("0.50"), Decimal("0.50"))
        self.assertEqual(_strict_money_value("10"), Decimal("10.00"))
        self.assertEqual(_strict_money_value(10.5), Decimal("10.50"))


class AdminFeePayoutShorthandTests(TransactionTestCase):
    def _create(self, **kw):
        from accounts.views import AdminCreateDeliveryJobView

        data = {"tenant_id": 999999, "order_number": "H48B-FEE-1"}
        data.update(kw)
        return AdminCreateDeliveryJobView().post(
            SimpleNamespace(data=data, user=None))

    def test_shorthand_fee_payout_refused(self):
        for kw in ({"delivery_fee": ".5"}, {"delivery_fee": "10."},
                   {"driver_payout": ".5"}, {"driver_payout": "10."}):
            with self.subTest(kw=kw):
                resp = self._create(**kw)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertIn("Invalid delivery_fee",
                              str(resp.data.get("detail")))

    def test_plain_fee_reaches_order_gate(self):
        resp = self._create(delivery_fee="10.00", driver_payout="0.50")
        self.assertEqual(resp.status_code, 404, resp.data)


class FeeTiersPlainTests(SimpleTestCase):
    def test_exponent_shorthand_fee_and_km_refused(self):
        from accounts.views import _validate_fee_tiers

        for tier in ({"km_up_to": 5, "fee": "1e1"},
                     {"km_up_to": 5, "fee": ".5"},
                     {"km_up_to": 5, "fee": "10."},
                     {"km_up_to": "1e1", "fee": "10.00"},
                     {"km_up_to": ".5", "fee": "10.00"},
                     {"km_up_to": "10.", "fee": "10.00"}):
            with self.subTest(tier=tier):
                cleaned, error = _validate_fee_tiers([tier])
                self.assertIsNone(cleaned)
                self.assertIsNotNone(error)

    def test_plain_tiers_unchanged(self):
        from accounts.views import _validate_fee_tiers

        cleaned, error = _validate_fee_tiers(
            [{"km_up_to": "5", "fee": "10.00"},
             {"km_up_to": None, "fee": 7.5}])
        self.assertIsNone(error)
        self.assertEqual(cleaned, [{"km_up_to": 5.0, "fee": 10.0},
                                   {"km_up_to": None, "fee": 7.5}])


class DeliveryConfigShorthandTests(SimpleTestCase):
    def test_typed_money_and_as_float_shorthand(self):
        from accounts.delivery_config import _as_float, _typed_money

        for raw in SHORTHAND:
            with self.subTest(raw=raw):
                self.assertIsNone(_typed_money(raw))
                self.assertEqual(_as_float(raw, 9.9), 9.9)
        self.assertEqual(_typed_money("0.50"), Decimal("0.50"))
        self.assertEqual(_as_float("0.5", 9.9), 0.5)
        self.assertEqual(_as_float(2, 9.9), 2.0)


class DrfFieldsPlainTests(SimpleTestCase):
    def test_quantized_money_shorthand_refused(self):
        from config.drf_fields import QuantizedMoneyField

        field = QuantizedMoneyField(max_digits=10, decimal_places=2)
        for raw in SHORTHAND:
            with self.subTest(raw=raw):
                with self.assertRaises(serializers.ValidationError):
                    field.to_internal_value(raw)
        self.assertEqual(field.to_internal_value("10.00"),
                         Decimal("10.00"))

    def test_strict_decimal_float_exponent_shorthand_refused(self):
        from config.drf_fields import StrictDecimalField, StrictFloatField

        dec = StrictDecimalField(max_digits=10, decimal_places=3)
        flt = StrictFloatField()
        for raw in SHORTHAND + EXPONENT:
            with self.subTest(raw=raw):
                with self.assertRaises(serializers.ValidationError):
                    dec.to_internal_value(raw)
                with self.assertRaises(serializers.ValidationError):
                    flt.to_internal_value(raw)
        self.assertEqual(dec.to_internal_value("0.500"),
                         Decimal("0.500"))
        self.assertEqual(flt.to_internal_value("33.5"), 33.5)
        self.assertEqual(flt.to_internal_value(33.5), 33.5)


class TipShorthandTests(SimpleTestCase):
    def test_tip_shorthand_refused(self):
        from menu.order_service import compute_order_tip, strict_tip_amount

        for raw in SHORTHAND:
            with self.subTest(raw=raw):
                self.assertIsNone(strict_tip_amount(raw, Decimal("100")))
                self.assertEqual(
                    compute_order_tip(raw, Decimal("100")), Decimal("0"))
        self.assertEqual(strict_tip_amount("0.50", Decimal("100")),
                         Decimal("0.50"))


class InvoiceAndImportShorthandTests(SimpleTestCase):
    def test_strict_invoice_amount_shorthand(self):
        from sales.services import _strict_invoice_amount

        for raw in SHORTHAND:
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    _strict_invoice_amount(raw)
        self.assertEqual(_strict_invoice_amount("10.00"),
                         Decimal("10.00"))

    def test_import_money_shorthand(self):
        from sales.views import _validate_settings_import_payload

        # Union 28 Dec: settings-import money keeps the carried
        # plain shorthand forms (.5/5./+99, next106 A pin);
        # padded/leading-zero respellings refuse in next104-106.
        for raw in SHORTHAND:
            with self.subTest(raw=raw):
                if raw != raw.strip() or raw.startswith("-"):
                    # Padded money refuses pre-wipe (next104 A).
                    with self.assertRaises(ValueError):
                        _validate_settings_import_payload(
                            [{"name": "Mains", "dishes": [
                                {"name": "Soup", "price": raw}]}], [])
                else:
                    _validate_settings_import_payload(
                        [{"name": "Mains", "dishes": [
                            {"name": "Soup", "price": raw}]}], [])
        _validate_settings_import_payload(
            [{"name": "Mains", "dishes": [
                {"name": "Soup", "price": "10.00"}]}], [])


class RadiusQtyTenderPricePlainTests(SimpleTestCase):
    def test_delivery_radius_shorthand(self):
        from tenancy.delivery_pricing import _strict_delivery_radius_km

        for raw in SHORTHAND:
            with self.subTest(raw=raw):
                self.assertIsNone(_strict_delivery_radius_km(raw))
        self.assertEqual(_strict_delivery_radius_km("0.5"), 0.5)

    def test_shop_qty_decimal_exponent_shorthand(self):
        from menu.shop_pricing import parse_qty_decimal

        for raw in SHORTHAND + EXPONENT:
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    parse_qty_decimal(raw)
        self.assertEqual(parse_qty_decimal("0.500"), Decimal("0.500"))
        self.assertEqual(parse_qty_decimal(2), Decimal("2.000"))

    def test_table_tender_exponent_shorthand(self):
        from menu.table_session_service import _finite_money

        for raw in SHORTHAND + EXPONENT:
            with self.subTest(raw=raw):
                self.assertIsNone(_finite_money(raw))
        self.assertEqual(_finite_money("10.00"), Decimal("10.00"))
        self.assertEqual(_finite_money(10.5), Decimal("10.5"))

    def test_photo_price_exponent_shorthand(self):
        from menu.photo_import import _clean_price

        for raw in SHORTHAND + EXPONENT:
            with self.subTest(raw=raw):
                self.assertIsNone(_clean_price(raw))
        self.assertEqual(_clean_price("45.50"), "45.50")
        self.assertEqual(_clean_price("45,50"), "45.50")

    def test_guest_fp_qty_shorthand_distinct(self):
        from menu.guest_cod import _fp_qty_decimal

        for raw in SHORTHAND + EXPONENT:
            with self.subTest(raw=raw):
                self.assertIsInstance(_fp_qty_decimal(raw), tuple)
        self.assertEqual(_fp_qty_decimal("0.500"), "0.5")
        self.assertEqual(_fp_qty_decimal(Decimal("0.500")), "0.5")
