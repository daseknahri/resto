"""Kepoli next3 Track B regressions (21 Dec 2026).

1. Manager force-close bulk-cancelled pending table rounds with NO
   restoration (wallet paid at placement lost, promo/flash slot
   burned, loyalty + stock stranded); it now routes each pending
   round through reject_round.
2. Table bill() read collected GROSS of void/comp wallet refunds
   (the one collected reader R10-08 netting missed), so a session
   could flip PAID short by the refunded amount.
3. Staff merge / full transfer dropped the source tip (combined
   bill != sum of bills, waiter lost the tip).
4. A promo/flash cap-hit strip mid-checkout could place a COD
   order above the lane cap the guards approved on the discounted
   total; both checkouts re-check the cap on the stripped total
   via guest_cod.cod_cap_error (single source with the guards).
"""
import itertools
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.core.cache import cache
from django.test import SimpleTestCase, TransactionTestCase, override_settings
from django.utils import timezone
from django_tenants.utils import schema_context
from rest_framework.test import APIRequestFactory, force_authenticate

import _dbprobe
from menu import table_session_service as svc
from menu.models import Order

_DB = _dbprobe.db_available()
SCHEMA = "next3_b_21"
_phone = itertools.count(601260010)
_order_seq = itertools.count(1)


class CodCapErrorUnitTests(SimpleTestCase):
    def test_guest_and_trusted_caps(self):
        from menu.guest_cod import cod_cap_error

        profile = SimpleNamespace(
            guest_cod_max_total=Decimal("300.00"),
            cod_max_total=Decimal("1000.00"))
        self.assertIsNone(cod_cap_error(
            profile, lane="guest", total=Decimal("300.00")))
        err = cod_cap_error(profile, lane="guest", total=Decimal("320.00"))
        self.assertEqual(err["code"], "guest_cod_cap_exceeded")
        self.assertEqual(err["cap"], "300.00")
        self.assertIsNone(cod_cap_error(
            profile, lane="trusted", total=Decimal("1000.00")))
        err = cod_cap_error(
            profile, lane="trusted", total=Decimal("1000.01"))
        self.assertEqual(err["code"], "trusted_cod_cap_exceeded")

    def test_cap_off_and_defaults(self):
        from menu.guest_cod import cod_cap_error

        off = SimpleNamespace(
            guest_cod_max_total=Decimal("0"), cod_max_total=Decimal("0"))
        self.assertIsNone(cod_cap_error(
            off, lane="guest", total=Decimal("9999.00")))
        self.assertIsNone(cod_cap_error(
            off, lane="trusted", total=Decimal("9999.00")))
        # Missing fields fall back to the flagged defaults (300/1000);
        # explicit guest None keeps the legacy cap-off semantics.
        bare = SimpleNamespace()
        self.assertEqual(cod_cap_error(
            bare, lane="guest", total=Decimal("301.00"))["code"],
            "guest_cod_cap_exceeded")
        self.assertEqual(cod_cap_error(
            bare, lane="trusted", total=Decimal("1001.00"))["code"],
            "trusted_cod_cap_exceeded")
        none_guest = SimpleNamespace(guest_cod_max_total=None)
        self.assertIsNone(cod_cap_error(
            none_guest, lane="guest", total=Decimal("9999.00")))


@pytest.mark.skipif(not _DB, reason="Postgres not available locally")
class Next3BPgTests(TransactionTestCase):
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
        tenant = Tenant(schema_name=SCHEMA, name="Next3B",
                        slug="next3-b-21", plan=cls._plan)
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
            username=f"n3b-w-{suf}", password="pw-test-12345",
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

        WalletTransaction.objects.filter(
            customer=self.customer).delete()
        Customer.objects.filter(pk=self.customer.pk).update(
            wallet_balance=Decimal("500.00"), loyalty_points=100,
            is_suspended=False)
        self.customer.refresh_from_db()
        Profile.objects.filter(pk=self.profile.pk).update(
            is_menu_published=True, is_open=True)
        self.profile.refresh_from_db()
        with schema_context(SCHEMA):
            from menu.models import (
                Branch, Category, Dish, OrderItem, OrderPayment,
                Promotion, Rating, SessionParticipant, SessionPayment,
                Shift, SuperCategory, TableLink, TableSession,
            )

            for model in (Rating, SessionPayment, SessionParticipant,
                          OrderPayment, OrderItem, Order, TableSession,
                          TableLink, Promotion, Dish, Category,
                          SuperCategory, Shift, Branch):
                model.objects.all().delete()
            self.branch = Branch.objects.create(
                name="Next3B", slug="main", is_default=True, is_active=True)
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
            order_number=f"N3B-{next(_order_seq):05d}",
            status=Order.Status.PENDING,
            fulfillment_type=Order.FulfillmentType.PICKUP,
            customer_name="Signed",
            customer_phone=self.customer.phone,
            total=Decimal(total), currency="MAD", branch=self.branch)
        defaults.update(kw)
        with schema_context(SCHEMA):
            return Order.objects.create(**defaults)

    def _item(self, order, subtotal="80.00", qty=1, slug="tagine"):
        from menu.models import OrderItem

        with schema_context(SCHEMA):
            return OrderItem.objects.create(
                order=order, dish_slug=slug, dish_name="Tagine",
                unit_price=Decimal(subtotal), qty=qty,
                subtotal=Decimal(subtotal) * qty, station="kitchen")

    def _table_session(self, slug="t7", label="Table 7"):
        from menu.models import TableLink, TableSession

        with schema_context(SCHEMA):
            table = TableLink.objects.create(label=label, slug=slug)
            session = TableSession.objects.create(
                table=table, status=TableSession.Status.DINING,
                opened_via="qr_round")
            return table, session

    def _refresh(self, obj):
        with schema_context(SCHEMA):
            obj.refresh_from_db()
        return obj

    # 1. force-close restores pending rounds ------------------------------
    @override_settings(WALLET_REAL_MONEY_ENABLED=False)
    def test_force_close_pending_round_restores_everything(self):
        from accounts.models import Customer, WalletTransaction
        from menu.models import Dish, Promotion

        Customer.objects.filter(pk=self.customer.pk).update(
            wallet_balance=Decimal("20.00"), loyalty_points=100)
        table, session = self._table_session()
        with schema_context(SCHEMA):
            dish = Dish.objects.create(
                category=self.category, name="Tagine", slug="tagine",
                price=Decimal("40.00"), is_published=True,
                is_available=True, stock_qty=3)
            promo = Promotion.objects.create(name="Ten off", use_count=2)
            pending = Order.objects.create(
                order_number=f"N3B-{next(_order_seq):05d}",
                status=Order.Status.PENDING,
                fulfillment_type=Order.FulfillmentType.TABLE,
                table_label=table.label, table_slug=table.slug,
                session=session,
                confirm_state=Order.ConfirmState.PENDING_CONFIRM,
                customer=self.customer, total=Decimal("80.00"),
                wallet_amount_paid=Decimal("80.00"),
                payment_status=Order.PaymentStatus.PAID,
                paid_at=timezone.now(), points_earned=10,
                redeemed_loyalty_points=5,
                applied_promotion_id=promo.id,
                applied_promotion_name=promo.name, branch=self.branch)
            self._item(pending, subtotal="40.00", qty=2)
            svc.force_close(
                session, manager_user_id=self.waiter.id,
                reason="walkout", note="Left without paying",
                tenant_id=self.tenant_row.id)
            pending.refresh_from_db()
            promo.refresh_from_db()
            dish.refresh_from_db()
            session.refresh_from_db()
        self.assertEqual(session.status, "dirty")
        self.assertEqual(session.close_reason, "walkout")
        self.assertEqual(pending.status, Order.Status.CANCELLED)
        self.assertEqual(
            pending.confirm_state, Order.ConfirmState.REJECTED)
        self.assertEqual(pending.payment_status, Order.PaymentStatus.UNPAID)
        self.assertEqual(pending.wallet_amount_paid, Decimal("0.00"))
        self.assertIsNone(pending.applied_promotion_id)
        self.assertEqual(promo.use_count, 1)  # slot given back
        self.assertEqual(dish.stock_qty, 5)  # 3 + 2 returned
        self.customer.refresh_from_db()
        # Wallet money returned even while real money is OFF (REFUND
        # exemption), exactly the amount held -- nothing minted.
        self.assertEqual(self.customer.wallet_balance, Decimal("100.00"))
        self.assertEqual(self.customer.loyalty_points, 95)
        self.assertEqual(WalletTransaction.objects.filter(
            customer=self.customer, type=WalletTransaction.Type.REFUND,
            idempotency_key=f"cancelrefund:{SCHEMA}:{pending.id}").count(), 1)

    # 2. bill nets void/comp refunds ---------------------------------------
    def test_bill_nets_void_refund_no_short_paid_flip(self):
        from accounts.models import WalletTransaction
        from menu.models import OrderPayment

        table, session = self._table_session()
        rounds = []
        for _ in range(2):
            order = self._order(
                total="100.00",
                fulfillment_type=Order.FulfillmentType.TABLE,
                table_label=table.label, table_slug=table.slug,
                session=session,
                confirm_state=Order.ConfirmState.CONFIRMED,
                customer=self.customer)
            self._item(order, subtotal="100.00")
            rounds.append(order)
        with schema_context(SCHEMA):
            # Session wallet-pay 150 allocated oldest-first.
            svc.pay_session(
                session, method="wallet", amount=Decimal("150.00"),
                customer_id=self.customer.id,
                tenant_id=self.tenant_row.id,
                idempotency_key="n3b-pay-150")
            first = rounds[0]
            first.refresh_from_db()
            self.assertEqual(first.wallet_amount_paid, Decimal("100.00"))
            # Void a 30 item on the fully-paid first round: total
            # 100 -> 70, 30 refunded to the wallet, counter 100 -> 70,
            # WALLET ledger row stays 100 (never reversed).
            item = first.items.first()
            Order.objects.filter(pk=first.pk).update(
                total=Decimal("70.00"),
                wallet_amount_paid=Decimal("70.00"))
            WalletTransaction.objects.create(
                customer=self.customer, type=WalletTransaction.Type.REFUND,
                amount=Decimal("30.00"), balance_after=Decimal("380.00"),
                reference=first.order_number,
                idempotency_key=f"voiditem:{SCHEMA}:{item.id}",
                tenant_id=self.tenant_row.id)
            b = svc.bill(session)
        # True collected 120 of 170: balance 50, not the gross 20.
        self.assertEqual(b["total"], Decimal("170.00"))
        self.assertEqual(b["paid"], Decimal("120.00"))
        self.assertEqual(b["balance"], Decimal("50.00"))
        self.assertEqual(
            b["collected_by_round"][first.pk], Decimal("70.00"))
        # Paying the gross-read 20 must NOT settle the session.
        with schema_context(SCHEMA):
            svc.pay_session(
                session, method="cash", amount=Decimal("20.00"),
                idempotency_key="n3b-pay-20")
            session.refresh_from_db()
            self.assertNotEqual(session.status, "paid")
            svc.pay_session(
                session, method="cash", amount=Decimal("30.00"),
                idempotency_key="n3b-pay-30")
            session.refresh_from_db()
            self.assertEqual(session.status, "paid")
            # Ledger sanity: wallet rows still sum to the 150 tender.
            wallet_rows = OrderPayment.objects.filter(
                method=OrderPayment.Method.WALLET)
            self.assertEqual(
                sum((r.amount for r in wallet_rows), Decimal("0")),
                Decimal("150.00"))

    def test_bill_other_tenant_refund_never_nets(self):
        from accounts.models import WalletTransaction

        table, session = self._table_session()
        order = self._order(
            total="100.00",
            fulfillment_type=Order.FulfillmentType.TABLE,
            table_label=table.label, table_slug=table.slug,
            session=session,
            confirm_state=Order.ConfirmState.CONFIRMED,
            customer=self.customer,
            wallet_amount_paid=Decimal("70.00"))
        self._item(order, subtotal="100.00")
        with schema_context(SCHEMA):
            from menu.models import OrderPayment

            OrderPayment.objects.create(
                order=order, amount=Decimal("100.00"),
                method=OrderPayment.Method.WALLET)
            # Same order_number, ANOTHER tenant's schema prefix.
            WalletTransaction.objects.create(
                customer=self.customer, type=WalletTransaction.Type.REFUND,
                amount=Decimal("30.00"), balance_after=Decimal("0.00"),
                reference=order.order_number,
                idempotency_key="voiditem:other_tenant:999",
                tenant_id=999999)
            b = svc.bill(session)
        self.assertEqual(b["paid"], Decimal("100.00"))

    # 3. merge / transfer tip ----------------------------------------------
    def test_merge_moves_tip_sum_of_bills(self):
        from menu.views import StaffMergeOrdersView

        src = self._order(
            total="95.00", fulfillment_type=Order.FulfillmentType.TABLE,
            status=Order.Status.CONFIRMED, tip_amount=Decimal("5.00"))
        dest = self._order(
            total="97.00", fulfillment_type=Order.FulfillmentType.TABLE,
            status=Order.Status.CONFIRMED, tip_amount=Decimal("7.00"))
        self._item(src, subtotal="90.00")
        self._item(dest, subtotal="90.00")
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
        self.assertEqual(src.tip_amount, Decimal("0.00"))
        self.assertEqual(dest.tip_amount, Decimal("12.00"))
        # 180 food + 12 tip = sum of the two bills (95 + 97).
        self.assertEqual(dest.total, Decimal("192.00"))

    def test_full_transfer_moves_tip_partial_keeps_it(self):
        from menu.views import StaffTransferItemsView

        src = self._order(
            total="95.00", fulfillment_type=Order.FulfillmentType.TABLE,
            status=Order.Status.CONFIRMED, tip_amount=Decimal("5.00"))
        dest = self._order(
            total="90.00", fulfillment_type=Order.FulfillmentType.TABLE,
            status=Order.Status.CONFIRMED)
        item = self._item(src, subtotal="90.00")
        self._item(dest, subtotal="90.00")
        req = self.factory.post(
            f"/api/staff/orders/{src.id}/transfer/",
            {"item_ids": [item.id], "dest_order_id": dest.id},
            format="json")
        req.tenant = self.tenant_row
        req.session = {}
        force_authenticate(req, user=self.waiter)
        with schema_context(SCHEMA):
            resp = StaffTransferItemsView.as_view()(req, src_order_id=src.id)
        self.assertEqual(resp.status_code, 200, getattr(resp, "data", None))
        self._refresh(src)
        self._refresh(dest)
        self.assertEqual(src.status, Order.Status.CANCELLED)
        self.assertEqual(src.tip_amount, Decimal("0.00"))
        self.assertEqual(dest.tip_amount, Decimal("5.00"))
        self.assertEqual(dest.total, Decimal("185.00"))
