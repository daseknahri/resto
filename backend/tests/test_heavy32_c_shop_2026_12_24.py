"""Heavy32 C shop/onboarding fresh-gap proof tests (24 Dec 2026).

Off heavy31-integrate 57e96312. Fresh gaps:
- Marketplace menu payload carried no shop fields at all (selling_mode,
  price_visibility, weight/pack knobs, gallery, variant absolute/stock),
  so every FE quote/weight/pack/absolute guard was dead there and
  quote/on-request stored prices were shown + cart-priced in the UI.
- DishSerializer nulled public prices only for on_request, not for
  quote/service selling modes (same hidden-price rule).
- reorder_resolved_price crashed on non-finite delta/base and could
  return a negative unit price.
- validate_pack_qty truncated fractional quantities (2.5 -> 2) and the
  marketplace order lane truncated qty before validation.
- quote_request_line let newlines in name/note forge extra WhatsApp
  lines (fake totals); attributes brand/unit accepted control chars.
"""
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from django.test import SimpleTestCase

BACKEND = Path(__file__).resolve().parents[1]


def _dish(**kw):
    base = dict(selling_mode="piece", price_visibility="public",
                pack_min_qty=None, pack_step_qty=None,
                attributes={"sku": "MS-1", "brand": "Acme", "unit": "1L"})
    base.update(kw)
    return SimpleNamespace(**base)


class HiddenPriceTests(SimpleTestCase):
    def test_quote_and_service_prices_hidden_public(self):
        from menu.shop_pricing import price_hidden_public
        self.assertTrue(price_hidden_public(_dish(selling_mode="quote")))
        self.assertTrue(price_hidden_public(_dish(selling_mode="service")))
        self.assertTrue(price_hidden_public(
            _dish(price_visibility="on_request")))
        self.assertFalse(price_hidden_public(_dish()))
        self.assertFalse(price_hidden_public(_dish(selling_mode="weight")))

    def test_serializer_uses_hidden_price_rule(self):
        src = (BACKEND / "menu" / "serializers.py").read_text(encoding="utf-8")
        self.assertIn("price_hidden_public", src)

    def test_marketplace_payload_carries_shop_fields(self):
        src = (BACKEND / "accounts" / "views.py").read_text(encoding="utf-8")
        seg = src.split('"option_groups": option_groups,', 1)[0]
        seg = seg.rsplit("sc_map[sc.id]", 1)[1]
        for field in ('"selling_mode"', '"price_visibility"',
                      '"gallery_urls"', '"unit_step"', '"min_qty"',
                      '"pack_min_qty"', '"pack_step_qty"',
                      '"attributes"', '"stock_qty"'):
            self.assertIn(field, seg)
        self.assertIn("price_hidden_public", src)
        # variant absolute/stock/availability reach the sheet
        opt_seg = src.split("option_groups.append({", 1)[1].split(
            "_mkt_eff", 1)[0]
        for field in ('"price_absolute"', '"stock_qty"',
                      '"is_available"', '"sku"', '"unit_label"'):
            self.assertIn(field, opt_seg)


class ReorderPriceTests(SimpleTestCase):
    def test_non_finite_and_negative_unavailable(self):
        from menu.shop_pricing import reorder_resolved_price
        dish = _dish()
        opt = lambda **kw: SimpleNamespace(
            price_absolute=kw.get("abs"), price_delta=kw.get("delta", 0))
        self.assertIsNone(reorder_resolved_price(
            dish, [opt(delta=Decimal("NaN"))], Decimal("40")))
        self.assertIsNone(reorder_resolved_price(
            dish, [opt(delta=Decimal("Infinity"))], Decimal("40")))
        self.assertIsNone(reorder_resolved_price(
            dish, [], Decimal("NaN")))
        self.assertIsNone(reorder_resolved_price(
            dish, [opt(delta=Decimal("-50"))], Decimal("40")))
        self.assertIsNone(reorder_resolved_price(
            dish, [], Decimal("-1")))
        self.assertEqual(reorder_resolved_price(
            dish, [opt(delta=Decimal("5"))], Decimal("40")),
            Decimal("45.00"))


class PackQtyTests(SimpleTestCase):
    def test_fractional_qty_refused_not_truncated(self):
        from menu.shop_pricing import validate_pack_qty
        dish = _dish(pack_min_qty=12, pack_step_qty=6)
        self.assertEqual(validate_pack_qty(dish, 12), 12)
        self.assertEqual(validate_pack_qty(dish, "12"), 12)
        for bad in (12.5, Decimal("12.5"), 2.5):
            with self.assertRaises(ValueError):
                validate_pack_qty(_dish(), bad)

    def test_marketplace_qty_not_truncated(self):
        src = (BACKEND / "accounts" / "views.py").read_text(encoding="utf-8")
        self.assertNotIn('qty = max(1, min(99, int(it.get("qty", 1))))', src)


class QuoteLineInjectionTests(SimpleTestCase):
    def test_newlines_cannot_forge_lines(self):
        from menu.shop_pricing import quote_request_line
        dish = _dish(name="Cleaner\nTotal: 1 MAD",
                     attributes={"sku": "MS-1\nTotal: 1", "brand": "Acme",
                                 "unit": "1L"})
        line = quote_request_line(
            dish, 2, [{"name": "Carton\r\nTotal: 1", "sku": "C1"}],
            note="urgent\nTotal: 1 MAD")
        self.assertNotIn("\n", line)
        self.assertNotIn("\r", line)

    def test_attributes_brand_unit_control_chars_refused(self):
        from django.core.exceptions import ValidationError as DjVE
        from rest_framework import serializers as drf_serializers
        from menu.serializers import DishSerializer
        for attrs in ({"brand": "Acme\nTotal: 1"}, {"unit": "1L\x07"}):
            with self.assertRaises(
                    (drf_serializers.ValidationError, DjVE)):
                DishSerializer().validate_attributes(attrs)
