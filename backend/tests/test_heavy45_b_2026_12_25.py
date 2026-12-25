"""Heavy45 B money: silent-rounding/respelled import+config lanes.

Fresh vs heavy36-44 B + next60-65 B (respelling/bool/sub-cent were
swept in tender/wallet/promo/flash/fee-tier/photo-import lanes):

1. CSV menu import price was ``Decimal(raw).quantize(0.01)``: a
   sub-cent price (10.015) silently repriced the dish, and
   Arabic-Indic/fullwidth/underscore spellings parsed onto a price
   never typed in ASCII. Bad rows already skip with an error.
2. Loyalty config ``_strict_dec`` quantize()d before bounding:
   points_value 0.01005 stored rounded at 4dp, a 1.005 tier
   multiplier stored rounded at 2dp, and 0.9999 rounded up into
   the >= 1.00 bound it was typed below.
3. Ingredient stock-adjust delta / recipe quantity are 3dp
   columns: a sub-0.001 value (0.0001) passed the hand-rolled
   parse and was silently DB-rounded (adjustment vanishing to
   0.000, recipe line storing 0.000). Bool/respelling already
   refused (heavy37 B); precision was not.

Strict-refuse, same shape as sibling lanes; clean exact-precision
values pass exactly as before. Wallet untouched/OFF.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import User
from menu.views import (
    OwnerDishRecipeView,
    OwnerIngredientAdjustView,
    OwnerLoyaltyView,
    _import_menu_rows,
)

ARABIC_10 = "\u0661\u0660"  # Arabic-Indic ten
FULLWIDTH_10 = "\uff11\uff10"  # fullwidth ten


def _owner(tenant_id=42):
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_OWNER
    u.tenant_id = tenant_id
    u.Roles = User.Roles
    return u


class CsvImportPriceStrictTests(SimpleTestCase):
    def _import(self, price):
        rows = [{"category_name": "Mains", "dish_name": "Soup",
                 "price": price}]
        with patch("menu.views.Category") as Cat, \
                patch("menu.views.Dish") as Dish, \
                patch("menu.views._make_unique_slug", return_value="soup"):
            Cat.objects.filter.return_value.first.return_value = MagicMock()
            Dish.objects.filter.return_value.exists.return_value = False
            Dish.objects.filter.return_value.count.return_value = 0
            _cats, created, skipped, errors = _import_menu_rows(
                iter(rows), MagicMock())
            create_kwargs = (
                Dish.objects.create.call_args.kwargs
                if Dish.objects.create.called else None)
        return created, skipped, errors, create_kwargs

    def test_subcent_price_row_skipped_not_rounded(self):
        for price in ("10.015", "0.001", "2.505"):
            with self.subTest(price=price):
                created, skipped, errors, _kw = self._import(price)
                self.assertEqual(created, 0)
                self.assertEqual(skipped, 1)
                self.assertTrue(any("invalid price" in e for e in errors))

    def test_respelled_price_row_skipped(self):
        for price in (ARABIC_10, FULLWIDTH_10, "1_0", "1_0.50"):
            with self.subTest(price=price):
                created, skipped, errors, _kw = self._import(price)
                self.assertEqual(created, 0)
                self.assertEqual(skipped, 1)
                self.assertTrue(any("invalid price" in e for e in errors))

    def test_clean_prices_still_import_exact(self):
        for price, expected in (("10.50", "10.50"), ("5", "5.00"),
                                ("0", "0.00"), ("999999.99", "999999.99")):
            with self.subTest(price=price):
                created, skipped, _errors, kw = self._import(price)
                self.assertEqual(created, 1)
                self.assertEqual(skipped, 0)
                self.assertEqual(kw["price"], Decimal(expected))


class LoyaltyConfigPrecisionTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerLoyaltyView.as_view()

    def _patch(self, data):
        req = self.factory.patch("/api/owner/loyalty/", data, format="json")
        req.user = _owner(tenant_id=1)
        req.tenant = SimpleNamespace(id=1)
        cfg = MagicMock()
        cfg.enabled = True
        cfg.points_per_unit = 10
        cfg.redeem_threshold = 100
        cfg.points_value = Decimal("0.0100")
        cfg.tier_enabled = False
        cfg.tier_silver_threshold = 500
        cfg.tier_gold_threshold = 2000
        cfg.tier_silver_multiplier = Decimal("1.50")
        cfg.tier_gold_multiplier = Decimal("2.00")
        cfg.first_order_bonus_points = 0
        cfg.birthday_bonus_points = 0
        cfg.updated_at.isoformat.return_value = "2026-01-01T00:00:00+00:00"
        with patch("menu.views.LoyaltyConfig.objects") as objs:
            objs.get_or_create.return_value = (cfg, False)
            resp = self.view(req)
        return resp, cfg

    def test_subquantum_points_value_refused_no_save(self):
        for value in ("0.01005", "0.00005", 0.01005):
            with self.subTest(value=value):
                resp, cfg = self._patch({"points_value": value})
                self.assertEqual(resp.status_code,
                                 status.HTTP_400_BAD_REQUEST)
                cfg.save.assert_not_called()

    def test_subcent_multiplier_refused_no_save(self):
        for field, value in (("tier_silver_multiplier", "1.505"),
                             ("tier_gold_multiplier", "2.005"),
                             # typed below the 1.00 floor; rounding
                             # must not lift it into bounds
                             ("tier_silver_multiplier", "0.9999")):
            with self.subTest(field=field, value=value):
                resp, cfg = self._patch({field: value})
                self.assertEqual(resp.status_code,
                                 status.HTTP_400_BAD_REQUEST)
                cfg.save.assert_not_called()

    def test_clean_loyalty_decimals_still_pass(self):
        resp, cfg = self._patch({"points_value": "0.0500",
                                 "tier_silver_multiplier": "1.50"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(cfg.points_value, Decimal("0.0500"))
        self.assertEqual(cfg.tier_silver_multiplier, Decimal("1.50"))


class StockRecipePrecisionTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.owner = _owner()

    def _req(self, url, data):
        req = self.factory.post(url, data, format="json")
        force_authenticate(req, user=self.owner)
        req.tenant = MagicMock()
        req.tenant.id = 42
        return req

    def test_sub_milli_stock_delta_refused_no_update(self):
        view = OwnerIngredientAdjustView.as_view()
        for delta in ("0.0001", "0.0009", "-0.0005", 0.0001):
            with self.subTest(delta=delta):
                with patch("menu.views.Ingredient") as Ing:
                    Ing.objects.get.return_value = MagicMock(pk=1)
                    resp = view(self._req(
                        "/api/owner/ingredients/1/adjust/",
                        {"delta": delta}), pk=1)
                self.assertEqual(resp.status_code,
                                 status.HTTP_400_BAD_REQUEST)
                Ing.objects.filter.assert_not_called()

    def test_clean_stock_delta_still_passes(self):
        view = OwnerIngredientAdjustView.as_view()
        with patch("menu.views.Ingredient") as Ing, \
                patch("menu.views.IngredientSerializer") as Ser:
            ing = MagicMock(pk=1)
            Ing.objects.get.return_value = ing
            Ing.objects.filter.return_value.update.return_value = 1
            Ser.return_value.data = {"id": 1}
            resp = view(self._req("/api/owner/ingredients/1/adjust/",
                                  {"delta": "1.250"}), pk=1)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_sub_milli_recipe_quantity_refused_no_upsert(self):
        view = OwnerDishRecipeView.as_view()
        for qty in ("0.0001", "0.0009", 0.0001):
            with self.subTest(qty=qty):
                with patch("menu.views.Dish") as Dish, \
                        patch("menu.views.RecipeLine") as RL:
                    Dish.objects.get.return_value = MagicMock(pk=1)
                    resp = view(self._req(
                        "/api/owner/dishes/1/recipe/",
                        {"ingredient": 2, "quantity": qty}), dish_id=1)
                self.assertEqual(resp.status_code,
                                 status.HTTP_400_BAD_REQUEST)
                RL.objects.update_or_create.assert_not_called()

    def test_clean_recipe_quantity_still_passes(self):
        view = OwnerDishRecipeView.as_view()
        with patch("menu.views.Dish") as Dish, \
                patch("menu.views.Ingredient") as Ing, \
                patch("menu.views.RecipeLine") as RL, \
                patch("menu.views.RecipeLineSerializer") as Ser:
            Dish.objects.get.return_value = MagicMock(pk=1)
            Ing.objects.get.return_value = MagicMock(pk=2)
            RL.objects.update_or_create.return_value = (MagicMock(), True)
            Ser.return_value.data = {"id": 1}
            resp = view(self._req("/api/owner/dishes/1/recipe/",
                                  {"ingredient": 2, "quantity": "0.250"}),
                        dish_id=1)
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
