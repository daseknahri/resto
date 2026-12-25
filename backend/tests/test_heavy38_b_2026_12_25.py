"""Kepoli heavy38 Track B: ModelSerializer money strictness.

heavy36/37-B refused unicode/underscore digit spellings in the
hand-rolled money parsers, but the ModelSerializer money fields were
never swept: DRF's stock DecimalField/IntegerField/FloatField parse
Arabic-Indic and fullwidth digits and "1_0" underscore spellings
(Decimal()/int()/float() accept them), so a dish price, option delta,
delivery fee (the heavy37-C owner pricing editor), COD cap, VAT rate
or plan price typed in a respelling moved real money. FloatField also
converts True to 1.0 before any validator runs, so the profile
radius bool guard was dead code and lat/lng True persisted as 1.0.
Wallet OFF incl. legacy; no wallet lane touched.
"""
from decimal import Decimal

from django.test import SimpleTestCase

AR45 = "\u0664\u0665"          # Arabic-Indic 45
AR10 = "\u0661\u0660"          # Arabic-Indic 10
AR5 = "\u0665"
FULLWIDTH_5 = "\uff15"
BAD_DECIMAL = (AR45, FULLWIDTH_5, "4_5")
BAD_INT = (AR10, FULLWIDTH_5, "1_0")


def _valid(serializer_cls, data):
    serializer = serializer_cls(data=data, partial=True)
    return serializer.is_valid(), serializer


class DishMoneySerializerTests(SimpleTestCase):
    def test_dish_price_cost_min_qty_refuse_respellings(self):
        from menu.serializers import DishSerializer

        for field in ("price", "cost_price", "min_qty", "unit_step",
                      "weight_tolerance_pct"):
            for bad in BAD_DECIMAL:
                ok, ser = _valid(DishSerializer, {field: bad})
                self.assertFalse(ok, (field, bad, ser.validated_data))
            ok, ser = _valid(DishSerializer, {field: "45.50"})
            self.assertTrue(ok, (field, ser.errors))
            self.assertEqual(ser.validated_data[field], Decimal("45.50"))

    def test_dish_int_lanes_refuse_respellings(self):
        from menu.serializers import DishSerializer

        for field in ("pack_min_qty", "pack_step_qty", "stock_qty",
                      "low_stock_threshold", "position"):
            for bad in BAD_INT:
                ok, ser = _valid(DishSerializer, {field: bad})
                self.assertFalse(ok, (field, bad, ser.validated_data))
            ok, ser = _valid(DishSerializer, {field: "10"})
            self.assertTrue(ok, (field, ser.errors))
            self.assertEqual(ser.validated_data[field], 10)

    def test_option_price_lanes_refuse_respellings(self):
        from menu.serializers import DishOptionSerializer, OptionInGroupSerializer

        for cls in (DishOptionSerializer, OptionInGroupSerializer):
            for field in ("price_delta", "price_absolute"):
                for bad in BAD_DECIMAL:
                    ok, ser = _valid(cls, {field: bad})
                    self.assertFalse(ok, (cls.__name__, field, bad))
                ok, ser = _valid(cls, {field: "5.00"})
                self.assertTrue(ok, (cls.__name__, field, ser.errors))

    def test_happy_hour_percent_and_category_tva_refuse(self):
        from menu.serializers import CategorySerializer, HappyHourSerializer

        for bad in BAD_INT:
            ok, _ = _valid(HappyHourSerializer, {"percent_off": bad})
            self.assertFalse(ok, bad)
        ok, ser = _valid(HappyHourSerializer, {"percent_off": "10"})
        self.assertTrue(ok, ser.errors)
        for bad in BAD_DECIMAL:
            ok, _ = _valid(CategorySerializer, {"tva_rate": bad})
            self.assertFalse(ok, bad)
        ok, ser = _valid(CategorySerializer, {"tva_rate": "10.00"})
        self.assertTrue(ok, ser.errors)

    def test_ingredient_and_recipe_money_refuse(self):
        from menu.serializers import IngredientSerializer, RecipeLineSerializer

        for field in ("stock_quantity", "low_stock_threshold",
                      "cost_per_unit"):
            for bad in BAD_DECIMAL:
                ok, _ = _valid(IngredientSerializer, {field: bad})
                self.assertFalse(ok, (field, bad))
            ok, ser = _valid(IngredientSerializer, {field: "5.00"})
            self.assertTrue(ok, (field, ser.errors))
        for bad in BAD_DECIMAL:
            ok, _ = _valid(RecipeLineSerializer, {"quantity": bad})
            self.assertFalse(ok, bad)
        ok, ser = _valid(RecipeLineSerializer, {"quantity": "5.000"})
        self.assertTrue(ok, ser.errors)


class ProfileMoneySerializerTests(SimpleTestCase):
    def test_delivery_pricing_and_caps_refuse_respellings(self):
        from tenancy.serializers import ProfileSerializer

        for field in ("delivery_fee", "delivery_base_fee",
                      "delivery_per_km", "delivery_free_over",
                      "delivery_minimum_order", "cod_max_total",
                      "guest_cod_max_total", "vat_rate",
                      "daily_revenue_goal"):
            for bad in BAD_DECIMAL:
                ok, ser = _valid(ProfileSerializer, {field: bad})
                self.assertFalse(ok, (field, bad, ser.validated_data))
            ok, ser = _valid(ProfileSerializer, {field: "10.00"})
            self.assertTrue(ok, (field, ser.errors))

    def test_profile_int_caps_refuse_respellings(self):
        from tenancy.serializers import ProfileSerializer

        for field in ("cod_min_paid_orders",
                      "guest_cod_max_orders_per_phone_per_day",
                      "referral_reward_points"):
            for bad in BAD_INT:
                ok, _ = _valid(ProfileSerializer, {field: bad})
                self.assertFalse(ok, (field, bad))
            ok, ser = _valid(ProfileSerializer, {field: "10"})
            self.assertTrue(ok, (field, ser.errors))

    def test_radius_and_coords_refuse_bool_and_respellings(self):
        from tenancy.serializers import ProfileSerializer

        for field in ("delivery_radius_km", "lat", "lng"):
            for bad in (True, False, AR5, FULLWIDTH_5, "1_0"):
                ok, ser = _valid(ProfileSerializer, {field: bad})
                self.assertFalse(ok, (field, bad, ser.validated_data))
            ok, ser = _valid(ProfileSerializer, {field: "5.5"})
            self.assertTrue(ok, (field, ser.errors))
            if field == "delivery_radius_km":
                self.assertEqual(ser.validated_data[field], 5.5)
            # lat/lng alone normalise to None (coord-pair rule).

    def test_plan_price_refuses_respellings(self):
        from tenancy.serializers import PlanSerializer

        for bad in BAD_DECIMAL:
            ok, _ = _valid(PlanSerializer, {"price_monthly": bad})
            self.assertFalse(ok, bad)
        ok, ser = _valid(PlanSerializer, {"price_monthly": "99.00"})
        self.assertTrue(ok, ser.errors)


class SalesMoneySerializerTests(SimpleTestCase):
    def test_admin_float_and_tier_invoice_refuse_respellings(self):
        from sales.serializers import (
            AdminTenantSerializer,
            TierUpgradeRequestSerializer,
        )

        for bad in BAD_DECIMAL:
            ok, _ = _valid(AdminTenantSerializer, {"float_balance": bad})
            self.assertFalse(ok, bad)
            ok, _ = _valid(
                TierUpgradeRequestSerializer, {"invoice_amount": bad})
            self.assertFalse(ok, bad)
        ok, ser = _valid(AdminTenantSerializer, {"float_balance": "10.00"})
        self.assertTrue(ok, ser.errors)
        ok, ser = _valid(
            TierUpgradeRequestSerializer, {"invoice_amount": "10.00"})
        self.assertTrue(ok, ser.errors)
