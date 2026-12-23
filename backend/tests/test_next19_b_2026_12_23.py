"""Kepoli next19 Track B: partial-transfer drift + promo split-use.

Fresh: the partial-transfer pro-rata mover and _recompute_order_totals
parsed promotion/loyalty/tip raw -- a NaN discount crashed the
transfer (Decimal NaN comparison in max()/<=), drift stacked onto
the destination, a negative discount inflated the bill. Only finite
positive money moves/counts; a drifted destination amount reads 0.
Carried (partial-transfer promo/flash split-use): the discount split
pro-rata but the consumed-use stamps stayed on the source, so
cancelling the source restored the use while the destination kept
most of the discount (double benefit), and cancelling the
destination restored nothing. The stamps now follow the majority
discount share, exactly once. Wallet OFF.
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
SCHEMA = "next19_b_23"
_phone = itertools.count(601290910)
_order_seq = itertools.count(1)


@pytest.mark.skipif(not _DB, reason="Postgres not available locally")
class Next19BPgTests(TransactionTestCase):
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
        tenant = Tenant(schema_name=SCHEMA, name="Next19B",
                        slug="next19-b-23", plan=cls._plan)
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
                name="Next19B", slug="main", is_default=True, is_active=True)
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
            order_number=f"N19B-{next(_order_seq):05d}",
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

    def _transfer(self, src, dest, item):
        from menu.views import StaffTransferItemsView

        req = self._staff_req(
            f"/api/staff/orders/{src.id}/transfer-items/",
            {"item_ids": [item.id], "dest_order_id": dest.id})
        with schema_context(SCHEMA):
            return StaffTransferItemsView.as_view()(req, src_order_id=src.id)

    # fresh: partial-transfer / recompute drift ---------------------------
    def test_partial_transfer_drifted_money_never_crashes_or_stacks(self):
        for label, src_kw, dest_kw in (
            ("nan-promo", {"promotion_discount": Decimal("NaN")}, {}),
            ("nan-tip", {"tip_amount": Decimal("NaN")}, {}),
            ("neg-promo", {"promotion_discount": Decimal("-50.00")}, {}),
            ("nan-dest", {"promotion_discount": Decimal("50.00")},
             {"promotion_discount": Decimal("NaN"),
              "tip_amount": Decimal("NaN")}),
        ):
            with self.subTest(label=label):
                # DecimalField save validates finite: inject drift
                # via raw SQL like a legacy/corrupt row would arrive.
                def _split(kw):
                    clean, drift = {}, {}
                    for k, v in kw.items():
                        if isinstance(v, Decimal) and not v.is_finite():
                            drift[k] = v
                        else:
                            clean[k] = v
                    return clean, drift

                def _inject(order, drift):
                    if not drift:
                        return
                    from django.db import connection

                    with schema_context(SCHEMA):
                        with connection.cursor() as cur:
                            for k, v in drift.items():
                                cur.execute(
                                    f"UPDATE menu_order SET {k} = "
                                    "%s::numeric WHERE id = %s",
                                    [str(v), order.id])
                    self._refresh(order)

                src_clean, src_drift = _split(src_kw)
                dest_clean, dest_drift = _split(dest_kw)
                src = self._order(
                    total="100.00",
                    fulfillment_type=Order.FulfillmentType.TABLE,
                    status=Order.Status.CONFIRMED, **src_clean)
                _inject(src, src_drift)
                big = self._item(src, subtotal="90.00", slug="big")
                self._item(src, subtotal="10.00", slug="small")
                dest = self._order(
                    total="0.00",
                    fulfillment_type=Order.FulfillmentType.TABLE,
                    status=Order.Status.CONFIRMED, **dest_clean)
                _inject(dest, dest_drift)
                resp = self._transfer(src, dest, big)
                self.assertEqual(resp.status_code, 200,
                                 getattr(resp, "data", None))
                self._refresh(src); self._refresh(dest)
                for order in (src, dest):
                    for field in ("promotion_discount", "loyalty_discount",
                                  "tip_amount", "total"):
                        value = getattr(order, field)
                        self.assertTrue(
                            value.is_finite() and value >= 0,
                            f"{label} {field}={value}")
                if label == "nan-dest":
                    # Valid 50 promo: 45 follows the 90% food share,
                    # drifted dest amounts read as 0, never stack.
                    self.assertEqual(dest.promotion_discount,
                                     Decimal("45.00"))
                    self.assertEqual(src.promotion_discount,
                                     Decimal("5.00"))

    # carried: promo/flash split-use stamp follows majority share ---------
    def test_partial_transfer_majority_share_moves_promo_stamp(self):
        from menu.models import Promotion

        with schema_context(SCHEMA):
            promo = Promotion.objects.create(
                name="N19B10", use_count=1)
        src = self._order(
            total="50.00", fulfillment_type=Order.FulfillmentType.TABLE,
            status=Order.Status.CONFIRMED,
            promotion_discount=Decimal("50.00"),
            applied_promotion_id=promo.id,
            applied_promotion_name="N19B10",
            applied_flash_sale_id=777)
        big = self._item(src, subtotal="90.00", slug="big")
        self._item(src, subtotal="10.00", slug="small")
        dest = self._order(
            total="0.00", fulfillment_type=Order.FulfillmentType.TABLE,
            status=Order.Status.CONFIRMED)
        resp = self._transfer(src, dest, big)
        self.assertEqual(resp.status_code, 200, getattr(resp, "data", None))
        self._refresh(src); self._refresh(dest)
        # 90% of the discount moved: the single consumed use (promo +
        # flash stamps) must live on the destination, exactly once.
        self.assertEqual(dest.applied_promotion_id, promo.id)
        self.assertEqual(dest.applied_flash_sale_id, 777)
        self.assertIsNone(src.applied_promotion_id)
        self.assertIsNone(src.applied_flash_sale_id)

    def test_partial_transfer_minority_share_keeps_stamp_on_source(self):
        from menu.models import Promotion

        with schema_context(SCHEMA):
            promo = Promotion.objects.create(
                name="N19B11", use_count=1)
        src = self._order(
            total="50.00", fulfillment_type=Order.FulfillmentType.TABLE,
            status=Order.Status.CONFIRMED,
            promotion_discount=Decimal("50.00"),
            applied_promotion_id=promo.id,
            applied_promotion_name="N19B11")
        small = self._item(src, subtotal="10.00", slug="small")
        self._item(src, subtotal="90.00", slug="big")
        dest = self._order(
            total="0.00", fulfillment_type=Order.FulfillmentType.TABLE,
            status=Order.Status.CONFIRMED)
        resp = self._transfer(src, dest, small)
        self.assertEqual(resp.status_code, 200, getattr(resp, "data", None))
        self._refresh(src); self._refresh(dest)
        self.assertEqual(src.applied_promotion_id, promo.id)
        self.assertIsNone(dest.applied_promotion_id)
        self.assertEqual(dest.promotion_discount, Decimal("5.00"))
        self.assertEqual(src.promotion_discount, Decimal("45.00"))
