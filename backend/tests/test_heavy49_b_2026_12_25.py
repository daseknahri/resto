"""Heavy49 B money: exponent/shorthand plain-text residuals +
checkout numeric-key alias.

Fresh vs heavy48-B (shorthand sweep of next65/66/67 guards) and
next68-A (record-payment respelled tender): a family of hand-rolled
parsers guarded only by ``isascii() / "_" in raw`` still parse
exponent (``1e1`` -> 10) and shorthand (``.5`` / ``10.``) string
money/qty onto amounts never typed in plain form -- promo decimal,
mark-paid cash/card tender, staff-pay tender, bulk-price value,
driver cash_collected, settings-import dish/option decimals,
loyalty points_value/multipliers, CSV import price, owner wallet
charge/topup amount, ingredient delta, recipe quantity, drawer
opening float / counted total. record_payment still accepts the
``.5`` / ``10.`` shorthand (next68 guard). Place-order /
staff-append / owner-status str()-coerce a non-text
idempotency_key (123 aliased "123", ["k"] stored "['k']"), unlike
mark-paid/charge/topup which refuse bad_idempotency_key.
House rule: plain decimal text only for string money/qty
(``[+-]?[0-9]+(\\.[0-9]+)?``); JSON numbers unchanged.
Wallet OFF incl. legacy. Admin-delivery decimal / wallet-service
_money / zone-radius lanes are next69's -- untouched here.
"""
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core import signing
from django.test import SimpleTestCase, TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

BAD = ("1e1", "1E1", ".5", "10.", "-.5", "+10.")


def _user():
    u = MagicMock()
    u.is_authenticated = True
    u.id = 5
    return u


class BillingShorthandTests(TransactionTestCase):
    def setUp(self):
        from tenancy.models import Plan

        self.today = timezone.localdate()
        self.plan, _ = Plan.objects.get_or_create(
            code="starter", defaults={"name": "Basic"})
        self.plan.price_monthly = Decimal("99.00")
        self.plan.currency = "MAD"
        self.plan.billing_period = "monthly"
        self.plan.is_active = True
        self.plan.save()

    def _invoice(self, slug, amount):
        from sales.models import Subscription, SubscriptionInvoice
        from tenancy.models import Profile, Tenant

        tenant = Tenant(schema_name=slug, name=slug, slug=slug,
                        plan=self.plan)
        tenant.auto_create_schema = False
        tenant.save()
        Profile.objects.create(tenant=tenant, menu_only_mode=True)
        inv = SubscriptionInvoice.objects.create(
            tenant=tenant, plan=self.plan, amount=amount,
            currency="MAD", period_start=self.today,
            period_end=self.today + timedelta(days=30),
            due_date=self.today, status="due")
        Subscription.objects.create(
            tenant=tenant, plan=self.plan, status="active",
            end_date=self.today)
        return inv

    def test_shorthand_tender_refused_unpaid(self):
        from sales.billing import record_payment

        inv = self._invoice("h49b-shorthand", Decimal("99.00"))
        with self.assertRaises(ValueError):
            record_payment(inv.id, actor=None, amount="99.",
                           method="cash")
        inv.refresh_from_db()
        self.assertNotEqual(inv.status, "paid")
        inv2 = self._invoice("h49b-shorthand2", Decimal("0.50"))
        with self.assertRaises(ValueError):
            record_payment(inv2.id, actor=None, amount=".5",
                           method="cash")
        inv2.refresh_from_db()
        self.assertNotEqual(inv2.status, "paid")

    def test_plain_tender_still_pays(self):
        from sales.billing import record_payment

        inv = self._invoice("h49b-plain", Decimal("99.00"))
        paid = record_payment(inv.id, actor=None, amount="99.00",
                              method="cash")
        self.assertEqual(paid.status, "paid")


class PromoDecimalPlainTests(SimpleTestCase):
    def test_exponent_shorthand_refused_plain_unchanged(self):
        from menu.views import _strict_promo_decimal

        for raw in BAD:
            with self.subTest(raw=raw):
                self.assertIsNone(_strict_promo_decimal(raw))
        self.assertEqual(_strict_promo_decimal("10.00"),
                         Decimal("10.00"))
        self.assertEqual(_strict_promo_decimal(10.5),
                         Decimal("10.50"))


class SettingsImportDecimalPlainTests(SimpleTestCase):
    def test_dish_cost_price_and_weight_knobs_plain_only(self):
        from sales.views import _settings_shop_dish_values

        for raw in ("1e1", ".5", "10."):
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    _settings_shop_dish_values(
                        {"cost_price": raw}, "dish")
        with self.assertRaises(ValueError):
            _settings_shop_dish_values(
                {"selling_mode": "weight", "unit_step": "1e-1"},
                "dish")
        values = _settings_shop_dish_values(
            {"cost_price": "10.00"}, "dish")
        self.assertEqual(values["cost_price"], Decimal("10.00"))

    def test_option_price_absolute_plain_only(self):
        from sales.views import _settings_shop_option_values

        for raw in ("1e1", ".5", "10."):
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    _settings_shop_option_values(
                        {"price_absolute": raw}, "option", 0)
        kwargs, _group = _settings_shop_option_values(
            {"price_absolute": "10.00"}, "option", 0)
        self.assertEqual(kwargs["price_absolute"], Decimal("10.00"))


class MarkPaidTenderPlainTests(SimpleTestCase):
    def _post(self, data):
        from menu.views import OwnerOrderMarkPaidView

        req = APIRequestFactory().post(
            "/api/owner/orders/7/mark-paid/", data, format="json")
        req.user = _user()
        with patch("menu.views._can_edit_tenant_order",
                   return_value=True), \
                patch("menu.views._staff_clocked_in",
                      return_value=True), \
                patch("menu.views._cross_branch_response_for_order_id",
                      return_value=None):
            return OwnerOrderMarkPaidView.as_view()(req, order_id=7)

    def test_exponent_shorthand_cash_card_refused(self):
        for field in ("cash_amount", "card_amount"):
            for bad in BAD:
                with self.subTest(field=field, bad=bad):
                    resp = self._post({field: bad,
                                       "idempotency_key": "h49b-1"})
                    self.assertEqual(resp.status_code, 400, resp.data)
                    self.assertEqual(
                        resp.data.get("code"),
                        f"invalid_{field.split('_')[0]}_amount")

    def test_plain_tender_still_parses(self):
        resp = self._post({"cash_amount": "10.00"})
        self.assertEqual(resp.data.get("code"),
                         "idempotency_key_required")


class WalletChargeTopupPlainTests(SimpleTestCase):
    def test_charge_exponent_shorthand_refused(self):
        from accounts.views import _WALLET_PAY_SALT
        from menu.views import OwnerWalletChargeView

        for bad in BAD:
            with self.subTest(bad=bad):
                token = signing.dumps(
                    {"customer_id": 7}, salt=_WALLET_PAY_SALT)
                req = APIRequestFactory().post(
                    "/api/owner/wallet/charge/",
                    {"token": token, "amount": bad}, format="json")
                req.user = _user()
                req.tenant = MagicMock(id=3, schema_name="h49b")
                with patch("menu.views._can_edit_tenant_order",
                           return_value=True), \
                        patch("menu.views._staff_clocked_in",
                              return_value=True):
                    resp = OwnerWalletChargeView.as_view()(req)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("detail"),
                                 "Invalid amount.")

    def test_topup_exponent_shorthand_refused(self):
        from menu.views import OwnerWalletTopupView

        for bad in BAD:
            with self.subTest(bad=bad):
                req = APIRequestFactory().post(
                    "/api/owner/wallet/topup/",
                    {"amount": bad}, format="json")
                req.user = _user()
                req.tenant = MagicMock(id=3, schema_name="h49b")
                partner = MagicMock(id=7)
                with patch(
                        "accounts.wallet_service"
                        ".resolve_partner_customer",
                        return_value=partner), \
                        patch("accounts.models.Customer") as cust:
                    cust.objects.filter.return_value \
                        .exists.return_value = False
                    resp = OwnerWalletTopupView.as_view()(req)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("detail"),
                                 "Invalid amount.")


class LoyaltyCsvStockPlainTests(SimpleTestCase):
    def test_loyalty_points_value_multiplier_plain_only(self):
        from menu.views import OwnerLoyaltyView

        for field, bad in (("points_value", "1e-2"),
                           ("points_value", ".5"),
                           ("tier_silver_multiplier", "15e-1"),
                           ("tier_gold_multiplier", "2.")):
            with self.subTest(field=field, bad=bad):
                req = APIRequestFactory().patch(
                    "/api/owner/loyalty/", {field: bad},
                    format="json")
                req.user = _user()
                req.tenant = SimpleNamespace(id=1)
                with patch("menu.views.LoyaltyConfig.objects") as o:
                    o.get_or_create.return_value = (MagicMock(), False)
                    resp = OwnerLoyaltyView.as_view()(req)
                self.assertEqual(resp.status_code, 400, resp.data)

    def test_csv_price_exponent_shorthand_row_skipped(self):
        from menu.views import _import_menu_rows

        for price in ("1e1", ".5", "10."):
            with self.subTest(price=price):
                rows = [{"category_name": "Mains",
                         "dish_name": "Soup", "price": price}]
                with patch("menu.views.Category") as Cat, \
                        patch("menu.views.Dish") as Dish, \
                        patch("menu.views._make_unique_slug",
                              return_value="soup"):
                    Cat.objects.filter.return_value \
                        .first.return_value = MagicMock()
                    Dish.objects.filter.return_value \
                        .exists.return_value = False
                    Dish.objects.filter.return_value \
                        .count.return_value = 0
                    _c, created, skipped, errors = _import_menu_rows(
                        iter(rows), MagicMock())
                self.assertEqual(created, 0)
                self.assertEqual(skipped, 1)
                self.assertTrue(
                    any("invalid price" in e for e in errors))

    def test_ingredient_delta_recipe_qty_plain_only(self):
        from accounts.models import User
        from menu.views import (
            OwnerDishRecipeView, OwnerIngredientAdjustView)

        owner = MagicMock(spec=User)
        owner.is_authenticated = True
        owner.is_superuser = False
        owner.is_staff = False
        owner.is_platform_admin = False
        owner.role = User.Roles.TENANT_OWNER
        owner.tenant_id = 42
        owner.Roles = User.Roles
        for bad in ("1e1", ".5", "10."):
            with self.subTest(bad=bad):
                req = APIRequestFactory().post(
                    "/api/owner/ingredients/1/adjust/",
                    {"delta": bad}, format="json")
                force_authenticate(req, user=owner)
                req.tenant = MagicMock(id=42)
                with patch("menu.views.Ingredient") as Ing:
                    Ing.objects.get.return_value = MagicMock(pk=1)
                    resp = OwnerIngredientAdjustView.as_view()(
                        req, pk=1)
                self.assertEqual(resp.status_code, 400, resp.data)
                req = APIRequestFactory().post(
                    "/api/owner/dishes/1/recipe/",
                    {"ingredient": 2, "quantity": bad},
                    format="json")
                force_authenticate(req, user=owner)
                req.tenant = MagicMock(id=42)
                with patch("menu.views.Dish") as Dish, \
                        patch("menu.views.RecipeLine") as RL:
                    Dish.objects.get.return_value = MagicMock(pk=1)
                    resp = OwnerDishRecipeView.as_view()(
                        req, dish_id=1)
                self.assertEqual(resp.status_code, 400, resp.data)
                RL.objects.update_or_create.assert_not_called()


class DrawerBulkStaffPayCashPlainTests(SimpleTestCase):
    def _req(self, url, data, method="post"):
        factory = APIRequestFactory()
        req = getattr(factory, method)(url, data, format="json")
        req.user = SimpleNamespace(
            id=1, username="owner", is_authenticated=True,
            get_full_name=lambda: "Owner")
        req.data = data
        return req

    def test_drawer_open_close_plain_only(self):
        from menu.views import DrawerCloseView, DrawerOpenView

        for bad in BAD:
            with self.subTest(bad=bad):
                resp = DrawerOpenView().post(self._req(
                    "/api/owner/drawer/open/",
                    {"opening_float": bad}))
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertIn("opening_float",
                              str(resp.data.get("detail")))
                resp = DrawerCloseView().post(self._req(
                    "/api/owner/drawer/close/",
                    {"counted_total": bad}))
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertIn("counted_total",
                              str(resp.data.get("detail")))
        with patch("menu.views.DrawerSession") as DS, \
                patch("menu.views.transaction"):
            DS.objects.select_for_update.return_value.filter \
                .return_value.order_by.return_value \
                .first.return_value = None
            resp = DrawerCloseView().post(self._req(
                "/api/owner/drawer/close/",
                {"counted_total": "10.00"}))
        self.assertEqual(resp.data.get("code"), "no_open_session")

    def test_bulk_price_value_plain_only(self):
        from menu.views import DishBulkPriceUpdateView

        for bad in BAD:
            with self.subTest(bad=bad):
                req = self._req(
                    "/api/owner/dishes/bulk-price/",
                    {"action": "increase_flat", "value": bad},
                    method="patch")
                with patch("menu.views._can_edit_menu",
                           return_value=True):
                    resp = DishBulkPriceUpdateView().patch(req)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("detail"),
                                 "value must be a number.")
        req = self._req(
            "/api/owner/dishes/bulk-price/",
            {"action": "increase_flat", "value": "1.00",
             "dry_run": True}, method="patch")
        with patch("menu.views._can_edit_menu", return_value=True), \
                patch("menu.views.Dish") as Dish:
            Dish.objects.filter.return_value.select_related \
                .return_value.order_by.return_value \
                .__getitem__.return_value = []
            resp = DishBulkPriceUpdateView().patch(req)
        self.assertEqual(resp.status_code, 200, resp.data)

    def test_staff_pay_tender_plain_only(self):
        from menu.views import StaffOrderPaymentView

        for bad in BAD:
            with self.subTest(bad=bad):
                req = self._req(
                    "/api/staff/orders/999999/pay/",
                    {"method": "cash", "amount": bad})
                with patch("menu.views._can_edit_tenant_order",
                           return_value=True), \
                        patch("menu.views._staff_clocked_in",
                              return_value=True):
                    resp = StaffOrderPaymentView().post(
                        req, order_id=999999)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), "bad_amount")
        req = self._req("/api/staff/orders/999999/pay/",
                        {"method": "cash", "amount": "10.00"})
        with patch("menu.views._can_edit_tenant_order",
                   return_value=True), \
                patch("menu.views._staff_clocked_in",
                      return_value=True), \
                patch("menu.views.Order") as Ord, \
                patch("menu.views.transaction"):
            Ord.objects.select_for_update.return_value \
                .prefetch_related.return_value.filter \
                .return_value.first.return_value = None
            resp = StaffOrderPaymentView().post(req, order_id=999999)
        self.assertEqual(resp.data.get("code"), "not_found")

    def test_driver_cash_collected_plain_only(self):
        from accounts.views import DriverJobStatusUpdateView

        def _driver_req(cash):
            return SimpleNamespace(
                data={"status": "delivered",
                      "cash_collected": cash},
                user=SimpleNamespace(
                    id=9, is_driver=True, is_authenticated=True),
                FILES={})

        for bad in BAD:
            with self.subTest(bad=bad):
                resp = DriverJobStatusUpdateView().patch(
                    _driver_req(bad), job_id=999999)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_cash_collected")
        from accounts.models import DeliveryJob

        with patch("accounts.models.DeliveryJob") as DJ, \
                patch("django.db.transaction.atomic"):
            DJ.DoesNotExist = DeliveryJob.DoesNotExist
            DJ.objects.select_for_update.return_value.get \
                .side_effect = DeliveryJob.DoesNotExist
            resp = DriverJobStatusUpdateView().patch(
                _driver_req("10.00"), job_id=999999)
        self.assertEqual(resp.status_code, 404, resp.data)


class CheckoutNumericKeyTests(SimpleTestCase):
    def test_place_order_non_text_key_refused_not_aliased(self):
        from menu.views import PlaceOrderView

        for bad in (123, ["k"], {"k": 1}, True):
            with self.subTest(bad=bad):
                req = APIRequestFactory().post(
                    "/api/place-order/",
                    {"idempotency_key": bad}, format="json")
                req.user = _user()
                req.data = {"idempotency_key": bad}
                resp = PlaceOrderView().post(req)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_idempotency_key")
        req = APIRequestFactory().post(
            "/api/place-order/", {"idempotency_key": "k1"},
            format="json")
        req.user = _user()
        req.data = {"idempotency_key": "k1"}
        resp = PlaceOrderView().post(req)
        self.assertEqual(resp.data.get("code"), "tenant_missing")

    def test_staff_append_non_text_key_refused_not_aliased(self):
        from menu.views import StaffAppendOrderItemsView

        for bad in (123, ["k"], True):
            with self.subTest(bad=bad):
                req = APIRequestFactory().post(
                    "/api/staff/orders/999999/items/",
                    {"idempotency_key": bad, "items": []},
                    format="json")
                req.user = _user()
                req.data = {"idempotency_key": bad, "items": []}
                with patch("menu.views._can_edit_tenant_order",
                           return_value=True), \
                        patch("menu.views._staff_clocked_in",
                              return_value=True):
                    resp = StaffAppendOrderItemsView().post(
                        req, order_id=999999)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_idempotency_key")
        req = APIRequestFactory().post(
            "/api/staff/orders/999999/items/",
            {"idempotency_key": "k1", "items": []}, format="json")
        req.user = _user()
        req.data = {"idempotency_key": "k1", "items": []}
        with patch("menu.views._can_edit_tenant_order",
                   return_value=True), \
                patch("menu.views._staff_clocked_in",
                      return_value=True), \
                patch("menu.views.Order") as Ord:
            Ord.objects.prefetch_related.return_value.filter \
                .return_value.first.return_value = None
            resp = StaffAppendOrderItemsView().post(
                req, order_id=999999)
        self.assertEqual(resp.data.get("code"), "not_found")

    def test_owner_status_non_text_key_refused_not_aliased(self):
        from menu.views import OwnerOrderStatusUpdateView

        def _patch_req(data):
            req = APIRequestFactory().patch(
                "/api/owner/orders/999999/status/", data,
                format="json")
            req.user = _user()
            req.data = data
            with patch("menu.views._can_kitchen",
                       return_value=True), \
                    patch("menu.views._is_kitchen_only",
                          return_value=False), \
                    patch("menu.views._staff_clocked_in",
                          return_value=True), \
                    patch("menu.views"
                          "._cross_branch_response_for_order_id",
                          return_value=None):
                return OwnerOrderStatusUpdateView().patch(
                    req, order_id=999999)

        for bad in (123, ["k"], True):
            with self.subTest(bad=bad):
                resp = _patch_req({"status": "confirmed",
                                   "idempotency_key": bad})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_idempotency_key")
        with patch("menu.views.Order") as Ord, \
                patch("menu.views.transaction"):
            Ord.objects.select_for_update.return_value \
                .select_related.return_value.filter \
                .return_value.first.return_value = None
            resp = _patch_req({"status": "confirmed",
                               "idempotency_key": "k1"})
        self.assertEqual(resp.status_code, 404, resp.data)
