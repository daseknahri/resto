"""Harden24 Track B (23 Dec 2026): POS/table/split/waiter/guest.

Proven gaps on uiux23 50296168:
- Merge/move leave the vacated table DIRTY with no live session, and
  open_session only refused a live paid/dirty session -- so the next
  seating (or a guest QR round) silently re-seated a dirty table.
- Equal split pay with an explicit split_key that was already paid
  (or stale, from a different share count) fell back to the next
  unpaid share and charged it instead of refusing: a double-tap on
  share 1/2 collected share 2/2 from the same guest.
- force_close on an already-DIRTY session was a silent no-op
  (_transition same-status drops fields): a paid sitting whose
  balance re-opened after leave could not be recorded as walkout,
  and clean refused the paid-reason balance -- money stranded.
- Merging rounds into a BILLING destination kept the presented
  bill open with new food on it (attach_round reopens billing;
  merge did not).
- Z-summary covers double-counted merged sittings (destination
  covers already include the source's; the merged source row was
  summed again).
"""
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

_DB_AVAILABLE = _dbprobe.db_available()
SCHEMA = "harden24_b"


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class Harden24BPgTests(TransactionTestCase):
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
        cls._plan = Plan.objects.create(name="H24B plan", code="harden24-b")
        tenant = Tenant(schema_name=SCHEMA, name="H24B Tenant",
                        slug="harden24-b", plan=cls._plan)
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant
        from accounts.models import User

        suffix = uuid.uuid4().hex[:8]
        cls.owner = User.objects.create_user(
            username=f"h24b-owner-{suffix}", password="x",
            role=User.Roles.TENANT_OWNER, tenant=tenant)
        cls.waiter = User.objects.create_user(
            username=f"h24b-waiter-{suffix}", password="x",
            role=User.Roles.TENANT_STAFF, tenant=tenant,
            perm_manage_orders=True)

    @classmethod
    def tearDownClass(cls):
        try:
            from django.db import connection
            from tenancy.models import Plan

            with connection.cursor() as cur:
                cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
            cls.tenant_row.delete()
            Plan.objects.filter(code="harden24-b").delete()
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
                name="H24B", slug="main", is_default=True, is_active=True)
            Shift.objects.create(user_id=self.waiter.id, user_name="Waiter",
                                 clock_in=timezone.now())

    def _table(self, slug, label=None):
        from menu.models import TableLink

        with schema_context(SCHEMA):
            return TableLink.objects.create(
                label=label or slug.upper(), slug=slug)

    def _round(self, table, total, items=()):
        from menu.models import Order, OrderItem

        with schema_context(SCHEMA):
            order = Order.objects.create(
                order_number=f"H24B-{uuid.uuid4().hex[:8]}",
                status=Order.Status.PENDING,
                fulfillment_type=Order.FulfillmentType.TABLE,
                table_label=table.label, table_slug=table.slug,
                total=Decimal(total), currency="MAD", branch=self.branch,
            )
            for name, subtotal, seat in items:
                OrderItem.objects.create(
                    order=order, dish_slug=name.lower(), dish_name=name,
                    unit_price=Decimal(subtotal), qty=1,
                    subtotal=Decimal(subtotal), seat=seat, station="kitchen")
            return order

    def _seated(self, table, total="60.00", covers=2):
        with schema_context(SCHEMA):
            session, _ = svc.open_session(
                table, covers=covers, opened_by_user_id=self.waiter.id)
            rnd = self._round(table, total)
            svc.attach_round(rnd, staff_created=True)
            session.refresh_from_db()
            return session

    def test_dirty_table_without_live_session_cannot_reseat(self):
        from menu.models import TableLink

        t1, t2, t3 = self._table("d1"), self._table("d2"), self._table("d3")
        with schema_context(SCHEMA):
            s1 = self._seated(t1)
            s2 = self._seated(t2)
            svc.merge_sessions(s2, s1)
            self.assertEqual(
                TableLink.objects.get(pk=t2.pk).status, "dirty")
            # Vacated-by-merge table: no live session, still dirty.
            with self.assertRaises(svc.SessionError) as ctx:
                svc.open_session(t2, opened_by_user_id=self.waiter.id)
            self.assertEqual(ctx.exception.code, "table_not_clean")
            # Guest QR round must not auto-open it either.
            with self.assertRaises(svc.SessionError) as ctx:
                svc.attach_round(self._round(t2, "10.00"),
                                 participant_token="phone-x")
            self.assertEqual(ctx.exception.code, "table_not_clean")
            # Waiter marks it cleaned/open (table status door), then
            # seating works again.
            TableLink.objects.filter(pk=t2.pk).update(status="open")
            fresh, created = svc.open_session(
                t2, opened_by_user_id=self.waiter.id)
            self.assertTrue(created)
            # Move vacates t1 dirty the same way.
            svc.move_session(s1, t3)
            self.assertEqual(
                TableLink.objects.get(pk=t1.pk).status, "dirty")
            with self.assertRaises(svc.SessionError) as ctx:
                svc.open_session(t1, opened_by_user_id=self.waiter.id)
            self.assertEqual(ctx.exception.code, "table_not_clean")

    def test_equal_split_explicit_paid_or_stale_key_refuses(self):
        table = self._table("e1")
        with schema_context(SCHEMA):
            session = self._seated(table, "90.00")
            svc.pay_session(session, method="cash", split_mode="equal",
                            shares=3, split_key="equal:1/3",
                            idempotency_key="h24b-eq1")
            self.assertEqual(svc.bill(session)["balance"],
                             Decimal("60.00"))
            # Double-tap on the paid share (new idempotency key) must
            # refuse, not silently collect share 2/3 from this guest.
            with self.assertRaises(svc.SessionError) as ctx:
                svc.pay_session(session, method="cash", split_mode="equal",
                                shares=3, split_key="equal:1/3",
                                idempotency_key="h24b-eq1b")
            self.assertEqual(ctx.exception.code, "share_already_paid")
            # Stale key from a different share count refuses too.
            with self.assertRaises(svc.SessionError) as ctx:
                svc.pay_session(session, method="cash", split_mode="equal",
                                shares=3, split_key="equal:1/2",
                                idempotency_key="h24b-eq-stale")
            self.assertEqual(ctx.exception.code, "share_not_found")
            self.assertEqual(svc.bill(session)["balance"],
                             Decimal("60.00"))
            # No key still takes the next unpaid share (main Pay tap).
            svc.pay_session(session, method="cash", split_mode="equal",
                            shares=3, split_key="",
                            idempotency_key="h24b-eq2")
            self.assertEqual(svc.bill(session)["balance"],
                             Decimal("30.00"))

    def test_force_close_dirty_session_records_walkout_escape(self):
        table = self._table("f1")
        with schema_context(SCHEMA):
            session = self._seated(table, "50.00")
            svc.pay_session(session, method="cash",
                            idempotency_key="h24b-f1")
            svc.leave_table(session)
            session.refresh_from_db()
            self.assertEqual(
                (session.status, session.close_reason), ("dirty", "paid"))
            # Balance re-opens after leave (appended/void-refunded
            # round): clean refuses, dirty is not payable -- manager
            # force-close is the only honest exit and must record it.
            extra = self._round(table, "20.00")
            from menu.models import Order

            Order.objects.filter(pk=extra.pk).update(
                session_id=session.pk, round_number=2,
                confirm_state=Order.ConfirmState.CONFIRMED)
            with self.assertRaises(svc.SessionError) as ctx:
                svc.clean_table(session, waiter_user_id=self.waiter.id)
            self.assertEqual(ctx.exception.code, "balance_due")
            svc.force_close(session, manager_user_id=self.owner.id,
                            reason="walkout", note="Balance re-opened, gone")
            session.refresh_from_db()
            self.assertEqual(session.status, "dirty")
            self.assertEqual(session.close_reason, "walkout")
            svc.clean_table(session, waiter_user_id=self.waiter.id)
            session.refresh_from_db()
            self.assertEqual(session.status, "closed")

    def test_force_close_settled_dirty_keeps_paid_reason(self):
        table = self._table("f2")
        with schema_context(SCHEMA):
            session = self._seated(table, "50.00")
            svc.pay_session(session, method="cash",
                            idempotency_key="h24b-f2")
            svc.leave_table(session)
            # Settled sitting: a manager tap must not rewrite it as
            # walkout shrinkage in the Z-report.
            svc.force_close(session, manager_user_id=self.owner.id,
                            reason="walkout", note="Tapped by mistake")
            session.refresh_from_db()
            self.assertEqual(session.close_reason, "paid")

    def test_merge_into_billing_reopens_the_check(self):
        t1, t2 = self._table("m1"), self._table("m2")
        with schema_context(SCHEMA):
            dst = self._seated(t1, "40.00")
            src = self._seated(t2, "30.00")
            svc.ask_bill(dst)
            dst.refresh_from_db()
            self.assertEqual(dst.status, "billing")
            self.assertIsNotNone(dst.bill_requested_at)
            merged = svc.merge_sessions(src, dst)
            merged.refresh_from_db()
            # New food landed on a presented bill: reopen like a new
            # round after ask-bill does.
            self.assertEqual(merged.status, "dining")
            self.assertIsNone(merged.bill_requested_at)
            self.assertEqual(svc.bill(merged)["balance"],
                             Decimal("70.00"))

    def test_z_summary_covers_not_double_counted_after_merge(self):
        from menu.table_session_views import StaffTableSessionZSummaryView

        t1, t2 = self._table("z1"), self._table("z2")
        with schema_context(SCHEMA):
            s1 = self._seated(t1, "40.00", covers=2)
            s2 = self._seated(t2, "30.00", covers=3)
            svc.merge_sessions(s2, s1)
        req = self.factory.get("/api/staff/table-sessions/z-summary/")
        force_authenticate(req, user=self.owner)
        req.tenant = self.tenant_row
        with schema_context(SCHEMA):
            resp = StaffTableSessionZSummaryView.as_view()(req)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["covers"], 5)
