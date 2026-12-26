"""Kepoli next85 Track A: menu/plan boolean strictness.

Fresh (next84 A residual): profile/sales/HappyHour booleans require
a real boolean, but the remaining ModelSerializer booleans -- menu
publish/available/disabled/required/active toggles and tenancy Plan
can_checkout/can_whatsapp_order/is_active -- went through DRF
BooleanField coercion, so "false"/"true"/0/1/"0"/"1" respelled the
toggle (a menu import could silently publish/unpublish a dish or
flip a plan capability on a string never typed as a boolean).
Real booleans only now; absent (partial PATCH) unchanged.
Wallet OFF.
"""
from django.test import SimpleTestCase

from menu.serializers import (
    CategorySerializer,
    DishOptionSerializer,
    DishSerializer,
    IngredientSerializer,
    SuperCategorySerializer,
    TableLinkSerializer,
)
from tenancy.serializers import PlanSerializer

CASES = (
    (SuperCategorySerializer,
     ("is_published", "is_temporarily_disabled")),
    (DishOptionSerializer, ("is_required",)),
    (DishSerializer, ("is_published", "is_available")),
    (CategorySerializer,
     ("is_published", "is_temporarily_disabled")),
    (TableLinkSerializer, ("is_active",)),
    (IngredientSerializer, ("is_active",)),
    (PlanSerializer,
     ("can_checkout", "can_whatsapp_order", "is_active")),
)
BAD = ("false", "true", "False", "True", "0", "1", 0, 1)


class Next85ATests(SimpleTestCase):
    def test_menu_plan_booleans_refuse_respelled(self):
        for cls, fields in CASES:
            for field in fields:
                for value in BAD:
                    with self.subTest(cls=cls.__name__, field=field,
                                      value=repr(value)):
                        s = cls(data={field: value}, partial=True)
                        self.assertFalse(s.is_valid())
                        self.assertIn(field, s.errors)

    def test_real_booleans_and_absent_still_pass(self):
        for cls, fields in CASES:
            for field in fields:
                for value in (False, True):
                    with self.subTest(cls=cls.__name__, field=field,
                                      value=value):
                        s = cls(data={field: value}, partial=True)
                        self.assertTrue(s.is_valid(), s.errors)
                        self.assertIs(s.validated_data[field], value)
            with self.subTest(cls=cls.__name__, field="absent"):
                s = cls(data={}, partial=True)
                self.assertTrue(s.is_valid(), s.errors)
