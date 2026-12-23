"""Kepoli next8 Track B (22 Dec 2026): checkout/orders/money.

1. Mark-paid cash/card amounts: NaN raised InvalidOperation (500)
   and sub-cent amounts were recorded unquantized, so the ledger
   leg and the drawer total could disagree by rounding. Non-finite
   and sub-cent tenders are now clean 400s.
2. Loyalty redeem threshold was checked on the BALANCE only: once
   at/over threshold a customer could redeem 1 point at a time
   (micro wallet credits below the intended minimum, FE min/step
   is the threshold). The redeemed amount itself must meet the
   threshold; float/bool points no longer truncate silently.
3. Staff append qty/option ids: float qty truncated (1.9 -> 1) and
   bool option id meant option 1. Strict integer parsing.
Wallet real money stays OFF (mocked only where the gate is the
subject); nothing here touches prod.
"""

import itertools
import uuid
from decimal import Decimal

import pytest
from django.core.cache import cache
from django.test import TransactionTestCase
from django.utils import timezone
from django_tenants.utils import schema_context
from rest_framework.test import APIRequestFactory, force_authenticate

import _dbprobe
from menu.models import Order

_DB = _dbprobe.db_available()
SCHEMA = "next8_b_22"
_phone = itertools.count(601390010)
_order_seq = itertools.count(1)


@pytest.mark.skipif(not _DB, reason="Postgres not available locally")
class Next8BPgTests(TransactionTestCase):
    def _fixture_teardown(self):
        pass

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from django.db import connection

        from tenancy.models import Plan, Profile, Tenant

        with connection.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
        Tenant.objects.filter(schema_name=SCHEMA).delete()
        cls._plan, _ = Plan.objects.get_or_create(
            code="full_pos",
            defaults={"name": "Pro", "can_checkout": True,
                      "can_whatsapp_order": True})
        tenant = Tenant(schema_name=SCHEMA, name="Next8B",
                        slug="next8-b-22", plan=cls._plan)
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant
        cls.profile = Profile.objects.create(
            tenant=tenant, phone="+212600000000",
            is_menu_published=True, is_open=True, timezone="UTC",
            cod_enabled=True, cod_min_paid_orders=0,
            cod_max_total=Decimal("1000.00"),
            cod_max_orders_per_customer_per_day=10,
            guest_cod_enabled=True,
            guest_cod_max_total=Decimal("300.00"),
            guest_cod_max_orders_per_phone_per_day=3,
            guest_cod_max_orders_per_ip_per_hour=0,
            guest_cod_duplicate_window_minutes=0,
            guest_cod_no_show_block_threshold=3,
            marketplace_commission_pct=Decimal("0.10"))

        from accounts.models import Customer, User

        suf = uuid.uuid4().hex[:8]
        cls.waiter = User.objects.create_user(
            username=f"n8b-w-{suf}", password="test-pass-123",
            role=User.Roles.TENANT_STAFF, tenant=tenant,
            perm_manage_orders=True, perm_void=True)
        cls.customer = Customer.objects.create(
            phone="+212" + str(next(_phone)), phone_verified=True,
            name="Signed", wallet_balance=Decimal("500.00"),
            loyalty_points=100)

    @classmethod
    def tearDownClass(cls):
        try:
            from django.db import connection

            with connection.cursor() as cur:
                cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
            cls.tenant_row.delete()
        finally:
            super().tearDownClass()

    def setUp(self):
        super().setUp()
        cache.clear()
        self.factory = APIRequestFactory()
        from accounts.models import Customer, WalletTransaction
        from tenancy.models import Profile

        WalletTransaction.objects.filter(customer=self.customer).delete()
        Customer.objects.filter(pk=self.customer.pk).update(
            wallet_balance=Decimal("500.00"), loyalty_points=100,
            is_suspended=False)
        self.customer.refresh_from_db()
        Profile.objects.filter(pk=self.profile.pk).update(
            is_menu_published=True, is_open=True, timezone="UTC",
            business_hours_schedule={})
        self.profile.refresh_from_db()
        with schema_context(SCHEMA):
            from menu.models import (
                Branch, Category, ClosureDate, Dish, DishOption,
                GuestCodPhoneFlag, HappyHour, OptionGroup, OrderItem,
                OrderPayment, Promotion, Rating, SessionParticipant,
                SessionPayment, Shift, SuperCategory, TableLink,
                TableSession,
            )

            for model in (Rating, SessionPayment, SessionParticipant,
                          OrderPayment, OrderItem, Order, TableSession,
                          TableLink, Promotion, DishOption, OptionGroup,
                          HappyHour, Dish, Category, SuperCategory,
                          Shift, Branch, GuestCodPhoneFlag, ClosureDate):
                model.objects.all().delete()
            self.branch = Branch.objects.create(
                name="Next8B", slug="main", is_default=True, is_active=True)
            super_category = SuperCategory.objects.create(
                name="Food", slug="food", is_published=True)
            self.category = Category.objects.create(
                super_category=super_category, name="Mains", slug="mains",
                is_published=True)
            Shift.objects.create(
                user_id=self.waiter.id, user_name="Waiter",
                clock_in=timezone.now())


    def _order(self, total="80.00", **kw):
        defaults = dict(
            order_number=f"N8B-{next(_order_seq):05d}",
            status=Order.Status.PENDING,
            fulfillment_type=Order.FulfillmentType.PICKUP,
            customer_name="Signed",
            customer_phone=self.customer.phone,
            total=Decimal(total), currency="MAD", branch=self.branch)
        defaults.update(kw)
        with schema_context(SCHEMA):
            return Order.objects.create(**defaults)

    def _staff_req(self, path, data):
        req = self.factory.post(path, data, format="json")
        req.tenant = self.tenant_row
        req.session = {}
        force_authenticate(req, user=self.waiter)
        return req

    # 1. mark-paid money strictness -----------------------------------
    def test_mark_paid_nan_and_subcent_refused(self):
        from menu.views import OwnerOrderMarkPaidView

        for payload in ({"cash_amount": "NaN"},
                        {"card_amount": "NaN"},
                        {"cash_amount": "Infinity"},
                        {"cash_amount": "80.005"},
                        {"card_amount": "0.001"}):
            order = self._order(total="80.00", customer=self.customer)
            req = self._staff_req(
                f"/api/owner/orders/{order.id}/mark-paid/", payload)
            with schema_context(SCHEMA):
                resp = OwnerOrderMarkPaidView.as_view()(
                    req, order_id=order.id)
            self.assertEqual(resp.status_code, 400, (payload, resp.data))
            with schema_context(SCHEMA):
                order.refresh_from_db()
                self.assertEqual(
                    order.payment_status, Order.PaymentStatus.UNPAID)
                self.assertEqual(order.payments.count(), 0)

    def test_mark_paid_exact_cash_still_settles(self):
        from menu.views import OwnerOrderMarkPaidView

        order = self._order(total="80.00", customer=self.customer)
        req = self._staff_req(
            f"/api/owner/orders/{order.id}/mark-paid/",
            {"cash_amount": "80.00", "idempotency_key": "next8-mp-80"})
        with schema_context(SCHEMA):
            resp = OwnerOrderMarkPaidView.as_view()(req, order_id=order.id)
            order.refresh_from_db()
        self.assertEqual(resp.status_code, 200, getattr(resp, "data", None))
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)

    # 2. loyalty redeem threshold --------------------------------------
    def _loyalty_cfg(self):
        from menu.models import LoyaltyConfig

        with schema_context(SCHEMA):
            LoyaltyConfig.objects.all().delete()
            return LoyaltyConfig.objects.create(
                enabled=True, points_per_unit=10, redeem_threshold=100,
                points_value=Decimal("0.0100"))

    def _redeem(self, points):
        from unittest.mock import patch

        from menu.views import CustomerLoyaltyRedeemView

        req = self.factory.post(
            "/api/customer/loyalty/redeem/", {"points": points},
            format="json")
        req.tenant = self.tenant_row
        req.session = {}
        force_authenticate(req, user=self.customer)
        with schema_context(SCHEMA), patch(
                "accounts.wallet_service.wallet_real_money_enabled",
                return_value=True), patch(
                "accounts.wallet_service.credit_wallet") as credit:
            resp = CustomerLoyaltyRedeemView.as_view()(req)
        return resp, credit

    def test_loyalty_redeem_below_threshold_amount_refused(self):
        from accounts.models import Customer

        self._loyalty_cfg()
        Customer.objects.filter(pk=self.customer.pk).update(
            loyalty_points=150)
        self.customer.refresh_from_db()
        for points in (1, 50, 99, 100.9, True):
            resp, credit = self._redeem(points)
            self.assertEqual(resp.status_code, 400, (points, resp.data))
            credit.assert_not_called()
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.loyalty_points, 150)

    def test_loyalty_redeem_at_threshold_still_works(self):
        from accounts.models import Customer

        self._loyalty_cfg()
        Customer.objects.filter(pk=self.customer.pk).update(
            loyalty_points=150)
        self.customer.refresh_from_db()
        resp, credit = self._redeem(100)
        self.assertEqual(resp.status_code, 200, getattr(resp, "data", None))
        credit.assert_called_once()
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.loyalty_points, 50)

    # 3. append strict ints ---------------------------------------------
    def test_append_float_qty_and_bool_option_refused(self):
        from menu.models import Dish
        from menu.views import StaffAppendOrderItemsView

        with schema_context(SCHEMA):
            Dish.objects.create(
                category=self.category, name="Tagine", slug="tagine",
                price=Decimal("50.00"), currency="MAD",
                is_published=True, is_available=True)
        order = self._order(
            total="50.00", customer=self.customer,
            status=Order.Status.CONFIRMED,
            fulfillment_type=Order.FulfillmentType.TABLE,
            table_slug="t8", table_label="Table 8")
        for items in (
                [{"dish_slug": "tagine", "qty": 1.9}],
                [{"dish_slug": "tagine", "qty": 1,
                  "option_ids": [True]}],
                [{"dish_slug": "tagine", "qty": 1,
                  "option_ids": [1.5]}]):
            req = self._staff_req(
                f"/api/staff/orders/{order.id}/items/", {"items": items})
            with schema_context(SCHEMA):
                resp = StaffAppendOrderItemsView.as_view()(
                    req, order_id=order.id)
            self.assertEqual(resp.status_code, 400, (items, resp.data))
            with schema_context(SCHEMA):
                self.assertEqual(order.items.count(), 0)
