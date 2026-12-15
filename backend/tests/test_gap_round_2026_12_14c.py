"""Gap round 14 Dec 2026 (c) regression tests.

P1: cash hand-in / driver cash-out code-allocation retries caught
    IntegrityError inside the outer atomic with no savepoint — in
    Postgres the transaction is poisoned, so the retry query raised
    TransactionManagementError (500) instead of recovering.
P2: Arabic/accented table labels stripped (FE) / refused (BE handoff +
    bulk prefix); print-ticket table_label unescaped.
P2: promo/drawer/ingredient/recipe/bulk-price/loyalty money inputs
    unbounded or negative -> 500s or totals raised by a "discount".
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.db import IntegrityError
from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory

from accounts.models import User
from menu.views import (
    DrawerCloseView,
    DrawerOpenView,
    OrderHandoffSerializer,
    DishBulkPriceUpdateView,
    OwnerDishRecipeView,
    OwnerIngredientAdjustView,
    OwnerPromotionDetailView,
    OwnerPromotionListCreateView,
    TableBulkGenerateInputSerializer,
    _compute_promo_discount,
)


def _owner():
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_active = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_OWNER
    u.tenant_id = 1
    u.id = 5
    u.Roles = User.Roles
    u.get_full_name.return_value = "Owner"
    u.username = "owner"
    return u


def _req(factory_method, url, data=None):
    req = factory_method(url, data or {}, format="json")
    req.user = _owner()
    req.tenant = SimpleNamespace(id=1, slug="test", schema_name="test")
    return req


def _atomic_mock():
    tx = MagicMock()
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=None)
    cm.__exit__ = MagicMock(return_value=False)
    tx.atomic.return_value = cm
    return tx


class SavepointRetryTests(SimpleTestCase):
    def test_cashout_retry_uses_savepoint(self):
        from accounts import driver_service

        cust = MagicMock(driver_approved=True, wallet_balance=Decimal("500"))
        created = MagicMock(id=9)
        with patch("accounts.driver_service.transaction", _atomic_mock()) as tx, \
                patch("accounts.models.Customer") as cust_mock, \
                patch("accounts.models.DriverCashoutRequest") as req_mock, \
                patch.object(driver_service, "_raise_if_cashout_exceeds_net"):
            cust_mock.objects.select_for_update.return_value.filter.return_value.first.return_value = cust
            req_mock.objects.filter.return_value.exists.return_value = False
            req_mock.Status.PENDING = "pending"
            req_mock.objects.create.side_effect = [IntegrityError("dup"), created]
            out = driver_service.create_cashout_request(3, Decimal("200"))
            self.assertIs(out, created)
            # outer atomic + one savepoint per create attempt
            self.assertGreaterEqual(tx.atomic.call_count, 3)

    def test_handin_retry_uses_savepoint(self):
        from accounts import cash_service

        created = MagicMock(id=11)
        summary = {"by_tenant": [{"tenant_id": 1, "cash_held": Decimal("300"),
                                  "pending_handin": Decimal("0")}]}
        with patch("accounts.cash_service.transaction", _atomic_mock()) as tx, \
                patch("accounts.models.Customer") as cust_mock, \
                patch("accounts.models.DriverCashHandIn") as hi_mock, \
                patch.object(cash_service, "driver_cash_summary", return_value=summary):
            cust_mock.objects.select_for_update.return_value.filter.return_value.first.return_value = MagicMock()
            hi_mock.objects.filter.return_value.exists.return_value = False
            hi_mock.Status.PENDING = "pending"
            hi_mock.objects.create.side_effect = [IntegrityError("dup"), created]
            out, dup = cash_service.initiate_handin(3, Decimal("100"), tenant_id=1)
            self.assertIs(out, created)
            self.assertFalse(dup)
            self.assertGreaterEqual(tx.atomic.call_count, 3)


class TableLabelUnicodeTests(SimpleTestCase):
    def test_handoff_arabic_table_label(self):
        s = OrderHandoffSerializer(data={
            "items": [{"slug": "burger", "qty": 1}],
            "table_label": "طاولة 1",
            "table_slug": "table-1",
        })
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["table_label"], "طاولة 1")

    def test_bulk_prefix_arabic_and_accented(self):
        for prefix in ("طاولة", "Terrasse été"):
            s = TableBulkGenerateInputSerializer(data={"prefix": prefix, "count": 2})
            self.assertTrue(s.is_valid(), (prefix, s.errors))


class PromoValidationTests(SimpleTestCase):
    def _post(self, data):
        req = _req(APIRequestFactory().post, "/api/owner/promotions/", data)
        with patch("menu.views.Promotion") as promo_mock:
            promo_mock.objects.filter.return_value.exists.return_value = False
            resp = OwnerPromotionListCreateView.as_view()(req)
            return resp, promo_mock

    def test_negative_fixed_discount_refused(self):
        resp, promo_mock = self._post(
            {"name": "Bad", "promo_type": "fixed", "discount_value": "-50"})
        self.assertEqual(resp.status_code, 400)
        promo_mock.objects.create.assert_not_called()

    def test_percentage_over_100_refused(self):
        resp, _ = self._post(
            {"name": "Bad", "promo_type": "percentage", "discount_value": "150"})
        self.assertEqual(resp.status_code, 400)

    def test_invalid_time_refused(self):
        resp, _ = self._post(
            {"name": "Bad", "promo_type": "fixed", "discount_value": "10",
             "time_start": "99:99", "time_end": "23:00"})
        self.assertEqual(resp.status_code, 400)

    def test_patch_negative_refused_no_save(self):
        promo = MagicMock()
        promo.id = 1
        promo.name = "Ok"
        promo.promo_type = "fixed"
        promo.discount_value = Decimal("10")
        promo.min_order_amount = Decimal("0")
        promo.time_start = ""
        promo.time_end = ""
        promo.code = ""
        promo.is_active = True
        req = _req(APIRequestFactory().patch, "/api/owner/promotions/1/",
                   {"discount_value": "-5"})
        with patch("menu.views.Promotion") as promo_mock:
            promo_mock.objects.filter.return_value.first.return_value = promo
            resp = OwnerPromotionDetailView.as_view()(req, promo_id=1)
        self.assertEqual(resp.status_code, 400)
        promo.save.assert_not_called()

    def test_legacy_negative_discount_floored(self):
        promo = SimpleNamespace(promo_type="fixed", discount_value=Decimal("-50"))
        self.assertEqual(
            _compute_promo_discount(promo, Decimal("100"), Decimal("10")),
            Decimal("0.00"))
        promo2 = SimpleNamespace(promo_type="free_delivery", discount_value=Decimal("0"))
        self.assertEqual(
            _compute_promo_discount(promo2, Decimal("100"), Decimal("-10")),
            Decimal("0"))


class MoneyBoundsTests(SimpleTestCase):
    def test_drawer_open_huge_float_400(self):
        req = _req(APIRequestFactory().post, "/api/owner/drawer/open/",
                   {"opening_float": "999999999999"})
        resp = DrawerOpenView.as_view()(req)
        self.assertEqual(resp.status_code, 400)

    def test_drawer_close_huge_counted_400(self):
        req = _req(APIRequestFactory().post, "/api/owner/drawer/close/",
                   {"counted_total": "999999999999"})
        resp = DrawerCloseView.as_view()(req)
        self.assertEqual(resp.status_code, 400)

    def test_ingredient_adjust_nan_and_huge_400(self):
        for delta in ("NaN", "Infinity", "9999999999999"):
            req = _req(APIRequestFactory().post, "/api/owner/ingredients/1/adjust/",
                       {"delta": delta})
            with patch("menu.views.Ingredient") as ing_mock:
                ing_mock.objects.get.return_value = MagicMock(pk=1)
                ing_mock.DoesNotExist = Exception
                resp = OwnerIngredientAdjustView.as_view()(req, pk=1)
            self.assertEqual(resp.status_code, 400, delta)

    def test_recipe_quantity_nan_400(self):
        req = _req(APIRequestFactory().post, "/api/owner/dishes/1/recipe/",
                   {"ingredient": 1, "quantity": "NaN"})
        with patch("menu.views.Dish") as dish_mock:
            dish_mock.objects.get.return_value = MagicMock(pk=1)
            dish_mock.DoesNotExist = Exception
            resp = OwnerDishRecipeView.as_view()(req, dish_id=1)
        self.assertEqual(resp.status_code, 400)

    def test_bulk_price_flat_huge_400(self):
        req = _req(APIRequestFactory().patch, "/api/owner/dishes/bulk-price/",
                   {"action": "increase_flat", "value": "999999999"})
        with patch("menu.views._can_edit_menu", return_value=True):
            resp = DishBulkPriceUpdateView.as_view()(req)
        self.assertEqual(resp.status_code, 400)
