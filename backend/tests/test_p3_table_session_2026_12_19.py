"""P3 POS table sessions (19 Dec 2026).

Units (no DB): lifecycle transitions, participant token hashing, collected
math, model defaults. PG (skipif no Postgres, pattern from
test_r10_table_floor_pg): full sitting -- auto-open, unsigned round pending
waiter confirms every guest round (signed too), rounds accumulate,
split seat/item/equal, cash + wallet pay, ask-bill -> paid -> dirty ->
clean -> empty, walkout force-close, merge/move, caps, idempotent pay.
Phone base 601200010 reserved for this file.
"""
import itertools
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.core.cache import cache
from django.test import SimpleTestCase, TransactionTestCase
from django.utils import timezone
from django_tenants.utils import schema_context
from rest_framework.test import APIRequestFactory, force_authenticate

import _dbprobe
from menu import table_session_service as svc
from menu.models import Order, TableSession

_DB_AVAILABLE = _dbprobe.db_available()
SCHEMA = "p3_table_session"
_phone_seq = itertools.count(601200010)


class LifecycleUnitTests(SimpleTestCase):
    def test_happy_path_transitions(self):
        path = ["open", "dining", "billing", "paid", "dirty", "closed"]
        for a, b in zip(path, path[1:]):
            self.assertTrue(svc.can_transition(a, b), f"{a}->{b}")

    def test_illegal_transitions(self):
        self.assertFalse(svc.can_transition("closed", "dining"))
        self.assertFalse(svc.can_transition("dirty", "dining"))
        self.assertFalse(svc.can_transition("paid", "billing"))
        self.assertFalse(svc.can_transition("merged", "open"))

    def test_defaults(self):
        self.assertEqual(TableSession().status, "open")
        self.assertEqual(Order().confirm_state, "none")
        self.assertIn("dirty", TableSession.LIVE_STATUSES)
        self.assertNotIn("closed", TableSession.LIVE_STATUSES)

    def test_participant_token_is_hashed(self):
        h = svc.hash_participant_token("raw-token")
        self.assertEqual(len(h), 64)
        self.assertNotIn("raw-token", h)

    def test_round_collected_mixed_ledger_and_wallet(self):
        order = SimpleNamespace(
            wallet_amount_paid=Decimal("30.00"),
            payments=SimpleNamespace(all=lambda: [
                SimpleNamespace(method="cash", amount=Decimal("20.00")),
                SimpleNamespace(method="wallet", amount=Decimal("10.00")),
            ]),
        )
        # ledger 30 + wallet not in ledger (30-10=20) = 50, no double count
        self.assertEqual(svc.round_collected(order), Decimal("50.00"))


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class TableSessionPgTests(TransactionTestCase):
    def _fixture_teardown(self):
        pass

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from django.db import connection
        from tenancy.models import Plan, Tenant

        with connection.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
        Tenant.objects.filter(schema_name=SCHEMA).delete()
        cls._plan = Plan.objects.create(name="P3 plan", code="p3-table-session")
        tenant = Tenant(schema_name=SCHEMA, name="P3 Tenant",
                        slug="p3-table-session", plan=cls._plan)
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant
        from accounts.models import Customer, User

        suffix = uuid.uuid4().hex[:8]
        cls.owner = User.objects.create_user(
            username=f"p3-owner-{suffix}", password="x",
            role=User.Roles.TENANT_OWNER, tenant=tenant)
        cls.waiter = User.objects.create_user(
            username=f"p3-waiter-{suffix}", password="x",
            role=User.Roles.TENANT_STAFF, tenant=tenant,
            perm_manage_orders=True)
        cls.customer = Customer.objects.create(
            phone="+212" + str(next(_phone_seq)), phone_verified=True,
            name="Signed Guest", wallet_balance=Decimal("500.00"))

    @classmethod
    def tearDownClass(cls):
        try:
            from django.db import connection
            from tenancy.models import Plan

            with connection.cursor() as cur:
                cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
            cls.tenant_row.delete()
            Plan.objects.filter(code="p3-table-session").delete()
        finally:
            super().tearDownClass()

    def setUp(self):
        super().setUp()
        cache.clear()
        self.factory = APIRequestFactory()
        with schema_context(SCHEMA):
            from menu.models import (
                Branch, Order, OrderItem, OrderPayment, SessionPayment,
                SessionParticipant, Shift, TableLink, TableSession,
            )

            SessionPayment.objects.all().delete()
            SessionParticipant.objects.all().delete()
            OrderPayment.objects.all().delete()
            OrderItem.objects.all().delete()
            Order.objects.all().delete()
            TableSession.objects.all().delete()
            TableLink.objects.all().delete()
            Shift.objects.all().delete()
            Branch.objects.all().delete()
            self.branch = Branch.objects.create(
                name="P3", slug="main", is_default=True, is_active=True)
            Shift.objects.create(user_id=self.waiter.id, user_name="Waiter",
                                 clock_in=timezone.now())

    # helpers -------------------------------------------------------------
    def _table(self, slug="t7"):
        from menu.models import TableLink

        with schema_context(SCHEMA):
            return TableLink.objects.create(label="Table 7", slug=slug)

    def _round(self, table, total, *, customer=None, items=(), number=None):
        from menu.models import OrderItem

        with schema_context(SCHEMA):
            order = Order.objects.create(
                order_number=number or f"P3-{uuid.uuid4().hex[:8]}",
                status=Order.Status.PENDING,
                fulfillment_type=Order.FulfillmentType.TABLE,
                table_label=table.label, table_slug=table.slug,
                customer=customer, total=Decimal(total), currency="MAD",
                branch=self.branch,
            )
            for name, subtotal, seat in items:
                OrderItem.objects.create(
                    order=order, dish_slug=name.lower(), dish_name=name,
                    unit_price=Decimal(subtotal), qty=1,
                    subtotal=Decimal(subtotal), seat=seat, station="kitchen")
            return order

    def _call(self, view, method, url, body, user, **kwargs):
        req = getattr(self.factory, method)(url, body or {}, format="json")
        force_authenticate(req, user=user)
        req.tenant = self.tenant_row
        with schema_context(SCHEMA):
            return view.as_view()(req, **kwargs)

    # tests ---------------------------------------------------------------
    def test_full_sitting_unsigned_signed_split_pay_clean(self):
        from menu.models import TableLink

        table = self._table()
        with schema_context(SCHEMA):
            # Unsigned QR round auto-opens, waits for waiter, no personal data.
            r1 = self._round(table, "80.00",
                             items=[("Tacos", "50.00", 1), ("Tea", "30.00", 2)])
            session = svc.attach_round(r1, participant_token="guest-phone-1")
            r1.refresh_from_db(); session.refresh_from_db()
            self.assertEqual(session.status, "dining")
            self.assertEqual(r1.confirm_state, "pending_confirm")
            self.assertEqual(r1.round_number, 1)
            self.assertEqual(r1.participant_label, "Guest 1")
            self.assertIsNone(r1.customer_id)
            self.assertEqual(
                TableLink.objects.get(pk=table.pk).status, "occupied")

            svc.confirm_round(r1, waiter_user_id=self.waiter.id)
            r1.refresh_from_db(); session.refresh_from_db()
            self.assertEqual(r1.confirm_state, "confirmed")
            self.assertIsNotNone(session.waiter_verified_at)

            # Signed round also waits for the waiter (19 Dec 2026 ruling:
            # confirm every round always), then accumulates on the bill.
            r2 = self._round(table, "40.00", customer=self.customer,
                             items=[("Coffee", "40.00", 1)])
            svc.attach_round(r2)
            r2.refresh_from_db()
            self.assertEqual(r2.confirm_state, "pending_confirm")
            svc.confirm_round(r2, waiter_user_id=1)
            r2.refresh_from_db()
            self.assertEqual(r2.confirm_state, "confirmed")
            self.assertEqual(r2.round_number, 2)
            b = svc.bill(session)
            self.assertEqual((b["total"], b["balance"]),
                             (Decimal("120.00"), Decimal("120.00")))

            # Split previews: seat / equal / item.
            seats = svc.split_preview(session, "seat")["seats"]
            self.assertEqual(sum(Decimal(s["amount"]) for s in seats),
                             Decimal("120.00"))
            equal = svc.split_preview(session, "equal", shares=3)["shares"]
            self.assertEqual([s["amount"] for s in equal],
                             ["40.00", "40.00", "40.00"])
            tea = r1.items.get(dish_name="Tea")
            item = svc.split_preview(session, "item", item_ids=[tea.id])
            self.assertEqual(item["amount"], "30.00")

            # Signed pays own item by wallet; repeat is refused (paid lock).
            svc.pay_session(session, method="wallet", split_mode="item",
                            item_ids=[tea.id], customer_id=self.customer.id,
                            tenant_id=self.tenant_row.id,
                            idempotency_key="p3-pay-1")
            with self.assertRaises(svc.SessionError) as ctx:
                svc.pay_session(session, method="cash", split_mode="item",
                                item_ids=[tea.id])
            self.assertEqual(ctx.exception.code, "item_already_paid")
            # Idempotent replay of the wallet pay does not double-debit.
            svc.pay_session(session, method="wallet", split_mode="item",
                            item_ids=[tea.id], customer_id=self.customer.id,
                            tenant_id=self.tenant_row.id,
                            idempotency_key="p3-pay-1")
            self.customer.refresh_from_db()
            self.assertEqual(self.customer.wallet_balance, Decimal("470.00"))

            # Ask bill, settle the rest cash via waiter -> PAID.
            svc.ask_bill(session)
            svc.pay_session(session, method="cash",
                            recorded_by_user_id=self.waiter.id)
            session.refresh_from_db()
            self.assertEqual(session.status, "paid")
            self.assertEqual(svc.bill(session)["balance"], Decimal("0.00"))
            # Allocation fed the round ledgers (Z-report source).
            r1.refresh_from_db(); r2.refresh_from_db()
            self.assertEqual(r1.payment_status, "paid")
            self.assertEqual(r2.payment_status, "paid")

            # Leave -> dirty -> clean -> empty; QR starts a fresh session.
            svc.leave_table(session)
            svc.clean_table(session, waiter_user_id=self.waiter.id)
            session.refresh_from_db()
            self.assertEqual(session.status, "closed")
            self.assertEqual(TableLink.objects.get(pk=table.pk).status, "open")
            fresh, created = svc.open_session(table, opened_via="qr_scan")
            self.assertTrue(created)
            self.assertNotEqual(fresh.pk, session.pk)

    def test_clean_blocked_by_balance_and_walkout(self):
        table = self._table("t8")
        with schema_context(SCHEMA):
            r = self._round(table, "60.00")
            session = svc.attach_round(r, participant_token="g")
            svc.confirm_round(r, waiter_user_id=self.waiter.id)
            with self.assertRaises(svc.SessionError) as ctx:
                svc.clean_table(session, waiter_user_id=self.waiter.id)
            self.assertEqual(ctx.exception.code, "balance_due")
            svc.force_close(session, manager_user_id=self.owner.id,
                            reason="walkout", note="Left without paying")
            session.refresh_from_db()
            self.assertEqual(session.status, "dirty")
            self.assertEqual(session.close_reason, "walkout")
            svc.clean_table(session, waiter_user_id=self.waiter.id)
            session.refresh_from_db()
            self.assertEqual(session.status, "closed")

    def test_merge_move_and_caps(self):
        t1, t2, t3 = self._table("t1"), self._table("t2"), self._table("t3")
        with schema_context(SCHEMA):
            s1 = svc.attach_round(self._round(t1, "50.00"),
                                  participant_token="a")
            s2 = svc.attach_round(self._round(t2, "30.00"),
                                  participant_token="b")
            merged = svc.merge_sessions(s2, s1)
            # Pending-confirm rounds are not billable yet (19 Dec harden):
            merged_bill = svc.bill(merged)
            self.assertEqual(merged_bill["total"], Decimal("0.00"))
            self.assertEqual(merged_bill["pending_total"], Decimal("80.00"))
            s2.refresh_from_db()
            self.assertEqual(s2.status, "merged")
            svc.move_session(merged, t3)
            merged.refresh_from_db()
            self.assertEqual(merged.table_id, t3.pk)
            # Balance cap: a round that pushes unpaid over the cap is refused.
            big = self._round(t3, "2000.00")
            with self.assertRaises(svc.SessionError) as ctx:
                svc.attach_round(big, participant_token="c")
            self.assertEqual(ctx.exception.code, "balance_cap")

    def test_staff_api_floor_open_confirm_pay_clean(self):
        from menu.table_session_views import (
            StaffRoundConfirmView, StaffTableSessionActionView,
            StaffTableSessionFloorView, StaffTableSessionOpenView,
            StaffTableSessionPayView,
        )

        table = self._table("t9")
        resp = self._call(StaffTableSessionOpenView, "post",
                          f"/api/staff/tables/{table.pk}/session/open/",
                          {"covers": 2}, self.waiter, table_id=table.pk)
        self.assertEqual(resp.status_code, 201)
        session_id = resp.data["id"]
        with schema_context(SCHEMA):
            r = self._round(table, "45.00")
            svc.attach_round(r, participant_token="guest-x")
        resp = self._call(StaffRoundConfirmView, "post",
                          f"/api/staff/orders/{r.pk}/confirm-round/",
                          {}, self.waiter, order_id=r.pk)
        self.assertEqual(resp.data["confirm_state"], "confirmed")
        resp = self._call(StaffTableSessionFloorView, "get",
                          "/api/staff/table-sessions/", {}, self.waiter)
        row = next(x for x in resp.data if x["slug"] == "t9")
        self.assertEqual(row["floor_state"], "dining")
        self.assertEqual(row["session"]["bill"]["balance"], "45.00")
        resp = self._call(StaffTableSessionPayView, "post",
                          f"/api/staff/table-sessions/{session_id}/pay/",
                          {"method": "cash"}, self.waiter,
                          session_id=session_id)
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(resp.data["status"], "paid")
        resp = self._call(StaffTableSessionActionView, "post",
                          f"/api/staff/table-sessions/{session_id}/clean/",
                          {}, self.waiter, session_id=session_id, action="clean")
        self.assertEqual(resp.data["status"], "closed")
