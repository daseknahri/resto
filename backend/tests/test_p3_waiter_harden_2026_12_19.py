"""P3 waiter harden 19 Dec: split stability, pending bill, walkout bypass,
merge audit, guest QR privacy, staff wallet, validation. Phone 601210010."""
import itertools, uuid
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

_DB = _dbprobe.db_available(); SCHEMA = "p3_waiter_harden"
_phone = itertools.count(601210010)

@pytest.mark.skipif(not _DB, reason="Postgres not available locally")
class WaiterHardenPgTests(TransactionTestCase):
    def _fixture_teardown(self): pass
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from django.db import connection
        from tenancy.models import Plan, Tenant
        with connection.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
        Tenant.objects.filter(schema_name=SCHEMA).delete()
        cls._plan = Plan.objects.create(name="P3W plan", code="p3-waiter-harden")
        tenant = Tenant(schema_name=SCHEMA, name="P3W", slug="p3-waiter-harden", plan=cls._plan)
        tenant.auto_create_schema = False; tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant
        from accounts.models import Customer, User
        suf = uuid.uuid4().hex[:8]
        cls.owner = User.objects.create_user(username=f"p3w-o-{suf}", password="x-pass-12345", role=User.Roles.TENANT_OWNER, tenant=tenant)
        cls.waiter = User.objects.create_user(username=f"p3w-w-{suf}", password="x-pass-12345", role=User.Roles.TENANT_STAFF, tenant=tenant, perm_manage_orders=True, perm_void=True)
        cls.customer = Customer.objects.create(phone="+212"+str(next(_phone)), phone_verified=True, name="Signed", wallet_balance=Decimal("5000.00"))
    @classmethod
    def tearDownClass(cls):
        try:
            from django.db import connection
            from tenancy.models import Plan
            with connection.cursor() as cur:
                cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
            cls.tenant_row.delete(); Plan.objects.filter(code="p3-waiter-harden").delete()
        finally: super().tearDownClass()
    def setUp(self):
        super().setUp(); cache.clear(); self.factory = APIRequestFactory()
        with schema_context(SCHEMA):
            from menu.models import (Branch, OrderItem, OrderPayment, SessionParticipant, SessionPayment, Shift, TableLink, TableSession)
            for m in (SessionPayment, SessionParticipant, OrderPayment, OrderItem, Order, TableSession, TableLink, Shift, Branch):
                m.objects.all().delete()
            self.branch = Branch.objects.create(name="P3W", slug="main", is_default=True, is_active=True)
            Shift.objects.create(user_id=self.waiter.id, user_name="Waiter", clock_in=timezone.now())
    def _table(self, slug="t7", label="Table 7"):
        from menu.models import TableLink
        with schema_context(SCHEMA):
            return TableLink.objects.create(label=label, slug=slug)
    def _round(self, table, total, *, customer=None, items=()):
        from menu.models import OrderItem
        with schema_context(SCHEMA):
            o = Order.objects.create(order_number=f"P3W-{uuid.uuid4().hex[:8]}", status=Order.Status.PENDING,
                fulfillment_type=Order.FulfillmentType.TABLE, table_label=table.label, table_slug=table.slug,
                customer=customer, total=Decimal(total), currency="MAD", branch=self.branch)
            for name, sub, seat in items:
                OrderItem.objects.create(order=o, dish_slug=name.lower(), dish_name=name, unit_price=Decimal(sub), qty=1, subtotal=Decimal(sub), seat=seat, station="kitchen")
            return o
    def _seated(self, total="90.00", items=(("A","50.00",1),("B","40.00",2))):
        table = self._table()
        with schema_context(SCHEMA):
            r = self._round(table, total, items=items)
            session = svc.attach_round(r, staff_created=True)
            return table, r, session

    def test_equal_and_seat_split_amounts_do_not_shrink(self):
        _, _, session = self._seated()
        with schema_context(SCHEMA):
            svc.pay_session(session, method="cash", split_mode="equal", shares=3, split_key="equal:1/3", idempotency_key="eq1")
            preview = svc.split_preview(session, "equal", shares=3)
            self.assertEqual([s["amount"] for s in preview["shares"]], ["30.00","30.00","30.00"])
            svc.pay_session(session, method="cash", split_mode="equal", shares=3, split_key="equal:2/3", idempotency_key="eq2")
            svc.pay_session(session, method="cash", split_mode="equal", shares=3, split_key="equal:3/3", idempotency_key="eq3")
            session.refresh_from_db(); self.assertEqual(session.status, "paid")
        # seat: 50/50, second seat must stay 50 after first pays
        self.setUp(); _, _, session = self._seated("100.00", (("A","50.00",1),("B","50.00",2)))
        with schema_context(SCHEMA):
            svc.pay_session(session, method="cash", split_mode="seat", split_key="seat:1", idempotency_key="seat1")
            seats = svc.split_preview(session, "seat")["seats"]
            self.assertEqual(seats[1]["amount"], "50.00")

    def test_item_split_dedup_and_promo_scale(self):
        _, r, session = self._seated("90.00", (("A","50.00",1),("B","50.00",2)))
        with schema_context(SCHEMA):
            item = r.items.first()
            preview = svc.split_preview(session, "item", item_ids=[item.id])
            self.assertEqual(preview["amount"], "45.00")  # promo-scaled
            # Integration2 reconciliation (19 Dec): duplicate item ids are
            # refused fail-closed (c292 duplicate_item), not deduped.
            with self.assertRaises(svc.SessionError) as cm:
                svc.split_preview(session, "item", item_ids=[item.id, item.id])
            self.assertEqual(cm.exception.code, "duplicate_item")
            with self.assertRaises(svc.SessionError):
                svc.split_preview(session, "equal", shares="x")
            with self.assertRaises(svc.SessionError):
                svc.split_preview(session, "item", item_ids="nope")

    def test_pending_round_not_billed_and_blocks_pay(self):
        table = self._table()
        with schema_context(SCHEMA):
            r = self._round(table, "80.00", items=(("A","80.00",1),))
            session = svc.attach_round(r, participant_token="tok-pending-1")
            b = svc.bill(session)
            self.assertEqual((str(b["total"]), str(b["pending_total"])), ("0.00","80.00"))
            with self.assertRaises(svc.SessionError) as cm:
                svc.pay_session(session, method="cash", amount=Decimal("80.00"))
            self.assertEqual(cm.exception.code, "round_pending_confirm")
            svc.confirm_round(r, waiter_user_id=self.waiter.id)
            svc.pay_session(session, method="cash", idempotency_key="pend-pay")
            session.refresh_from_db(); self.assertEqual(session.status, "paid")

    def test_leave_clean_cannot_bypass_walkout(self):
        _, _, session = self._seated()
        with schema_context(SCHEMA):
            with self.assertRaises(svc.SessionError):
                svc.leave_table(session)
            svc.force_close(session, manager_user_id=self.waiter.id, reason="walkout", note="left unpaid")
            session.refresh_from_db(); self.assertEqual(session.status, "dirty")
            svc.clean_table(session, waiter_user_id=self.waiter.id)
            session.refresh_from_db(); self.assertEqual(session.status, "closed")

    def test_merge_reparents_payments_and_participants(self):
        _, _, src = self._seated("100.00", (("A","50.00",1),("B","50.00",2)))
        with schema_context(SCHEMA):
            svc.pay_session(src, method="cash", split_mode="seat", split_key="seat:1", idempotency_key="mg1")
            t2 = self._table("t8", "Table 8")
            r2 = self._round(t2, "20.00", items=(("C","20.00",1),))
            dst = svc.attach_round(r2, staff_created=True)
            merged = svc.merge_sessions(src, dst)
            seats = svc.split_preview(merged, "seat")["seats"]
            # next5-B: merged seat 1 owes 70 gross (50 src + 20 dst)
            # with 50 already collected -- paid_amount/remaining carry
            # that truth; no seat reads fully paid while money is due,
            # and remainings sum to the live 70 balance.
            by_seat = {s["seat"]: s for s in seats}
            self.assertEqual(by_seat[1]["paid_amount"], "50.00")
            self.assertEqual(by_seat[1]["remaining"], "20.00")
            self.assertFalse(by_seat[1]["paid"])
            self.assertEqual(by_seat[2]["remaining"], "50.00")
            self.assertEqual(
                sum(Decimal(s["remaining"]) for s in seats),
                Decimal("70.00"))
            self.assertEqual(merged.payments.count(), 1)

    def test_billing_reopens_and_signed_cap_exempt(self):
        _, _, session = self._seated()
        with schema_context(SCHEMA):
            svc.ask_bill(session); session.refresh_from_db()
            self.assertEqual(session.status, "billing")
            table = session.table
            r = self._round(table, "1500.00", customer=self.customer, items=(("Feast","1500.00",1),))
            svc.attach_round(r)  # signed: no snack cap, reopens billing
            session.refresh_from_db(); self.assertEqual(session.status, "dining")

    def test_guest_get_no_auto_open_and_staff_wallet_refused(self):
        from menu.table_session_views import GuestTableSessionView, StaffTableSessionPayView
        table = self._table()
        with schema_context(SCHEMA):
            from menu.models import TableSession
            req = self.factory.get("/api/table-session/t7/"); req.tenant = self.tenant_row
            resp = GuestTableSessionView.as_view()(req, table_slug="t7")
            self.assertEqual(resp.data["floor_state"], "empty")
            self.assertEqual(TableSession.objects.count(), 0)
        # staff wallet refusal on a real session
        self.setUp(); _, _, session = self._seated()
        with schema_context(SCHEMA):
            req = self.factory.post("/pay/", {"method":"wallet","customer_id":self.customer.id}, format="json")
            force_authenticate(req, user=self.waiter); req.tenant = self.tenant_row
            resp = StaffTableSessionPayView.as_view()(req, session_id=session.id)
            self.assertEqual(resp.status_code, 403)
            self.assertEqual(resp.data["code"], "wallet_self_pay_only")
            req = self.factory.post("/pay/", {"method":"cash","amount":"NaN"}, format="json")
            force_authenticate(req, user=self.waiter); req.tenant = self.tenant_row
            resp = StaffTableSessionPayView.as_view()(req, session_id=session.id)
            self.assertEqual(resp.status_code, 400)
