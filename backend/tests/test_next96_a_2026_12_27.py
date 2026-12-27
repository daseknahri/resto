"""Kepoli next96 Track A: other ModelSerializer decimal lanes.

Residual (next95 A): ingredient/recipe serializer decimals were
belted plain-exact, but the other writable ModelSerializer
decimal lanes still went through stock DRF DecimalField --
dish price/cost_price, option price_delta, profile delivery
fee/minimum, COD caps, vat_rate, daily_revenue_goal and plan
price_monthly -- so respelled text (underscore, exponent,
Arabic-Indic digits) stored a value never typed plain.
Manifest description/start_url verified: start_url is a
constant, description interpolates the stored tenant name --
a control-char / overlong stored name reached name +
description unchecked. Plain exact decimals and a fitting
manifest name only now. Wallet OFF.
"""
import json
from decimal import Decimal
from types import SimpleNamespace

from django.test import TransactionTestCase
from rest_framework import serializers

from menu.serializers import (
    DishOptionSerializer,
    DishSerializer,
    OptionInGroupSerializer,
)
from tenancy.api import AppManifestView
from tenancy.serializers import PlanSerializer, ProfileSerializer

BAD = ("1_0", "1e1", "١٠", True, ["5"], {"d": 5})


class Next96ADecimalLaneTests(TransactionTestCase):
    def _fields(self):
        return [
            ("dish.price", DishSerializer().fields["price"]),
            ("dish.cost_price",
             DishSerializer().fields["cost_price"]),
            ("option.price_delta",
             DishOptionSerializer().fields["price_delta"]),
            ("group_option.price_delta",
             OptionInGroupSerializer().fields["price_delta"]),
            ("profile.delivery_fee",
             ProfileSerializer().fields["delivery_fee"]),
            ("profile.delivery_minimum_order",
             ProfileSerializer().fields["delivery_minimum_order"]),
            ("profile.cod_max_total",
             ProfileSerializer().fields["cod_max_total"]),
            ("profile.guest_cod_max_total",
             ProfileSerializer().fields["guest_cod_max_total"]),
            ("profile.vat_rate",
             ProfileSerializer().fields["vat_rate"]),
            ("profile.daily_revenue_goal",
             ProfileSerializer().fields["daily_revenue_goal"]),
            ("plan.price_monthly",
             PlanSerializer().fields["price_monthly"]),
        ]

    def test_respelled_decimals_refused(self):
        for label, field in self._fields():
            for value in BAD:
                with self.subTest(field=label, value=repr(value)):
                    with self.assertRaises(
                            serializers.ValidationError):
                        field.run_validation(value)

    def test_sub_cent_refused(self):
        for label, field in self._fields():
            with self.subTest(field=label):
                with self.assertRaises(serializers.ValidationError):
                    field.run_validation("10.005")

    def test_plain_decimals_proceed(self):
        for label, field in self._fields():
            for value in ("10.50", " 10.5 ", 5, 2.5):
                with self.subTest(field=label, value=repr(value)):
                    result = field.run_validation(value)
                    self.assertIsInstance(result, Decimal)

    def test_null_lanes_unchanged(self):
        for label in ("dish.cost_price",
                      "profile.daily_revenue_goal",
                      "plan.price_monthly"):
            field = dict(self._fields())[label]
            with self.subTest(field=label):
                self.assertIsNone(field.run_validation(None))


class Next96AManifestTests(TransactionTestCase):
    def _manifest(self, name="Bistro Bleu"):
        tenant = SimpleNamespace(
            schema_name="demo", name=name, profile=None)
        resp = AppManifestView().get(
            SimpleNamespace(tenant=tenant))
        return json.loads(resp.content)

    def test_control_or_overlong_name_falls_back(self):
        for name in ("Bistro\nBleu", "Bistro\x00Bleu",
                     "Bistro\tBleu", "x" * 201):
            with self.subTest(name=repr(name[:20])):
                data = self._manifest(name=name)
                self.assertEqual(data["name"], "Restaurant")
                self.assertEqual(
                    data["description"],
                    "Order online from Restaurant")
                self.assertEqual(data["start_url"], "/browse")

    def test_plain_name_kept(self):
        data = self._manifest()
        self.assertEqual(data["name"], "Bistro Bleu")
        self.assertEqual(
            data["description"], "Order online from Bistro Bleu")
        self.assertEqual(data["start_url"], "/browse")
