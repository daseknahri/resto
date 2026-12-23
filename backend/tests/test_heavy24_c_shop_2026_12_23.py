"""Heavy24 C (shop/other-business + onboarding) proof tests, 23 Dec 2026.

Fresh gaps off heavy24 integrate 6bbea0c9:
- qty_decimal=0 was falsy, so all three order paths silently fell back
  to the integer qty (0 kg became 1 kg instead of a refusal).
- parse_qty_decimal rounded 0.2499 kg up to a valid 0.250 step.
- Weight min_qty could be below / not a multiple of unit_step, so the
  FE snap produced a qty the backend then refused.
- Gallery accepted non-strings, bare https://, whitespace/control and
  /media/../ traversal URLs.
- Variant sku/barcode silently truncated at 64 chars (collisions) and
  accepted control characters; product attributes likewise.
- Quote/service-only WhatsApp handoff quoted "Total: 0 USD" and a
  delivery minimum blocked the devis request entirely.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.core.cache import cache
from django.test import SimpleTestCase
from rest_framework import serializers as drf_serializers
from rest_framework.test import APIRequestFactory

from menu.serializers import DishOptionSerializer, DishSerializer
from menu.views import OrderHandoffView


class WeightQtyTruthTests(SimpleTestCase):
    def test_parse_rejects_sub_gram_rounding(self):
        from menu.shop_pricing import parse_qty_decimal, validate_weight_qty
        dish = SimpleNamespace(unit_step=Decimal("0.250"),
                               min_qty=Decimal("0.250"))
        for bad in ("0.2499", "0.2504", "1.0001"):
            with self.assertRaises(ValueError):
                validate_weight_qty(dish, bad)
        self.assertEqual(parse_qty_decimal("1.2500"), Decimal("1.250"))

    def test_min_must_be_step_multiple(self):
        for attrs in (
            {"selling_mode": "weight", "unit_step": Decimal("0.250"),
             "min_qty": Decimal("0.300")},
            {"selling_mode": "weight", "unit_step": Decimal("0.500"),
             "min_qty": Decimal("0.250")},
        ):
            with self.assertRaises(drf_serializers.ValidationError):
                DishSerializer().validate(attrs)
        ok = DishSerializer().validate(
            {"selling_mode": "weight", "unit_step": Decimal("0.250"),
             "min_qty": Decimal("0.500")})
        self.assertEqual(ok["min_qty"], Decimal("0.500"))


class GalleryStrictTests(SimpleTestCase):
    def test_gallery_rejects_malformed_urls(self):
        for bad in (
            ["https://"],
            ["https://x.test/a b.jpg"],
            ['https://x.test/a".jpg'],
            ["/media/../secret.jpg"],
            ["/media/%2e%2e/secret.jpg"],
            [123],
            [{"url": "https://x.test/a.jpg"}],
            ["https:\\\\x.test\\a.jpg"],
        ):
            with self.assertRaises(drf_serializers.ValidationError, msg=repr(bad)):
                DishSerializer().validate_gallery_urls(bad)

    def test_gallery_still_accepts_good_urls(self):
        self.assertEqual(
            DishSerializer().validate_gallery_urls(
                ["https://x.test/a.jpg?v=2", "/media/shop/b.jpg"]),
            ["https://x.test/a.jpg?v=2", "/media/shop/b.jpg"])


class SkuBarcodeStrictTests(SimpleTestCase):
    def test_variant_sku_barcode_not_truncated(self):
        for field in ("validate_sku", "validate_barcode"):
            with self.assertRaises(drf_serializers.ValidationError):
                getattr(DishOptionSerializer(), field)("X" * 65)
            with self.assertRaises(drf_serializers.ValidationError):
                getattr(DishOptionSerializer(), field)("AB\nCD")
            self.assertEqual(
                getattr(DishOptionSerializer(), field)("  AB-1 "), "AB-1")

    def test_attribute_sku_barcode_reject_controls(self):
        for key in ("sku", "barcode"):
            with self.assertRaises(drf_serializers.ValidationError):
                DishSerializer().validate_attributes({key: "AB\tCD"})


class _QuoteHandoffView(OrderHandoffView):
    test_profile = None
    test_dishes = {}

    def _profile_for_tenant(self, tenant):
        return self.__class__.test_profile

    def _fetch_dishes(self, slugs, can_preview):
        return self.__class__.test_dishes

    def _fetch_options(self, option_ids, can_preview):
        return {}

    def _can_preview_unpublished(self, tenant):
        return False


class QuoteHandoffTruthTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.factory = APIRequestFactory()
        self.tenant = SimpleNamespace(
            id=1, name="Shop Demo",
            plan=SimpleNamespace(can_whatsapp_order=True, can_checkout=True),
        )
        self.profile = SimpleNamespace(
            is_menu_temporarily_disabled=False, menu_disabled_note="",
            is_menu_published=True, is_open=True,
            whatsapp="+212600971900", phone="", menu_only_mode=True,
            delivery_enabled=True, delivery_fee=Decimal("10.00"),
            delivery_per_km=Decimal("0"), delivery_minimum_order=Decimal("100"),
            business_hours_schedule={}, timezone="Africa/Casablanca",
        )
        _QuoteHandoffView.test_profile = self.profile
        _QuoteHandoffView.test_dishes = {
            "cleaning": SimpleNamespace(
                slug="cleaning", name="Deep cleaning", price=Decimal("0"),
                currency="MAD", category_id=1, selling_mode="service",
                option_groups=SimpleNamespace(all=lambda: []),
            ),
            "dates": SimpleNamespace(
                slug="dates", name="Dates", price=Decimal("40.00"),
                currency="MAD", category_id=1, selling_mode="weight",
                unit_step=Decimal("0.250"), min_qty=Decimal("0.250"),
                weight_tolerance_pct=Decimal("10"),
                option_groups=SimpleNamespace(all=lambda: []),
            ),
        }

    def _post(self, payload):
        request = self.factory.post("/api/order-handoff/", payload, format="json")
        request.tenant = self.tenant
        with patch("menu.views._is_restaurant_currently_open", return_value=True):
            return _QuoteHandoffView.as_view()(request)

    def test_quote_only_delivery_not_blocked_or_zero_totalled(self):
        response = self._post({
            "items": [{"slug": "cleaning", "qty": 1}],
            "fulfillment_type": "delivery",
            "customer_name": "Sara", "customer_phone": "+212600000001",
            "delivery_address": "Rue 12, Tanger",
        })
        self.assertEqual(response.status_code, 200, response.data)
        self.assertIn("quote request", response.data["message"])
        self.assertNotIn("Total: 0", response.data["message"])
        self.assertNotIn("USD", response.data["message"])
        self.assertIsNone(response.data["total"])
        self.assertIsNone(response.data["subtotal"])
        self.assertTrue(response.data["quote_request_only"])
        self.assertEqual(response.data["currency"], "MAD")

    def test_weight_zero_qty_decimal_refused_not_one_kg(self):
        response = self._post({
            "items": [{"slug": "dates", "qty": 1, "qty_decimal": "0"}],
            "fulfillment_type": "pickup", "customer_name": "Sara",
        })
        self.assertEqual(response.status_code, 400, response.data)
        self.assertEqual(response.data["code"], "invalid_weight_qty")
