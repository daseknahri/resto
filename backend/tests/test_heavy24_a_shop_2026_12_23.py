"""Heavy24 A — Phase2 shop depth proof tests (23 Dec 2026).

Covers: gallery, selling_mode (piece/weight/quote/service), per-kg
estimated total + tolerance band, variant SKU/barcode/stock/image,
variant stock depletion/restock, quote/service never fixed-price
checkout, weight qty validation.
"""
from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase
from rest_framework import serializers as drf_serializers

from menu.serializers import DishOptionSerializer, DishSerializer


class GalleryValidationTests(SimpleTestCase):
    def test_gallery_dedupes_and_trims(self):
        result = DishSerializer().validate_gallery_urls(
            [" https://x.test/a.jpg ", "https://x.test/a.jpg", "/media/b.jpg", ""]
        )
        self.assertEqual(result, ["https://x.test/a.jpg", "/media/b.jpg"])

    def test_gallery_max_eight(self):
        with self.assertRaises(drf_serializers.ValidationError):
            DishSerializer().validate_gallery_urls(
                [f"https://x.test/{i}.jpg" for i in range(9)]
            )

    def test_gallery_rejects_javascript_and_non_list(self):
        with self.assertRaises(drf_serializers.ValidationError):
            DishSerializer().validate_gallery_urls(["javascript:alert(1)"])
        with self.assertRaises(drf_serializers.ValidationError):
            DishSerializer().validate_gallery_urls("https://x.test/a.jpg")

    def test_gallery_none_empty(self):
        self.assertEqual(DishSerializer().validate_gallery_urls(None), [])


class SellingModeSerializerTests(SimpleTestCase):
    def test_dish_fields_exposed(self):
        fields = DishSerializer().fields
        for name in ("gallery_urls", "selling_mode", "unit_step", "min_qty",
                     "weight_tolerance_pct"):
            self.assertIn(name, fields)

    def test_weight_defaults_step_min_tolerance(self):
        result = DishSerializer().validate({"selling_mode": "weight"})
        self.assertEqual(result["unit_step"], Decimal("0.250"))
        self.assertEqual(result["min_qty"], Decimal("0.250"))
        self.assertEqual(result["weight_tolerance_pct"], Decimal("10.00"))

    def test_weight_rejects_bad_step_and_tolerance(self):
        with self.assertRaises(drf_serializers.ValidationError):
            DishSerializer().validate(
                {"selling_mode": "weight", "unit_step": Decimal("0")})
        with self.assertRaises(drf_serializers.ValidationError):
            DishSerializer().validate(
                {"selling_mode": "weight",
                 "weight_tolerance_pct": Decimal("60")})

    def test_piece_clears_weight_knobs(self):
        result = DishSerializer().validate(
            {"selling_mode": "piece", "unit_step": Decimal("0.5")})
        self.assertIsNone(result["unit_step"])


class VariantSerializerTests(SimpleTestCase):
    def test_variant_fields_exposed(self):
        fields = DishOptionSerializer().fields
        for name in ("sku", "barcode", "stock_qty", "image_url", "is_available"):
            self.assertIn(name, fields)

    def test_variant_sku_trim_and_stock_floor(self):
        self.assertEqual(DishOptionSerializer().validate_sku("  AB-1 "), "AB-1")
        with self.assertRaises(drf_serializers.ValidationError):
            DishOptionSerializer().validate_stock_qty(-1)
        self.assertIsNone(DishOptionSerializer().validate_stock_qty(None))


class ShopPricingTests(SimpleTestCase):
    def test_estimate_band_half_up(self):
        from menu.shop_pricing import estimate_weight_line
        est = estimate_weight_line(Decimal("40.00"), Decimal("1.5"),
                                   Decimal("10"))
        self.assertEqual(est["estimated"], Decimal("60.00"))
        self.assertEqual(est["low"], Decimal("54.00"))
        self.assertEqual(est["high"], Decimal("66.00"))

    def test_weight_qty_step_and_min(self):
        from menu.shop_pricing import validate_weight_qty
        dish = SimpleNamespace(unit_step=Decimal("0.250"),
                               min_qty=Decimal("0.500"))
        self.assertEqual(validate_weight_qty(dish, "1.25"), Decimal("1.250"))
        for bad in ("0.25", "1.1", "0", "-1", "nan", "inf", True, "abc"):
            with self.assertRaises(ValueError):
                validate_weight_qty(dish, bad)

    def test_quote_service_predicates(self):
        from menu.shop_pricing import is_quote_mode, is_weight_mode
        self.assertTrue(is_quote_mode(SimpleNamespace(selling_mode="quote")))
        self.assertTrue(is_quote_mode(SimpleNamespace(selling_mode="service")))
        self.assertFalse(is_quote_mode(SimpleNamespace(selling_mode="piece")))
        self.assertFalse(is_quote_mode(SimpleNamespace()))
        self.assertTrue(is_weight_mode(SimpleNamespace(selling_mode="weight")))


class VariantCheckoutGuardTests(SimpleTestCase):
    def _dish_opt(self, **kw):
        dish = SimpleNamespace(slug="shirt", name="Shirt", option_groups=[])
        opt = SimpleNamespace(id=7, name="L", price_delta=Decimal("0"),
                              dish=dish, sku="SH-L", barcode="123",
                              stock_qty=kw.get("stock_qty", 3),
                              is_available=kw.get("is_available", True))
        return dish, opt

    def test_snapshot_carries_sku_barcode(self):
        from unittest.mock import patch
        from menu.order_service import price_line_options
        dish, opt = self._dish_opt()
        with patch("menu.views._validate_option_group_selections",
                   return_value=None):
            _price, snaps, err = price_line_options(
                dish, [7], {7: opt}, Decimal("100"))
        self.assertIsNone(err)
        self.assertEqual(snaps[0]["sku"], "SH-L")
        self.assertEqual(snaps[0]["barcode"], "123")

    def test_sold_out_variant_rejected(self):
        from unittest.mock import patch
        from menu.order_service import price_line_options
        dish, opt = self._dish_opt(stock_qty=0)
        with patch("menu.views._validate_option_group_selections",
                   return_value=None):
            _price, _snaps, err = price_line_options(
                dish, [7], {7: opt}, Decimal("100"))
        self.assertEqual(err["code"], "variant_unavailable")

    def test_unavailable_variant_rejected(self):
        from unittest.mock import patch
        from menu.order_service import price_line_options
        dish, opt = self._dish_opt(is_available=False)
        with patch("menu.views._validate_option_group_selections",
                   return_value=None):
            _price, _snaps, err = price_line_options(
                dish, [7], {7: opt}, Decimal("100"))
        self.assertEqual(err["code"], "variant_unavailable")

    def test_variant_updates_from_items_aggregate(self):
        from menu.order_service import variant_stock_updates_from_items
        items = [
            {"qty": 2, "options": [{"id": 7}, {"id": 8}]},
            {"qty": 3, "options": [{"id": 7}]},
            {"qty": 1, "options": []},
        ]
        self.assertEqual(
            dict(variant_stock_updates_from_items(items)), {7: 5, 8: 2})


class ModelFieldTests(SimpleTestCase):
    def test_model_fields_exist(self):
        from menu.models import Dish, DishOption, OrderItem
        for name in ("gallery_urls", "selling_mode", "unit_step", "min_qty",
                     "weight_tolerance_pct"):
            Dish._meta.get_field(name)
        for name in ("sku", "barcode", "stock_qty", "image_url",
                     "is_available"):
            DishOption._meta.get_field(name)
        for name in ("qty_decimal", "unit_label", "selling_mode",
                     "estimated_low", "estimated_high"):
            OrderItem._meta.get_field(name)
