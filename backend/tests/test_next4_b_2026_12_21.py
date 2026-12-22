"""Kepoli next4 Track B regressions (21 Dec 2026).

1. Voiding a COMPED line refunded it a second time (comp checks
   voided, void never checked comped; voiditem:/compitem: keys
   differ) and restocked served food. Transfer/merge also moved
   comped lines and counted them in loyalty pro-rata subtotals.
2. Merging two table sessions collided participant labels (both
   tables mint "Guest 1"); guest payloads match rounds to owners
   BY LABEL, so each phone could read the other guest's rounds.
3. A balance re-opened on a PAID session (void/comp refund or
   appended items after settling) was stranded: pay_session
   refused PAID, leave/clean closed over the money due.
4. pay_session idempotency replay compared only method + full-mode
   amount: a reused key with a different seat/item/equal pick or
   wallet customer silently returned the first payment. The check
   also ran unlocked, so a concurrent same-key tender 500d on the
   unique constraint instead of replaying.
5. Confirm/reject on an already-cancelled pending round: reject
   re-ran the non-idempotent loyalty clawback + restock; clean and
   force-close counted cancelled pending rounds as live.
6. COD daily quotas counted per lane only: lane-switching stacked
   the guest phone quota and the trusted customer quota.
"""
import itertools
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.core.cache import cache
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from django_tenants.utils import schema_context
from rest_framework.test import APIRequestFactory, force_authenticate

import _dbprobe
from menu import table_session_service as svc
from menu.models import Order

_DB = _dbprobe.db_available()
SCHEMA = "next4_b_21"
_phone = itertools.count(601270010)
_order_seq = itertools.count(1)


@pytest.mark.skipif(not _DB, reason="Postgres not available locally")
class Next4BPgTests(TransactionTestCase):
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
        tenant = Tenant(schema_name=SCHEMA, name="Next4B",
                        slug="next4-b-21", plan=cls._plan)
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
            username=f"n4b-w-{suf}", password="pw-test-12345",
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
                name="Next4B", slug="main", is_default=True, is_active=True)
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
            order_number=f"N4B-{next(_order_seq):05d}",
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

    def _staff_req(self, path, data):
        req = self.factory.post(path, data, format="json")
        req.tenant = self.tenant_row
        req.session = {}
        force_authenticate(req, user=self.waiter)
        return req

    # 1. void comped / transfer+merge comped ------------------------------
    @override_settings(WALLET_REAL_MONEY_ENABLED=False)
    def test_void_comped_item_no_second_refund(self):
        from accounts.models import WalletTransaction
        from menu.views import StaffVoidOrderItemView

        order = self._order(
            total="70.00", fulfillment_type=Order.FulfillmentType.TABLE,
            status=Order.Status.CONFIRMED, customer=self.customer,
            wallet_amount_paid=Decimal("70.00"),
            payment_status=Order.PaymentStatus.PAID,
            paid_at=timezone.now())
        self._item(order, subtotal="70.00")
        comped = self._item(order, subtotal="30.00", is_comped=True)
        req = self._staff_req(
            f"/api/staff/orders/{order.id}/items/{comped.id}/void/",
            {"reason": "mistake"})
        with schema_context(SCHEMA):
            resp = StaffVoidOrderItemView.as_view()(
                req, order_id=order.id, item_id=comped.id)
        self.assertEqual(resp.status_code, 409, getattr(resp, "data", None))
        self.assertEqual(resp.data["code"], "already_comped")
        self._refresh(comped)
        self._refresh(order)
        self.assertFalse(comped.is_voided)
        self.assertEqual(order.wallet_amount_paid, Decimal("70.00"))
        self.assertEqual(WalletTransaction.objects.filter(
            customer=self.customer,
            idempotency_key=f"voiditem:{SCHEMA}:{comped.id}").count(), 0)
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.wallet_balance, Decimal("500.00"))

    def test_transfer_and_merge_leave_comped_line(self):
        from menu.views import StaffMergeOrdersView, StaffTransferItemsView

        # Transfer: comped pick refused; live pick empties the source
        # (comped remainder does not keep it alive) and stays behind.
        src = self._order(
            total="50.00", fulfillment_type=Order.FulfillmentType.TABLE,
            status=Order.Status.CONFIRMED)
        dest = self._order(
            total="50.00", fulfillment_type=Order.FulfillmentType.TABLE,
            status=Order.Status.CONFIRMED)
        live = self._item(src, subtotal="50.00")
        comped = self._item(src, subtotal="30.00", is_comped=True)
        self._item(dest, subtotal="50.00")
        req = self._staff_req(
            f"/api/staff/orders/{src.id}/transfer/",
            {"item_ids": [comped.id], "dest_order_id": dest.id})
        with schema_context(SCHEMA):
            resp = StaffTransferItemsView.as_view()(req, src_order_id=src.id)
        self.assertEqual(resp.status_code, 409, getattr(resp, "data", None))
        req = self._staff_req(
            f"/api/staff/orders/{src.id}/transfer/",
            {"item_ids": [live.id], "dest_order_id": dest.id})
        with schema_context(SCHEMA):
            resp = StaffTransferItemsView.as_view()(req, src_order_id=src.id)
        self.assertEqual(resp.status_code, 200, getattr(resp, "data", None))
        self._refresh(src)
        self._refresh(dest)
        self._refresh(comped)
        self.assertEqual(src.status, Order.Status.CANCELLED)
        self.assertEqual(comped.order_id, src.id)
        self.assertEqual(dest.total, Decimal("100.00"))

        # Merge: comped line stays on the cancelled source.
        src2 = self._order(
            total="50.00", fulfillment_type=Order.FulfillmentType.TABLE,
            status=Order.Status.CONFIRMED)
        dest2 = self._order(
            total="50.00", fulfillment_type=Order.FulfillmentType.TABLE,
            status=Order.Status.CONFIRMED)
        self._item(src2, subtotal="50.00")
        comped2 = self._item(src2, subtotal="30.00", is_comped=True)
        self._item(dest2, subtotal="50.00")
        req = self._staff_req(
            f"/api/staff/orders/{dest2.id}/merge/",
            {"src_order_id": src2.id})
        with schema_context(SCHEMA):
            resp = StaffMergeOrdersView.as_view()(req, dest_order_id=dest2.id)
        self.assertEqual(resp.status_code, 200, getattr(resp, "data", None))
        self._refresh(dest2)
        self._refresh(comped2)
        self.assertEqual(comped2.order_id, src2.id)
        self.assertEqual(dest2.total, Decimal("100.00"))

    # 2. merge sessions label collision ------------------------------------
    def test_merge_sessions_relabels_colliding_guest(self):
        from menu.models import SessionParticipant

        table_a, sess_a = self._table_session("ta", "Table A")
        table_b, sess_b = self._table_session("tb", "Table B")
        rounds = {}
        parts = {}
        for key, table, sess in (("a", table_a, sess_a),
                                 ("b", table_b, sess_b)):
            order = self._order(
                total="50.00",
                fulfillment_type=Order.FulfillmentType.TABLE,
                table_label=table.label, table_slug=table.slug,
                session=sess,
                confirm_state=Order.ConfirmState.CONFIRMED,
                participant_label="Guest 1")
            self._item(order, subtotal="50.00")
            rounds[key] = order
            with schema_context(SCHEMA):
                parts[key] = SessionParticipant.objects.create(
                    session=sess, guest_label="Guest 1",
                    token_hash=svc.hash_participant_token(f"tok-{key}"))
        with schema_context(SCHEMA):
            svc.merge_sessions(sess_b, sess_a)
            parts["a"].refresh_from_db()
            parts["b"].refresh_from_db()
            rounds["a"].refresh_from_db()
            rounds["b"].refresh_from_db()
            payload_a = svc.guest_session_payload(sess_a, parts["a"])
            payload_b = svc.guest_session_payload(sess_a, parts["b"])
        self.assertNotEqual(parts["a"].guest_label, parts["b"].guest_label)
        self.assertEqual(rounds["a"].participant_label,
                         parts["a"].guest_label)
        self.assertEqual(rounds["b"].participant_label,
                         parts["b"].guest_label)
        self.assertEqual(
            [r["order_id"] for r in payload_a["rounds"]], [rounds["a"].id])
        self.assertEqual(
            [r["order_id"] for r in payload_b["rounds"]], [rounds["b"].id])

    # 3. PAID session re-opened balance ------------------------------------
    def test_paid_session_reopened_balance_collectable_not_cleanable(self):
        table, session = self._table_session()
        order = self._order(
            total="100.00", fulfillment_type=Order.FulfillmentType.TABLE,
            table_label=table.label, table_slug=table.slug,
            session=session, confirm_state=Order.ConfirmState.CONFIRMED)
        self._item(order, subtotal="100.00")
        with schema_context(SCHEMA):
            svc.pay_session(session, method="cash",
                            amount=Decimal("100.00"),
                            idempotency_key="n4b-paid-100")
            session.refresh_from_db()
            self.assertEqual(session.status, "paid")
            # Settled bill still refuses another tender.
            with self.assertRaises(svc.SessionError) as ctx:
                svc.pay_session(session, method="cash",
                                amount=Decimal("10.00"),
                                idempotency_key="n4b-paid-extra")
            self.assertEqual(ctx.exception.code, "already_paid")
            # Items appended after settling re-open a 30 balance.
            Order.objects.filter(pk=order.pk).update(
                total=Decimal("130.00"))
            for action in (svc.leave_table, svc.clean_table):
                with self.assertRaises(svc.SessionError) as ctx:
                    action(session)
                self.assertEqual(ctx.exception.code, "balance_due")
            session.refresh_from_db()
            self.assertEqual(session.status, "paid")
            svc.pay_session(session, method="cash",
                            amount=Decimal("30.00"),
                            idempotency_key="n4b-paid-30")
            session.refresh_from_db()
            self.assertEqual(session.status, "paid")
            self.assertEqual(svc.bill(session)["balance"], Decimal("0.00"))
            svc.clean_table(session, waiter_user_id=self.waiter.id)
            session.refresh_from_db()
            self.assertEqual(session.status, "closed")

    # 4. pay_session idempotency mismatch ----------------------------------
    def test_pay_session_idempotency_mismatch_lanes(self):
        from menu.models import SessionPayment

        table, session = self._table_session()
        order = self._order(
            total="100.00", fulfillment_type=Order.FulfillmentType.TABLE,
            table_label=table.label, table_slug=table.slug,
            session=session, confirm_state=Order.ConfirmState.CONFIRMED)
        item1 = self._item(order, subtotal="50.00", seat=1)
        item2 = self._item(order, subtotal="50.00", seat=2)
        with schema_context(SCHEMA):
            pay1, _ = svc.pay_session(
                session, method="cash", split_mode="seat",
                split_key="seat:1", idempotency_key="n4b-seat")
            replay, _ = svc.pay_session(
                session, method="cash", split_mode="seat",
                split_key="seat:1", idempotency_key="n4b-seat")
            self.assertEqual(replay.pk, pay1.pk)
            # Same key, different seat: mismatch, not silent success.
            with self.assertRaises(svc.SessionError) as ctx:
                svc.pay_session(
                    session, method="cash", split_mode="seat",
                    split_key="seat:2", idempotency_key="n4b-seat")
            self.assertEqual(ctx.exception.code, "idempotency_mismatch")
            # Item lane: different pick under the same key.
            svc.pay_session(
                session, method="cash", split_mode="item",
                item_ids=[item2.id], idempotency_key="n4b-item")
            with self.assertRaises(svc.SessionError) as ctx:
                svc.pay_session(
                    session, method="cash", split_mode="item",
                    item_ids=[item1.id], idempotency_key="n4b-item")
            self.assertEqual(ctx.exception.code, "idempotency_mismatch")
            self.assertEqual(SessionPayment.objects.count(), 2)

        # Equal lane: different share count under the same key.
        table2, session2 = self._table_session("t8", "Table 8")
        order2 = self._order(
            total="90.00", fulfillment_type=Order.FulfillmentType.TABLE,
            table_label=table2.label, table_slug=table2.slug,
            session=session2, confirm_state=Order.ConfirmState.CONFIRMED)
        self._item(order2, subtotal="90.00")
        with schema_context(SCHEMA):
            svc.pay_session(
                session2, method="cash", split_mode="equal", shares=3,
                idempotency_key="n4b-equal")
            with self.assertRaises(svc.SessionError) as ctx:
                svc.pay_session(
                    session2, method="cash", split_mode="equal", shares=2,
                    idempotency_key="n4b-equal")
            self.assertEqual(ctx.exception.code, "idempotency_mismatch")

        # Wallet lane: different customer under the same key must not
        # report success without a debit.
        table3, session3 = self._table_session("t9", "Table 9")
        order3 = self._order(
            total="40.00", fulfillment_type=Order.FulfillmentType.TABLE,
            table_label=table3.label, table_slug=table3.slug,
            session=session3, confirm_state=Order.ConfirmState.CONFIRMED,
            customer=self.customer)
        self._item(order3, subtotal="40.00")
        with schema_context(SCHEMA):
            svc.pay_session(
                session3, method="wallet", amount=Decimal("40.00"),
                customer_id=self.customer.id,
                tenant_id=self.tenant_row.id,
                idempotency_key="n4b-wallet")
            with self.assertRaises(svc.SessionError) as ctx:
                svc.pay_session(
                    session3, method="wallet", amount=Decimal("40.00"),
                    customer_id=self.customer.id + 999,
                    tenant_id=self.tenant_row.id,
                    idempotency_key="n4b-wallet")
            self.assertEqual(ctx.exception.code, "idempotency_mismatch")
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.wallet_balance, Decimal("460.00"))

    # 5. cancelled pending round -------------------------------------------
    def test_cancelled_pending_round_no_double_restore(self):
        from menu.models import Dish

        table, session = self._table_session()
        with schema_context(SCHEMA):
            dish = Dish.objects.create(
                category=self.category, name="Tagine", slug="tagine",
                price=Decimal("40.00"), is_published=True,
                is_available=True, stock_qty=3)
        pending = self._order(
            total="80.00", fulfillment_type=Order.FulfillmentType.TABLE,
            table_label=table.label, table_slug=table.slug,
            session=session, status=Order.Status.CANCELLED,
            confirm_state=Order.ConfirmState.PENDING_CONFIRM,
            customer=self.customer, points_earned=10,
            redeemed_loyalty_points=5)
        self._item(pending, subtotal="40.00", qty=2)
        with schema_context(SCHEMA):
            with self.assertRaises(svc.SessionError) as ctx:
                svc.reject_round(pending, waiter_user_id=self.waiter.id,
                                 tenant_id=self.tenant_row.id)
            self.assertEqual(ctx.exception.code, "round_terminal")
            with self.assertRaises(svc.SessionError) as ctx:
                svc.confirm_round(pending, waiter_user_id=self.waiter.id)
            self.assertEqual(ctx.exception.code, "round_terminal")
            # Force-close must not restore the cancelled round either.
            svc.force_close(session, manager_user_id=self.waiter.id,
                            reason="walkout", note="Left",
                            tenant_id=self.tenant_row.id)
            dish.refresh_from_db()
            session.refresh_from_db()
            self.assertEqual(session.status, "dirty")
            # Clean is not blocked by the cancelled pending round.
            svc.clean_table(session, waiter_user_id=self.waiter.id)
            session.refresh_from_db()
            self.assertEqual(session.status, "closed")
        self.assertEqual(dish.stock_qty, 3)
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.loyalty_points, 100)

    # 6. COD quota across lanes --------------------------------------------
    def test_cod_quota_counts_across_lanes(self):
        from menu.guest_cod import check_guest_cod, check_trusted_cod

        # Three trusted orders burn the guest phone quota (3/day).
        for _ in range(3):
            self._order(total="50.00", is_trusted_cod=True,
                        customer=self.customer)
        guest_profile = SimpleNamespace(
            guest_cod_max_total=Decimal("300.00"),
            guest_cod_max_orders_per_phone_per_day=3,
            guest_cod_max_orders_per_ip_per_hour=0,
            guest_cod_duplicate_window_minutes=0,
            guest_cod_no_show_block_threshold=3)
        with schema_context(SCHEMA):
            err = check_guest_cod(
                guest_profile, phone=self.customer.phone, ip=None,
                total=Decimal("50.00"), items=[])
        self.assertEqual(err["code"], "guest_cod_phone_rate_limited")

        # Decided contract (p1next-B): confirmation-lane orders do
        # NOT consume the trusted rate -- 3 trusted + 2 confirmation
        # is under the trusted cap of 5.
        for _ in range(2):
            self._order(total="50.00", is_confirmation_cod=True,
                        customer=self.customer)
        trusted_profile = SimpleNamespace(
            cod_max_total=Decimal("1000.00"),
            cod_max_orders_per_customer_per_day=5,
            guest_cod_no_show_block_threshold=3)
        with schema_context(SCHEMA):
            err = check_trusted_cod(
                trusted_profile, phone=self.customer.phone,
                customer_id=self.customer.id, total=Decimal("50.00"))
        self.assertIsNone(err)
