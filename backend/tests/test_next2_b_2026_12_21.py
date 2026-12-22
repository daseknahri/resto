"""Kepoli next2 Track B regressions (21 Dec 2026).

1. Promo use_count + flash redemption restored on EVERY cancel path
   (previously only waiter-reject), exactly once, floored at 0,
   merged-in promos included.
2. Wallet OrderPayment ledger nets to zero on cancel (previously
   only waiter-reject wrote the correction row).
3. Staff merge moves the source promotion discount + consumed ids
   onto the destination (previously discount silently dropped).
4. Restaurant-side cancellations do not burn guest/trusted COD
   daily quota; customer-side cancels still count.
5. Marketplace cancel commission-reversal failure rolls the cancel
   back (R13-G3 parity with direct/owner/refund paths).
"""
import itertools
import uuid
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.core.cache import cache
from django.test import TransactionTestCase
from django.utils import timezone
from django_tenants.utils import schema_context
from rest_framework.test import APIRequestFactory, force_authenticate

import _dbprobe
from menu.models import Order

_DB = _dbprobe.db_available()
SCHEMA = "next2_b_21"
_phone = itertools.count(601250010)
_order_seq = itertools.count(1)


@pytest.mark.skipif(not _DB, reason="Postgres not available locally")
class Next2BPgTests(TransactionTestCase):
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
        tenant = Tenant(schema_name=SCHEMA, name="Next2B",
                        slug="next2-b-21", plan=cls._plan)
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant
        cls.profile = Profile.objects.create(
            tenant=tenant, phone="+212600000000",
            is_menu_published=True, is_open=True,
            cod_enabled=True, cod_min_paid_orders=0,
            cod_max_total=Decimal("1000.00"),
            cod_max_orders_per_customer_per_day=10,
            guest_cod_enabled=True,
            guest_cod_max_total=Decimal("300.00"),
            guest_cod_no_show_block_threshold=3)

        from accounts.models import Customer, User

        suf = uuid.uuid4().hex[:8]
        cls.waiter = User.objects.create_user(
            username=f"n2b-w-{suf}", password="test-pass-123",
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
        from accounts.models import Customer, PlatformFlashSale
        from tenancy.models import Profile

        PlatformFlashSale.objects.filter(name__startswith="N2B").delete()
        Customer.objects.filter(pk=self.customer.pk).update(
            wallet_balance=Decimal("500.00"), loyalty_points=100,
            is_suspended=False)
        self.customer.refresh_from_db()
        Profile.objects.filter(pk=self.profile.pk).update(
            is_menu_published=True, is_open=True)
        self.profile.refresh_from_db()
        with schema_context(SCHEMA):
            from menu.models import (
                Branch, Category, Dish, GuestCodPhoneFlag, OrderItem,
                OrderPayment, Promotion, Rating, SessionParticipant,
                SessionPayment, Shift, SuperCategory, TableLink,
                TableSession,
            )

            for model in (Rating, SessionPayment, SessionParticipant,
                          OrderPayment, OrderItem, Order, TableSession,
                          TableLink, Promotion, Dish, Category,
                          SuperCategory, Shift, Branch, GuestCodPhoneFlag):
                model.objects.all().delete()
            self.branch = Branch.objects.create(
                name="Next2B", slug="main", is_default=True, is_active=True)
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
            order_number=f"N2B-{next(_order_seq):05d}",
            status=Order.Status.PENDING,
            fulfillment_type=Order.FulfillmentType.PICKUP,
            customer_name="Secret Name",
            customer_phone=self.customer.phone,
            total=Decimal(total), currency="MAD", branch=self.branch)
        defaults.update(kw)
        with schema_context(SCHEMA):
            return Order.objects.create(**defaults)

    def _promo(self, name="Promo", use_count=3, **kw):
        from menu.models import Promotion

        with schema_context(SCHEMA):
            return Promotion.objects.create(
                name=name, use_count=use_count, is_active=True, **kw)

    def _promo_count(self, promo):
        from menu.models import Promotion

        with schema_context(SCHEMA):
            return Promotion.objects.get(pk=promo.pk).use_count

    def _flash(self, redemption_count=5):
        from accounts.models import PlatformFlashSale

        now = timezone.now()
        return PlatformFlashSale.objects.create(
            name="N2B Flash", discount_value=Decimal("10.00"),
            active_from=now, active_until=now, is_active=True,
            max_redemptions=10, redemption_count=redemption_count)

    def _refresh(self, order):
        with schema_context(SCHEMA):
            order.refresh_from_db()
        return order

    # 1. restore helper ----------------------------------------------------
    def test_restore_promotion_duplicates_flash_floor_once(self):
        from accounts.models import PlatformFlashSale
        from menu.views import _restore_promotion_for_cancelled_order

        promo_a = self._promo("A", use_count=3)
        promo_b = self._promo("B", use_count=0)  # floor: never negative
        flash = self._flash(redemption_count=5)
        order = self._order(
            applied_promotion_id=promo_a.pk,
            merged_promotion_ids=[promo_a.pk, promo_b.pk],
            applied_flash_sale_id=flash.pk)
        with schema_context(SCHEMA):
            _restore_promotion_for_cancelled_order(order)
        self.assertEqual(self._promo_count(promo_a), 1)  # two uses back
        self.assertEqual(self._promo_count(promo_b), 0)  # floored
        self.assertEqual(
            PlatformFlashSale.objects.get(pk=flash.pk).redemption_count, 4)
        self._refresh(order)
        self.assertIsNone(order.applied_promotion_id)
        self.assertIsNone(order.applied_flash_sale_id)
        self.assertEqual(order.merged_promotion_ids, [])
        # Replay: ids cleared, nothing restores twice.
        with schema_context(SCHEMA):
            _restore_promotion_for_cancelled_order(order)
        self.assertEqual(self._promo_count(promo_a), 1)
        self.assertEqual(
            PlatformFlashSale.objects.get(pk=flash.pk).redemption_count, 4)

    def test_restore_legacy_name_only_untouched(self):
        from menu.views import _restore_promotion_for_cancelled_order

        promo = self._promo("Legacy", use_count=2)
        order = self._order(applied_promotion_name="Legacy")
        with schema_context(SCHEMA):
            _restore_promotion_for_cancelled_order(order)
        self.assertEqual(self._promo_count(promo), 2)

    # 2. refund-cancel path: promo + wallet ledger netting -----------------
    def test_refund_cancel_restores_promo_and_nets_wallet_ledger(self):
        from menu.models import OrderPayment
        from menu.views import refund_and_cancel_delivery_order

        promo = self._promo("RefundPromo", use_count=2)
        order = self._order(
            customer=self.customer,
            fulfillment_type=Order.FulfillmentType.DELIVERY,
            status=Order.Status.CONFIRMED,
            payment_status=Order.PaymentStatus.PAID,
            wallet_amount_paid=Decimal("30.00"),
            applied_promotion_id=promo.pk,
            promotion_discount=Decimal("10.00"))
        with schema_context(SCHEMA):
            OrderPayment.objects.create(
                order=order, amount=Decimal("30.00"),
                method=OrderPayment.Method.WALLET)
            OrderPayment.objects.create(
                order=order, amount=Decimal("50.00"),
                method=OrderPayment.Method.CASH)
            done = refund_and_cancel_delivery_order(
                order, tenant_id=self.tenant_row.id)
            rows = list(OrderPayment.objects.filter(order=order))
        self.assertTrue(done)
        self.assertEqual(self._promo_count(promo), 1)
        by_method = {}
        for row in rows:
            by_method[row.method] = (
                by_method.get(row.method, Decimal("0")) + row.amount)
        self.assertEqual(by_method[OrderPayment.Method.WALLET], Decimal("0"))
        self.assertEqual(by_method[OrderPayment.Method.CASH], Decimal("0"))
        # Replay is a no-op for promo + ledger.
        with schema_context(SCHEMA):
            refund_and_cancel_delivery_order(
                self._refresh(order), tenant_id=self.tenant_row.id)
            rows2 = list(OrderPayment.objects.filter(order=order))
        self.assertEqual(self._promo_count(promo), 1)
        self.assertEqual(len(rows2), len(rows))

    # 3. merge moves promotion ---------------------------------------------
    def test_merge_moves_promotion_discount_and_ids(self):
        from menu.models import OrderItem
        from menu.views import (
            StaffMergeOrdersView, _restore_promotion_for_cancelled_order)

        promo = self._promo("TablePromo", use_count=2)
        src = self._order(
            total="90.00", fulfillment_type=Order.FulfillmentType.TABLE,
            status=Order.Status.CONFIRMED,
            promotion_discount=Decimal("10.00"),
            applied_promotion_id=promo.pk,
            applied_promotion_name="TablePromo")
        dest = self._order(
            total="90.00", fulfillment_type=Order.FulfillmentType.TABLE,
            status=Order.Status.CONFIRMED,
            promotion_discount=Decimal("10.00"),
            applied_promotion_id=promo.pk,
            applied_promotion_name="TablePromo")
        with schema_context(SCHEMA):
            for order in (src, dest):
                OrderItem.objects.create(
                    order=order, dish_slug="tagine", dish_name="Tagine",
                    unit_price=Decimal("100.00"), qty=1,
                    subtotal=Decimal("100.00"), station="kitchen")
        req = self.factory.post(
            f"/api/staff/orders/{dest.id}/merge/",
            {"src_order_id": src.id}, format="json")
        req.tenant = self.tenant_row
        req.session = {}
        force_authenticate(req, user=self.waiter)
        with schema_context(SCHEMA):
            resp = StaffMergeOrdersView.as_view()(req, dest_order_id=dest.id)
        self.assertEqual(resp.status_code, 200, getattr(resp, "data", None))
        self._refresh(src)
        self._refresh(dest)
        self.assertEqual(src.status, Order.Status.CANCELLED)
        self.assertEqual(src.promotion_discount, Decimal("0"))
        self.assertIsNone(src.applied_promotion_id)
        # Combined bill = sum of the two bills: 200 food - 20 promo.
        self.assertEqual(dest.promotion_discount, Decimal("20.00"))
        self.assertEqual(dest.total, Decimal("180.00"))
        self.assertEqual(dest.applied_promotion_id, promo.pk)
        self.assertEqual(dest.merged_promotion_ids, [promo.pk])
        # Later cancel of dest restores BOTH consumed uses.
        with schema_context(SCHEMA):
            _restore_promotion_for_cancelled_order(dest)
        self.assertEqual(self._promo_count(promo), 0)

    # 4. COD quota ----------------------------------------------------------
    def test_cod_quota_ignores_restaurant_cancels_counts_customer(self):
        from menu.guest_cod import check_guest_cod, check_trusted_cod

        phone = self.customer.phone
        digits = phone[-9:]
        # Restaurant-cancelled confirmation order: quota untouched.
        self._order(
            is_confirmation_cod=True, customer_phone_digits=digits,
            status=Order.Status.CANCELLED,
            cancel_reason=Order.CancelReason.OUT_OF_STOCK)
        profile = SimpleNamespace(
            guest_cod_no_show_block_threshold=3,
            guest_cod_max_total=Decimal("300.00"),
            guest_cod_max_orders_per_phone_per_day=1,
            guest_cod_max_orders_per_ip_per_hour=0,
            guest_cod_duplicate_window_minutes=0,
            cod_max_total=Decimal("1000.00"),
            cod_max_orders_per_customer_per_day=1)
        with schema_context(SCHEMA):
            err = check_guest_cod(
                profile, phone=phone, ip=None,
                total=Decimal("50.00"), items=[])
        self.assertIsNone(err)
        # Customer-cancelled one burns the single slot.
        self._order(
            is_confirmation_cod=True, customer_phone_digits=digits,
            status=Order.Status.CANCELLED,
            cancel_reason=Order.CancelReason.CUSTOMER_REQUEST)
        with schema_context(SCHEMA):
            err = check_guest_cod(
                profile, phone=phone, ip=None,
                total=Decimal("50.00"), items=[])
        self.assertEqual(err["code"], "guest_cod_phone_rate_limited")
        # Trusted lane: same rule.
        self._order(
            is_trusted_cod=True, customer=self.customer,
            status=Order.Status.CANCELLED,
            cancel_reason=Order.CancelReason.TOO_BUSY)
        with schema_context(SCHEMA):
            err = check_trusted_cod(
                profile, phone=phone, customer_id=self.customer.pk,
                total=Decimal("50.00"))
        self.assertIsNone(err)
        self._order(
            is_trusted_cod=True, customer=self.customer,
            status=Order.Status.CANCELLED,
            cancel_reason=Order.CancelReason.CUSTOMER_REQUEST)
        with schema_context(SCHEMA):
            err = check_trusted_cod(
                profile, phone=phone, customer_id=self.customer.pk,
                total=Decimal("50.00"))
        self.assertEqual(err["code"], "trusted_cod_rate_limited")

    # 5. marketplace cancel commission failure rolls back -------------------
    def test_marketplace_cancel_commission_failure_rolls_back(self):
        from accounts.views import MarketplaceOrderCancelView

        promo = self._promo("MktPromo", use_count=2)
        order = self._order(
            customer=self.customer, status=Order.Status.PENDING,
            applied_promotion_id=promo.pk)
        req = self.factory.post(
            f"/api/marketplace/order/{order.order_number}/cancel/",
            {"restaurant": self.tenant_row.slug}, format="json")
        req.session = {}
        force_authenticate(req, user=self.customer)
        with patch(
                "accounts.wallet_service.reverse_marketplace_commission",
                side_effect=RuntimeError("reversal down")):
            resp = MarketplaceOrderCancelView.as_view()(
                req, order_number=order.order_number)
        self.assertEqual(resp.status_code, 500)
        self._refresh(order)
        self.assertEqual(order.status, Order.Status.PENDING)
        self.assertEqual(order.applied_promotion_id, promo.pk)
        self.assertEqual(self._promo_count(promo), 2)
        # Healthy reversal: cancel lands and promo slot returns.
        resp = MarketplaceOrderCancelView.as_view()(
            req, order_number=order.order_number)
        self.assertEqual(resp.status_code, 200, getattr(resp, "data", None))
        self._refresh(order)
        self.assertEqual(order.status, Order.Status.CANCELLED)
        self.assertEqual(self._promo_count(promo), 1)
