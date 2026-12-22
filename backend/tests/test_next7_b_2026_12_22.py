"""Kepoli next7 Track B regressions (22 Dec 2026).

1. Trusted COD had no duplicate guard (guest lane did): a trusted
   double-tap placed two identical cash orders. Shared guard now
   binds both lanes; recent scan 5 -> 50 rows (five different carts
   shed the duplicate of the first).
2. Void/comp that emptied the order burned the promo/flash use
   (never cancelled, so never restored) and let the discount offset
   the tip while loyalty points came back; PAID wallet refund was
   min(line, wallet) instead of the reconciled overpay. Discounts
   now restore before recompute/refund; partial void keeps promo.
3. Checkout fingerprint missed dropoff/attribution fields (pin,
   landmark, participant token, promo_opt_out, fired_course, note):
   same key with a moved pin replayed the first order.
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
SCHEMA = "next7_b_22"
_phone = itertools.count(601390010)
_order_seq = itertools.count(1)


@pytest.mark.skipif(not _DB, reason="Postgres not available locally")
class Next7BPgTests(TransactionTestCase):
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
        tenant = Tenant(schema_name=SCHEMA, name="Next7B",
                        slug="next7-b-22", plan=cls._plan)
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
            username=f"n7b-w-{suf}", password="test-pass-123",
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
                name="Next7B", slug="main", is_default=True, is_active=True)
            super_category = SuperCategory.objects.create(
                name="Food", slug="food", is_published=True)
            self.category = Category.objects.create(
                super_category=super_category, name="Mains", slug="mains",
                is_published=True)
            Shift.objects.create(
                user_id=self.waiter.id, user_name="Waiter",
                clock_in=timezone.now())

    # helpers -------------------------------------------------------------
    def _order(self, total="80.00", **kw):
        defaults = dict(
            order_number=f"N7B-{next(_order_seq):05d}",
            status=Order.Status.PENDING,
            fulfillment_type=Order.FulfillmentType.PICKUP,
            customer_name="Signed",
            customer_phone=self.customer.phone,
            total=Decimal(total), currency="MAD", branch=self.branch)
        defaults.update(kw)
        with schema_context(SCHEMA):
            return Order.objects.create(**defaults)

    def _item(self, order, subtotal="80.00", qty=1, slug="tagine", **kw):
        from menu.models import OrderItem

        with schema_context(SCHEMA):
            return OrderItem.objects.create(
                order=order, dish_slug=slug, dish_name="Tagine",
                unit_price=Decimal(subtotal), qty=qty,
                subtotal=Decimal(subtotal) * qty, station="kitchen", **kw)

    def _dish_with_required_option(self, price="100.00"):
        from menu.models import Dish, DishOption, OptionGroup

        with schema_context(SCHEMA):
            dish = Dish.objects.create(
                category=self.category, name="Tagine", slug="tagine",
                price=Decimal(price), currency="MAD",
                is_published=True, is_available=True)
            group = OptionGroup.objects.create(
                dish=dish, name="Size", min_select=1, max_select=1)
            option = DishOption.objects.create(
                dish=dish, group=group, name="Large",
                price_delta=Decimal("10.00"))
            return dish, option

    def _table_session(self, slug="t7", label="Table 7", **kw):
        from menu.models import TableLink, TableSession

        with schema_context(SCHEMA):
            table = TableLink.objects.create(label=label, slug=slug)
            session = TableSession.objects.create(
                table=table,
                status=kw.pop("status", TableSession.Status.DINING),
                opened_via="qr_round", **kw)
            return table, session

    def _refresh(self, obj):
        with schema_context(SCHEMA):
            obj.refresh_from_db()
        return obj

    def _staff_req(self, path, data):
        req = self.factory.post(path, data, format="json")
        req.tenant = self.tenant_row
        req.session = {}
        force_authenticate(req, user=self.waiter)
        return req

    # 1. trusted COD duplicate ---------------------------------------------
    def test_trusted_cod_duplicate_and_scan_shed(self):
        from menu.guest_cod import check_trusted_cod

        profile = self.profile
        profile.guest_cod_duplicate_window_minutes = 10
        items = [{"slug": "soup", "qty": 1, "option_ids": []}]
        first = self._order(
            total="50.00", customer=self.customer, is_trusted_cod=True)
        self._item(first, subtotal="50.00", slug="soup")
        with schema_context(SCHEMA):
            err = check_trusted_cod(
                profile, phone=self.customer.phone,
                customer_id=self.customer.id, total=Decimal("50.00"),
                account_phone=self.customer.phone, items=items)
        self.assertIsNotNone(err)
        self.assertEqual(err["code"], "guest_cod_duplicate")
        self.assertEqual(err["order_number"], first.order_number)
        # Different cart is not a duplicate.
        with schema_context(SCHEMA):
            err = check_trusted_cod(
                profile, phone=self.customer.phone,
                customer_id=self.customer.id, total=Decimal("20.00"),
                account_phone=self.customer.phone,
                items=[{"slug": "tea", "qty": 1, "option_ids": []}])
        self.assertIsNone(err)
        # Six different carts inside the window must not shed the
        # duplicate of the first (old scan capped at 5 recent rows).
        for i in range(6):
            other = self._order(
                total=f"{21 + i}.00", customer=self.customer,
                is_trusted_cod=True)
            self._item(other, subtotal=f"{21 + i}.00", slug=f"dish{i}")
        with schema_context(SCHEMA):
            err = check_trusted_cod(
                profile, phone="+212699999999",
                customer_id=self.customer.id, total=Decimal("50.00"),
                account_phone=self.customer.phone, items=items)
        self.assertIsNotNone(err)
        self.assertEqual(err["code"], "guest_cod_duplicate")

    # 2. emptied void/comp discount restore ----------------------------------
    def _promo(self, use_count=1):
        from menu.models import Promotion

        with schema_context(SCHEMA):
            return Promotion.objects.create(
                name="Half", promo_type=Promotion.Type.FIXED,
                discount_value=Decimal("50.00"), use_count=use_count,
                max_uses=1)

    def test_void_emptied_restores_promo_and_tip_refund(self):
        from menu.views import StaffVoidOrderItemView

        promo = self._promo()
        order = self._order(
            total="70.00", customer=self.customer,
            status=Order.Status.CONFIRMED,
            payment_status=Order.PaymentStatus.PAID,
            wallet_amount_paid=Decimal("70.00"),
            promotion_discount=Decimal("50.00"),
            applied_promotion_id=promo.id,
            applied_promotion_name="Half",
            tip_amount=Decimal("20.00"))
        item = self._item(order, subtotal="100.00", slug="tagine")
        req = self._staff_req(
            f"/api/staff/orders/{order.id}/items/{item.id}/void/",
            {"reason": "guest left"})
        with schema_context(SCHEMA):
            resp = StaffVoidOrderItemView.as_view()(
                req, order_id=order.id, item_id=item.id)
        self.assertEqual(resp.status_code, 200, getattr(resp, "data", None))
        self._refresh(order)
        self._refresh(promo)
        self.customer.refresh_from_db()
        # Promo use back, discount cleared, tip still due and covered
        # by the wallet money left after the exact overpay refund.
        self.assertEqual(promo.use_count, 0)
        self.assertEqual(order.promotion_discount, Decimal("0"))
        self.assertIsNone(order.applied_promotion_id)
        self.assertEqual(order.total, Decimal("20.00"))
        self.assertEqual(order.wallet_amount_paid, Decimal("20.00"))
        self.assertEqual(self.customer.wallet_balance, Decimal("550.00"))

    def test_comp_emptied_restores_loyalty_tip_due(self):
        from menu.views import StaffCompOrderItemView

        order = self._order(
            total="110.00", customer=self.customer,
            status=Order.Status.CONFIRMED,
            loyalty_discount=Decimal("10.00"),
            redeemed_loyalty_points=100,
            tip_amount=Decimal("20.00"))
        item = self._item(order, subtotal="100.00", slug="tagine")
        req = self._staff_req(
            f"/api/staff/orders/{order.id}/items/{item.id}/comp/",
            {"reason": "goodwill"})
        with schema_context(SCHEMA):
            resp = StaffCompOrderItemView.as_view()(
                req, order_id=order.id, item_id=item.id)
        self.assertEqual(resp.status_code, 200, getattr(resp, "data", None))
        self._refresh(order)
        self.customer.refresh_from_db()
        self.assertEqual(order.loyalty_discount, Decimal("0"))
        self.assertEqual(order.redeemed_loyalty_points, 0)
        self.assertEqual(self.customer.loyalty_points, 200)
        # Points came back, so they no longer offset the tip.
        self.assertEqual(order.total, Decimal("20.00"))

    def test_partial_void_keeps_promo(self):
        from menu.views import StaffVoidOrderItemView

        promo = self._promo()
        order = self._order(
            total="120.00", customer=self.customer,
            status=Order.Status.CONFIRMED,
            promotion_discount=Decimal("30.00"),
            applied_promotion_id=promo.id,
            applied_promotion_name="Half")
        self._item(order, subtotal="100.00", slug="tagine")
        small = self._item(order, subtotal="50.00", slug="tea")
        req = self._staff_req(
            f"/api/staff/orders/{order.id}/items/{small.id}/void/",
            {"reason": "changed mind"})
        with schema_context(SCHEMA):
            resp = StaffVoidOrderItemView.as_view()(
                req, order_id=order.id, item_id=small.id)
        self.assertEqual(resp.status_code, 200, getattr(resp, "data", None))
        self._refresh(order)
        self._refresh(promo)
        self.assertEqual(promo.use_count, 1)
        self.assertEqual(order.promotion_discount, Decimal("30.00"))
        self.assertEqual(order.total, Decimal("70.00"))

    # 3. fingerprint completeness ---------------------------------------------
    def test_fingerprint_dropoff_and_attribution(self):
        from menu.order_service import (
            checkout_idempotency_fingerprint as fp,
        )

        base = {"items": [{"slug": "soup", "qty": 1}],
                "fulfillment_type": "delivery",
                "customer_phone": "+212611111111",
                "delivery_address": "Rue 1",
                "delivery_lat": 33.5, "delivery_lng": -7.6}
        # Coordinate spelling absorbed.
        self.assertEqual(
            fp(base), fp(dict(base, delivery_lat="33.500000")))
        for changed in (
            dict(base, delivery_lat=33.6),
            dict(base, delivery_landmark="Near the mosque"),
            dict(base, delivery_floor="3"),
            dict(base, customer_note="No onion"),
            dict(base, participant_token="tok-a"),
            dict(base, promo_opt_out=True),
            dict(base, fired_course=4),
            dict(base, table_label="T7"),
        ):
            self.assertNotEqual(fp(base), fp(changed), changed)
        self.assertEqual(
            fp(dict(base, participant_token="tok-a")),
            fp(dict(base, participant_token="tok-a")))
