"""Kepoli next6 Track B regressions (22 Dec 2026).

1. Partial staff item transfer kept promotion/loyalty/tip WHOLE on
   the source: moving most food off a discounted tab floored the
   source at 0 and re-charged moved food full-price (combined bill
   grew). Adjustments now follow moved food pro-rata.
2. Checkout idempotency replay was lane-blind (same key, changed
   cart/customer/channel returned the first order + tracking
   token). A canonical request fingerprint is stamped at placement
   (menu 0098); mismatch refuses 409 on direct + marketplace,
   pre-check and race paths. Legacy blank-fingerprint orders
   lane-check customer/phone/fulfillment.
3. Staff append idempotency was lane-blind and race-open: same key
   with different items returned 201 while dropping them, and a
   simultaneous same-key submit double-appended. Marker now carries
   the append fingerprint; mismatch/in-progress refuse 409, a
   cache.add claim guards the atomic block.
4. move_session/merge_sessions took session->table locks against
   open/attach table->session (deadlock-abort). Both now lock
   tables (id order) before sessions, with session_moved retry.
5. COD duplicate guard bound contact phone + confirmation lane
   only: rotating phones or a trusted-lane first order shed it.
   It now matches phone OR account across both COD lanes.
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
from menu import table_session_service as svc
from menu.models import Order

_DB = _dbprobe.db_available()
SCHEMA = "next6_b_22"
_phone = itertools.count(601290010)
_order_seq = itertools.count(1)


@pytest.mark.skipif(not _DB, reason="Postgres not available locally")
class Next6BPgTests(TransactionTestCase):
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
        tenant = Tenant(schema_name=SCHEMA, name="Next6B",
                        slug="next6-b-22", plan=cls._plan)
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
            username=f"n6b-w-{suf}", password="test-pass-123",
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
                name="Next6B", slug="main", is_default=True, is_active=True)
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
            order_number=f"N6B-{next(_order_seq):05d}",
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

    # 1. partial transfer pro-rata -------------------------------------------
    def test_partial_transfer_adjustments_follow_food(self):
        from menu.views import StaffTransferItemsView

        src = self._order(
            total="60.00", fulfillment_type=Order.FulfillmentType.TABLE,
            status=Order.Status.CONFIRMED,
            promotion_discount=Decimal("50.00"),
            loyalty_discount=Decimal("10.00"),
            redeemed_loyalty_points=100,
            tip_amount=Decimal("20.00"),
            points_earned=100)
        big = self._item(src, subtotal="90.00", slug="big")
        self._item(src, subtotal="10.00", slug="small")
        dest = self._order(
            total="0.00", fulfillment_type=Order.FulfillmentType.TABLE,
            status=Order.Status.CONFIRMED)
        req = self._staff_req(
            f"/api/staff/orders/{src.id}/transfer-items/",
            {"item_ids": [big.id], "dest_order_id": dest.id})
        with schema_context(SCHEMA):
            resp = StaffTransferItemsView.as_view()(req, src_order_id=src.id)
        self.assertEqual(resp.status_code, 200, getattr(resp, "data", None))
        self._refresh(src); self._refresh(dest)
        # 90% of food moved: promo 45, loyalty 9, tip 18 follow.
        self.assertEqual(src.promotion_discount, Decimal("5.00"))
        self.assertEqual(dest.promotion_discount, Decimal("45.00"))
        self.assertEqual(src.loyalty_discount, Decimal("1.00"))
        self.assertEqual(dest.loyalty_discount, Decimal("9.00"))
        self.assertEqual(src.redeemed_loyalty_points, 10)
        self.assertEqual(dest.redeemed_loyalty_points, 90)
        self.assertEqual(src.tip_amount, Decimal("2.00"))
        self.assertEqual(dest.tip_amount, Decimal("18.00"))
        # Combined bill unchanged: 100 food -50 -10 +20 = 60.
        self.assertEqual(src.total, Decimal("6.00"))
        self.assertEqual(dest.total, Decimal("54.00"))
        self.assertEqual(src.total + dest.total, Decimal("60.00"))

    # 2. checkout fingerprint --------------------------------------------------
    def test_fingerprint_canonical_and_legacy_lane(self):
        from types import SimpleNamespace as NS

        from menu.order_service import (
            checkout_idempotency_fingerprint as fp,
            checkout_replay_mismatch as mismatch,
        )
        a = {"items": [{"slug": "soup", "qty": 1, "option_ids": [3, 3]},
                       {"slug": "tea", "qty": "2"}],
             "fulfillment_type": " pickup ", "tip_amount": "10",
             "customer_phone": "+212 611-111111"}
        b = {"items": [{"slug": "tea", "qty": 2},
                       {"slug": "soup", "qty": 1, "option_ids": [3]}],
             "fulfillment_type": "pickup", "tip_amount": "10.00",
             "customer_phone": "0611111111"}
        self.assertEqual(fp(a), fp(b))
        changed = dict(a, items=[{"slug": "soup", "qty": 2}])
        self.assertNotEqual(fp(a), fp(changed))
        self.assertNotEqual(fp(a), fp(a, source="marketplace"))
        self.assertNotEqual(fp(a), fp(a, customer_id=7))
        legacy = NS(idempotency_fingerprint="", customer_id=7,
                    customer_phone="+212611111111",
                    fulfillment_type="pickup")
        self.assertFalse(mismatch(legacy, "x", customer_id=7,
                                  phone="0611111111",
                                  fulfillment_type="pickup"))
        self.assertTrue(mismatch(legacy, "x", customer_id=None))
        self.assertTrue(mismatch(legacy, "x", customer_id=8))
        self.assertTrue(mismatch(legacy, "x", customer_id=7,
                                 phone="0622222222"))
        stamped = NS(idempotency_fingerprint=fp(a), customer_id=None,
                     customer_phone="", fulfillment_type="")
        self.assertFalse(mismatch(stamped, fp(b)))
        self.assertTrue(mismatch(stamped, fp(changed)))

    def test_direct_checkout_replay_mismatch_refused(self):
        from menu.order_service import checkout_idempotency_fingerprint as fp
        from menu.views import PlaceOrderView

        payload = {"idempotency_key": "n6b-direct-1",
                   "items": [{"slug": "soup", "qty": 1}],
                   "fulfillment_type": "pickup",
                   "customer_name": "Guest",
                   "customer_phone": "+212611111111",
                   "payment_method": "cash"}
        self._order(total="50.00", idempotency_key="n6b-direct-1",
                    idempotency_fingerprint=fp(payload, source="direct"),
                    customer_phone="+212611111111")

        def _post(data):
            req = self.factory.post("/api/place-order/", data, format="json")
            req.tenant = self.tenant_row
            req.session = {}
            with schema_context(SCHEMA):
                return PlaceOrderView.as_view()(req)

        resp = _post(payload)
        self.assertEqual(resp.status_code, 201, getattr(resp, "data", None))
        self.assertTrue(resp.data.get("idempotent_replay"))
        changed = dict(payload, items=[{"slug": "soup", "qty": 3}])
        resp = _post(changed)
        self.assertEqual(resp.status_code, 409, getattr(resp, "data", None))
        self.assertEqual(resp.data["code"], "idempotency_mismatch")
        self.assertNotIn("tracking_token", resp.data)

    def test_marketplace_replay_mismatch_refused(self):
        from accounts.views import MarketplacePlaceOrderView
        from menu.order_service import checkout_idempotency_fingerprint as fp

        payload = {"restaurant": "next6-b-22",
                   "idempotency_key": "n6b-mkt-1",
                   "items": [{"slug": "soup", "qty": 1}],
                   "fulfillment_type": "pickup",
                   "payment_method": "cash",
                   "customer_name": "Guest",
                   "customer_phone": "+212611111111"}
        self._order(total="50.00", idempotency_key="n6b-mkt-1",
                    idempotency_fingerprint=fp(payload, source="marketplace"),
                    customer_phone="+212611111111",
                    source=Order.Source.MARKETPLACE)

        def _post(data):
            req = self.factory.post("/api/marketplace/order/", data,
                                    format="json")
            req.session = {}
            return MarketplacePlaceOrderView.as_view()(req)

        resp = _post(payload)
        self.assertEqual(resp.status_code, 201, getattr(resp, "data", None))
        self.assertTrue(resp.data.get("idempotent_replay"))
        resp = _post(dict(payload, tip_amount="20.00"))
        self.assertEqual(resp.status_code, 409, getattr(resp, "data", None))
        self.assertEqual(resp.data["code"], "idempotency_mismatch")

    # 3. staff append fingerprint ----------------------------------------------
    def test_staff_append_idempotency_fingerprint(self):
        from menu.models import Dish
        from menu.views import StaffAppendOrderItemsView

        with schema_context(SCHEMA):
            Dish.objects.create(
                category=self.category, name="Soup", slug="soup",
                price=Decimal("50.00"), currency="MAD",
                is_published=True, is_available=True)
            Dish.objects.create(
                category=self.category, name="Tea", slug="tea",
                price=Decimal("20.00"), currency="MAD",
                is_published=True, is_available=True)
        order = self._order(
            total="0.00", fulfillment_type=Order.FulfillmentType.TABLE,
            status=Order.Status.CONFIRMED)

        def _append(items, key="n6b-append-1"):
            req = self._staff_req(
                f"/api/staff/orders/{order.id}/items/",
                {"items": items, "idempotency_key": key})
            with schema_context(SCHEMA):
                return StaffAppendOrderItemsView.as_view()(
                    req, order_id=order.id)

        resp = _append([{"dish_slug": "soup", "qty": 1}])
        self.assertEqual(resp.status_code, 201, getattr(resp, "data", None))
        resp = _append([{"dish_slug": "soup", "qty": 1}])
        self.assertEqual(resp.status_code, 201, getattr(resp, "data", None))
        resp = _append([{"dish_slug": "tea", "qty": 1}])
        self.assertEqual(resp.status_code, 409, getattr(resp, "data", None))
        self.assertEqual(resp.data["code"], "idempotency_mismatch")
        with schema_context(SCHEMA):
            self.assertEqual(order.items.count(), 1)
        # In-flight claim with the same fingerprint refuses, not doubles.
        from django.db import connection
        with schema_context(SCHEMA):
            schema_name = connection.schema_name
        cache.set(
            f"staff_append_idem:{schema_name}:{order.id}:n6b-append-2",
            {"fingerprint": "0" * 64, "state": "pending"}, 300)
        resp = _append([{"dish_slug": "tea", "qty": 1}], key="n6b-append-2")
        self.assertEqual(resp.status_code, 409, getattr(resp, "data", None))
        self.assertIn(resp.data["code"],
                      ("idempotency_mismatch", "idempotency_in_progress"))

    # 4. move/merge still work under table-first locks -------------------------
    def test_move_and_merge_sessions(self):
        from menu.models import TableLink

        table_a, session_a = self._table_session(slug="ta", label="A")
        table_b, session_b = self._table_session(slug="tb", label="B")
        with schema_context(SCHEMA):
            table_c = TableLink.objects.create(label="C", slug="tc")
            moved = svc.move_session(session_a, table_c)
            self.assertEqual(moved.table_id, table_c.id)
            merged = svc.merge_sessions(moved, session_b)
            self.assertEqual(merged.pk, session_b.pk)
        self._refresh(session_a)
        self.assertEqual(session_a.status, "merged")

    # 5. COD duplicate account lane ---------------------------------------------
    def test_cod_duplicate_binds_account_and_trusted_lane(self):
        from menu.guest_cod import check_guest_cod

        profile = self.profile
        profile.guest_cod_duplicate_window_minutes = 10
        profile.guest_cod_max_orders_per_phone_per_day = 0
        items = [{"slug": "soup", "qty": 1, "option_ids": []}]
        # First order: trusted lane, account-bound, old contact phone.
        first = self._order(
            total="50.00", customer=self.customer,
            customer_phone="+212611111111", is_trusted_cod=True)
        self._item(first, subtotal="50.00", slug="soup")
        with schema_context(SCHEMA):
            err = check_guest_cod(
                profile, phone="+212622222222", ip=None,
                total=Decimal("50.00"), items=items,
                customer_id=self.customer.id,
                account_phone=self.customer.phone)
        self.assertIsNotNone(err)
        self.assertEqual(err["code"], "guest_cod_duplicate")
        # Different cart is not a duplicate.
        with schema_context(SCHEMA):
            err = check_guest_cod(
                profile, phone="+212622222222", ip=None,
                total=Decimal("20.00"),
                items=[{"slug": "tea", "qty": 1, "option_ids": []}],
                customer_id=self.customer.id,
                account_phone=self.customer.phone)
        self.assertIsNone(err)
