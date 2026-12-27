"""Kepoli next94 Track A: ingredient/recipe quantity + manifest.

Residual (next93 A): ingredient delta / recipe quantity parsed
with Decimal(str(...)), so respelled text (underscore, exponent,
Arabic-Indic digits) adjusted stock / set a recipe quantity at a
value never typed in plain form; sub-3dp values rounded silently
in numeric(12,3)/(10,3) (0.0009 -> 0.001, 0.0004 -> no-op 200);
recipe quantity bound (999999999.999) exceeded its field
(max_digits=10, dp=3 -> 9999999.999) so a huge quantity passed
the view and overflowed at the DB; ingredient pk raw (True -> 1,
"1_0" -> 10). Manifest short_name was name[:12] mid-word
truncation. Plain exact values / fitting whole-word candidate
only now, refused before lookup/mutation. Wallet OFF.
"""
import json
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TransactionTestCase

from menu.views import OwnerDishRecipeView, OwnerIngredientAdjustView
from tenancy.api import AppManifestView


def _fake_model(get_return=None):
    class Fake:
        class DoesNotExist(Exception):
            pass

        objects = MagicMock()
        objects.get.return_value = get_return
    return Fake


class Next94AAdjustTests(TransactionTestCase):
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

    def test_respelled_or_sub3dp_delta_refused_before_lookup(self):
        for value in ("1_0", "1e1", "١٠", "0.0009", "1.2345",
                      "-0.0004", True, ["5"], {"d": 5}):
            with self.subTest(value=repr(value)):
                resp, fake = self._post({"delta": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                fake.objects.get.assert_not_called()
                fake.objects.filter.assert_not_called()

    def test_plain_delta_proceeds(self):
        for value in ("5", " 5.500 ", "-2.25", 5, 2.5, "0.001"):
            with self.subTest(value=repr(value)):
                resp, fake = self._post({"delta": value})
                self.assertEqual(resp.status_code, 200, resp.data)
                fake.objects.filter.return_value.update.assert_called()


class Next94ARecipeTests(TransactionTestCase):
    def _post(self, data):
        dish = SimpleNamespace(pk=9)
        ing = SimpleNamespace(pk=5)
        fake_dish = _fake_model(dish)
        fake_ing = _fake_model(ing)
        fake_rl = _fake_model()
        fake_rl.objects.update_or_create.return_value = (
            SimpleNamespace(pk=3), True)
        req = SimpleNamespace(data=data)
        with patch("menu.views.Dish", fake_dish), \
                patch("menu.views.Ingredient", fake_ing), \
                patch("menu.views.RecipeLine", fake_rl), \
                patch("menu.views.RecipeLineSerializer",
                      return_value=SimpleNamespace(data={"id": 3})):
            resp = OwnerDishRecipeView().post(req, dish_id=9)
            return resp, fake_dish, fake_ing, fake_rl

    def test_respelled_sub3dp_or_overfield_quantity_refused(self):
        for value in ("1_0", "1e1", "١٠", "0.0004", "1.2345",
                      "99999999", "10000000", True, ["1"]):
            with self.subTest(value=repr(value)):
                resp, fake_dish, _i, fake_rl = self._post(
                    {"ingredient": 5, "quantity": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                fake_dish.objects.get.assert_not_called()
                fake_rl.objects.update_or_create.assert_not_called()

    def test_respelled_ingredient_pk_refused(self):
        for value in ("1_0", "+5", "٥", 5.0, True, [5], None, 0, -5):
            with self.subTest(value=repr(value)):
                resp, _d, fake_ing, fake_rl = self._post(
                    {"ingredient": value, "quantity": "1.5"})
                self.assertEqual(resp.status_code, 400, resp.data)
                fake_ing.objects.get.assert_not_called()
                fake_rl.objects.update_or_create.assert_not_called()

    def test_plain_recipe_proceeds(self):
        for data in ({"ingredient": 5, "quantity": "1.500"},
                     {"ingredient": "5", "quantity": 2},
                     {"ingredient": " 5 ", "quantity": 0.25},
                     {"ingredient": 5, "quantity": "9999999.999"}):
            with self.subTest(data=repr(data)):
                resp, _d, _i, fake_rl = self._post(data)
                self.assertEqual(resp.status_code, 201, resp.data)
                _args, kwargs = \
                    fake_rl.objects.update_or_create.call_args
                self.assertEqual(kwargs["ingredient"].pk, 5)
                self.assertIsInstance(
                    kwargs["defaults"]["quantity"], Decimal)


class Next94AManifestTests(TransactionTestCase):
    def _manifest(self, name):
        tenant = SimpleNamespace(
            schema_name="demo", name=name, profile=None)
        req = SimpleNamespace(tenant=tenant)
        resp = AppManifestView().get(req)
        return json.loads(resp.content)

    def test_short_name_whole_word_candidate(self):
        data = self._manifest("Chez Hassan Grill House")
        self.assertEqual(data["name"], "Chez Hassan Grill House")
        self.assertEqual(data["short_name"], "Chez Hassan")
        data = self._manifest("Restaurant Le Petit Olivier")
        self.assertEqual(data["short_name"], "Restaurant")

    def test_short_name_omitted_when_no_word_fits(self):
        data = self._manifest("ConstantinopleKitchen")
        self.assertEqual(data["name"], "ConstantinopleKitchen")
        self.assertNotIn("short_name", data)

    def test_fitting_name_unchanged(self):
        for name in ("Bistro Bleu", "Kepoli", "Chez Hassan1"):
            with self.subTest(name=name):
                data = self._manifest(name)
                self.assertEqual(data["short_name"], name)
