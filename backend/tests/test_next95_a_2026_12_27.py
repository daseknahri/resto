"""Kepoli next95 Track A: ingredient serializer / adjust note / manifest.

Residual (next94 A): IngredientSerializer decimal lanes went
through stock DRF DecimalField, so respelled text (underscore,
exponent, Arabic-Indic digits) stored stock/cost at a value
never typed plain (sub-precision already refused by DRF);
adjust ``note`` was documented but accepted and never stored
(silent ignore; FE sends only delta); manifest logo_url /
profile colours were emitted from stored text unchecked (a
legacy/imported ``javascript:`` logo or garbage colour reached
the PWA manifest, a non-string stored colour crashed .strip()).
Fresh same doors: RecipeLineSerializer quantity lane, profile
colour validators int(...,16) respelling ("#0F_66E", "#+F766E"
stored), whitespace-only tenant name. Plain exact decimals,
refused note, fitting stored-text candidates only now.
Wallet OFF.
"""
import json
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TransactionTestCase
from rest_framework import serializers

from menu.serializers import IngredientSerializer, RecipeLineSerializer
from menu.views import OwnerIngredientAdjustView
from tenancy.api import AppManifestView
from tenancy.serializers import ProfileSerializer


def _fake_model(get_return=None):
    class Fake:
        class DoesNotExist(Exception):
            pass

        objects = MagicMock()
        objects.get.return_value = get_return
    return Fake


class Next95AIngredientSerializerTests(TransactionTestCase):
    def _valid(self, **over):
        data = {"name": "Flour", "unit": "kg"}
        data.update(over)
        ser = IngredientSerializer(data=data)
        return ser.is_valid(), ser

    def test_respelled_stock_refused(self):
        for value in ("1_0", "1e1", "١٠", "10.0001", True,
                      ["5"], {"d": 5}):
            with self.subTest(value=repr(value)):
                ok, ser = self._valid(stock_quantity=value)
                self.assertFalse(ok, ser.errors)
                self.assertIn("stock_quantity", ser.errors)

    def test_plain_stock_proceeds(self):
        for value in ("5", " 5.500 ", "-2.25", 5, 2.5, "0.001"):
            with self.subTest(value=repr(value)):
                ok, ser = self._valid(stock_quantity=value)
                self.assertTrue(ok, ser.errors)
                self.assertIsInstance(
                    ser.validated_data["stock_quantity"], Decimal)

    def test_threshold_and_cost_lanes(self):
        for field, bad in (
                ("low_stock_threshold", "1_0"),
                ("low_stock_threshold", "1.0001"),
                ("cost_per_unit", "1e1"),
                ("cost_per_unit", "١٠"),
                ("cost_per_unit", "1.23456"),
                ("cost_per_unit", True)):
            with self.subTest(field=field, value=repr(bad)):
                ok, ser = self._valid(**{field: bad})
                self.assertFalse(ok, ser.errors)
                self.assertIn(field, ser.errors)
        for field, good in (
                ("low_stock_threshold", "1.500"),
                ("low_stock_threshold", None),
                ("cost_per_unit", "1.2345"),
                ("cost_per_unit", 2),
                ("cost_per_unit", None)):
            with self.subTest(field=field, value=repr(good)):
                ok, ser = self._valid(**{field: good})
                self.assertTrue(ok, ser.errors)

    def test_recipe_quantity_field_lane(self):
        field = RecipeLineSerializer().fields["quantity"]
        for value in ("1_0", "1e1", "0.0001", True):
            with self.subTest(value=repr(value)):
                with self.assertRaises(serializers.ValidationError):
                    field.run_validation(value)
        self.assertEqual(field.run_validation("1.500"),
                         Decimal("1.500"))


class Next95AAdjustNoteTests(TransactionTestCase):
    def _post(self, data):
        ing = SimpleNamespace(pk=5, refresh_from_db=lambda: None)
        fake = _fake_model(ing)
        fake.objects.filter.return_value.update.return_value = 1
        req = SimpleNamespace(data=data)
        with patch("menu.views.Ingredient", fake), \
                patch("menu.views.IngredientSerializer",
                      return_value=SimpleNamespace(data={"id": 5})):
            resp = OwnerIngredientAdjustView().post(req, pk=5)
            return resp, fake

    def test_supplied_note_refused_before_lookup(self):
        for note in ("waste", "  spoiled  ", 123, ["x"], True):
            with self.subTest(note=repr(note)):
                resp, fake = self._post({"delta": "5", "note": note})
                self.assertEqual(resp.status_code, 400, resp.data)
                fake.objects.get.assert_not_called()
                fake.objects.filter.assert_not_called()

    def test_absent_or_blank_note_proceeds(self):
        for data in ({"delta": "5"}, {"delta": "5", "note": ""},
                     {"delta": "5", "note": "   "},
                     {"delta": "5", "note": None}):
            with self.subTest(data=repr(data)):
                resp, _fake = self._post(data)
                self.assertEqual(resp.status_code, 200, resp.data)


class Next95AManifestTests(TransactionTestCase):
    def _manifest(self, name="Bistro Bleu", profile=None):
        tenant = SimpleNamespace(
            schema_name="demo", name=name, profile=profile)
        req = SimpleNamespace(tenant=tenant)
        resp = AppManifestView().get(req)
        return json.loads(resp.content)

    def _profile(self, **over):
        base = {"logo_url": "", "primary_color": "#0F766E",
                "secondary_color": "#F59E0B"}
        base.update(over)
        return SimpleNamespace(**base)

    def test_garbage_stored_colours_fall_back(self):
        for value in ("red", "#0F_66E", "#12345", "#GGGGGG",
                      123, None, ""):
            with self.subTest(value=repr(value)):
                data = self._manifest(profile=self._profile(
                    primary_color=value, secondary_color=value))
                self.assertEqual(data["background_color"], "#0b1c1a")
                self.assertEqual(data["theme_color"], "#F59E0B")

    def test_valid_stored_colours_kept(self):
        data = self._manifest(profile=self._profile(
            primary_color="#0f766e", secondary_color=" #123ABC "))
        self.assertEqual(data["background_color"], "#0f766e")
        self.assertEqual(data["theme_color"], "#123ABC")

    def test_garbage_stored_logo_omitted(self):
        for value in ("javascript:alert(1)",
                      "//evil.example/x.png",
                      "data:image/png;base64,AAAA",
                      "https://exa mple.com/x.png",
                      "ftp://example.com/x.png",
                      "logo.png", 123):
            with self.subTest(value=repr(value)):
                data = self._manifest(
                    profile=self._profile(logo_url=value))
                self.assertEqual(len(data["icons"]), 5)
                self.assertEqual(data["icons"][0]["src"],
                                 "/icon-192.png")

    def test_valid_stored_logo_kept(self):
        for value in ("https://cdn.example.com/logo.png",
                      "http://cdn.example.com/logo.png",
                      "/media/logo.png"):
            with self.subTest(value=value):
                data = self._manifest(
                    profile=self._profile(logo_url=value))
                self.assertEqual(data["icons"][0]["src"], value)
                self.assertEqual(len(data["icons"]), 6)

    def test_blank_or_padded_name(self):
        data = self._manifest(name="   ")
        self.assertEqual(data["name"], "Restaurant")
        self.assertEqual(data["short_name"], "Restaurant")
        data = self._manifest(name="  Bistro Bleu  ")
        self.assertEqual(data["name"], "Bistro Bleu")
        self.assertEqual(data["short_name"], "Bistro Bleu")


class Next95AProfileColourTests(TransactionTestCase):
    def test_respelled_hex_refused(self):
        ser = ProfileSerializer()
        for method in (ser.validate_primary_color,
                       ser.validate_secondary_color):
            for value in ("#0F_66E", "#+F766E", "# F766E",
                          "#0F766", "0F766E"):
                with self.subTest(value=value):
                    with self.assertRaises(
                            serializers.ValidationError):
                        method(value)

    def test_plain_hex_proceeds(self):
        ser = ProfileSerializer()
        self.assertEqual(
            ser.validate_primary_color("#0f766e"), "#0F766E")
        self.assertEqual(
            ser.validate_secondary_color("#F59E0B"), "#F59E0B")
