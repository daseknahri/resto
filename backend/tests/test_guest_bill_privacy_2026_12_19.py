"""Guest bill privacy (19 Dec 2026): slug is not a capability.

Slug alone yields table label + floor state only. Participant proof
(header token or signed guest on THIS session) yields a redacted
payload: own seat/items + table total/balance + own share -- never
other seats' items, participant labels, payments or recorded-by
names. Ask-bill/pay-wallet require participant proof and fail with
the identical not_found shape as a wrong slug (no oracle). Tokens
are session-bound and die on clean/close. Phone 601220010.
"""
import itertools
import json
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
from menu.models import Order

_DB = _dbprobe.db_available()
SCHEMA = "guest_privacy_19"
_phone = itertools.count(601220010)


@pytest.mark.skipif(not _DB, reason="Postgres not available locally")
class GuestBillPrivacyPgTests(TransactionTestCase):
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
        cls._plan = Plan.objects.create(name="GP plan", code="guest-privacy-19")
        tenant = Tenant(schema_name=SCHEMA, name="GP", slug="guest-privacy-19",
                        plan=cls._plan)
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant
        from accounts.models import Customer, User

        suf = uuid.uuid4().hex[:8]
        cls.waiter = User.objects.create_user(
            username=f"gp-w-{suf}", password="x", role=User.Roles.TENANT_STAFF,
            tenant=tenant, perm_manage_orders=True, perm_void=True)
        cls.customer = Customer.objects.create(
            phone="+212" + str(next(_phone)), phone_verified=True,
            name="Signed", wallet_balance=Decimal("5000.00"))
        cls.outsider = Customer.objects.create(
            phone="+212" + str(next(_phone)), phone_verified=True,
            name="Outsider", wallet_balance=Decimal("5000.00"))

    @classmethod
    def tearDownClass(cls):
        try:
            from django.db import connection

            from tenancy.models import Plan

            with connection.cursor() as cur:
                cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
            cls.tenant_row.delete()
            Plan.objects.filter(code="guest-privacy-19").delete()
        finally:
            super().tearDownClass()

    def setUp(self):
        super().setUp()
        cache.clear()
        self.factory = APIRequestFactory()
        with schema_context(SCHEMA):
            from menu.models import (
                Branch, OrderItem, OrderPayment, SessionParticipant,
                SessionPayment, Shift, TableLink, TableSession,
            )

            for m in (SessionPayment, SessionParticipant, OrderPayment,
                      OrderItem, Order, TableSession, TableLink, Shift, Branch):
                m.objects.all().delete()
            self.branch = Branch.objects.create(
                name="GP", slug="main", is_default=True, is_active=True)
            Shift.objects.create(user_id=self.waiter.id, user_name="Waiter",
                                 clock_in=timezone.now())

    # ---------------------------------------------------------- helpers
    def _table(self, slug="t7", label="Table 7"):
        from menu.models import TableLink

        with schema_context(SCHEMA):
            return TableLink.objects.create(label=label, slug=slug)

    def _round(self, table, total, *, customer=None, items=()):
        from menu.models import OrderItem

        with schema_context(SCHEMA):
            o = Order.objects.create(
                order_number=f"GP-{uuid.uuid4().hex[:8]}",
                status=Order.Status.PENDING,
                fulfillment_type=Order.FulfillmentType.TABLE,
                table_label=table.label, table_slug=table.slug,
                customer=customer, total=Decimal(total), currency="MAD",
                branch=self.branch)
            for name, sub, seat in items:
                OrderItem.objects.create(
                    order=o, dish_slug=name.lower(), dish_name=name,
                    unit_price=Decimal(sub), qty=1, subtotal=Decimal(sub),
                    seat=seat, station="kitchen")
            return o

    def _seated_two_guests(self):
        """A (seat 1, token-a, 50) + B (seat 2, token-b, 40), confirmed."""
        table = self._table()
        with schema_context(SCHEMA):
            ra = self._round(table, "50.00", items=(("TagineA", "50.00", 1),))
            session = svc.attach_round(ra, participant_token="token-a")
            svc.confirm_round(ra, waiter_user_id=self.waiter.id)
            rb = self._round(table, "40.00", items=(("SoupB", "40.00", 2),))
            svc.attach_round(rb, participant_token="token-b")
            svc.confirm_round(rb, waiter_user_id=self.waiter.id)
            parts = {p.guest_label: p for p in session.participants.all()}
            a = svc.find_participant(session, token="token-a")
            b = svc.find_participant(session, token="token-b")
            a.seat = 1
            a.save(update_fields=["seat"])
            b.seat = 2
            b.save(update_fields=["seat"])
            session.refresh_from_db()
            return table, session, a, b

    def _get(self, slug, token=None, customer=None, query=""):
        from menu.table_session_views import GuestTableSessionView

        kw = {}
        if token:
            kw["HTTP_X_PARTICIPANT_TOKEN"] = token
        req = self.factory.get(f"/api/table-session/{slug}/{query}", **kw)
        req.tenant = self.tenant_row
        if customer is not None:
            force_authenticate(req, user=customer)
        with schema_context(SCHEMA):
            return GuestTableSessionView.as_view()(req, table_slug=slug)

    def _action(self, slug, action, token=None, customer=None, data=None):
        from menu.table_session_views import GuestTableSessionActionView

        kw = {}
        if token:
            kw["HTTP_X_PARTICIPANT_TOKEN"] = token
        req = self.factory.post(
            f"/api/table-session/{slug}/{action}/", data or {},
            format="json", **kw)
        req.tenant = self.tenant_row
        if customer is not None:
            force_authenticate(req, user=customer)
        with schema_context(SCHEMA):
            return GuestTableSessionActionView.as_view()(
                req, table_slug=slug, action=action)

    # ------------------------------------------------------------ tests
    def test_slug_only_get_is_label_and_state_only(self):
        self._seated_two_guests()
        resp = self._get("t7")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["table_label"], "Table 7")
        self.assertEqual(resp.data["floor_state"], "dining")
        for key in ("bill", "rounds", "payments", "participants", "own"):
            self.assertNotIn(key, resp.data)
        body = json.dumps(resp.data)
        self.assertNotIn("TagineA", body)
        self.assertNotIn("SoupB", body)
        self.assertNotIn("90", body)
        # Wrong token and token-in-URL are slug-only too (header only).
        self.assertNotIn("bill", self._get("t7", token="wrong").data)
        self.assertNotIn(
            "bill", self._get("t7", query="?token=token-a").data)

    def test_participant_sees_own_seat_only(self):
        self._seated_two_guests()
        resp = self._get("t7", token="token-a")
        self.assertEqual(resp.status_code, 200)
        body = json.dumps(resp.data)
        self.assertIn("TagineA", body)
        self.assertNotIn("SoupB", body)
        self.assertNotIn("payments", resp.data)
        self.assertNotIn("participants", resp.data)
        self.assertEqual(resp.data["bill"]["total"], "90.00")
        self.assertEqual(resp.data["bill"]["balance"], "90.00")
        self.assertEqual(resp.data["bill"]["own_share"], "50.00")
        self.assertEqual(resp.data["own"]["seat"], 1)
        # B symmetrically cannot read A's seat detail.
        resp_b = self._get("t7", token="token-b")
        self.assertNotIn("TagineA", json.dumps(resp_b.data))
        self.assertEqual(resp_b.data["bill"]["own_share"], "40.00")

    def test_ask_bill_requires_participant_no_oracle(self):
        _table, session, _a, _b = self._seated_two_guests()
        wrong_slug = self._action("nope", "ask-bill", token="token-a")
        slug_only = self._action("t7", "ask-bill")
        wrong_token = self._action("t7", "ask-bill", token="wrong")
        for resp in (wrong_slug, slug_only, wrong_token):
            self.assertEqual(resp.status_code, 404)
            self.assertEqual(resp.data,
                             {"detail": "Table not found.", "code": "not_found"})
        with schema_context(SCHEMA):
            session.refresh_from_db()
            self.assertEqual(session.status, "dining")  # unchanged
        ok = self._action("t7", "ask-bill", token="token-a")
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.data["status"], "billing")
        self.assertNotIn("SoupB", json.dumps(ok.data))
        self.assertNotIn("payments", ok.data)

    def test_pay_wallet_participant_and_signed_only(self):
        table, session, _a, _b = self._seated_two_guests()
        # Signed outsider with slug only: identical not_found, no debit.
        resp = self._action("t7", "pay-wallet", customer=self.outsider,
                            data={"amount": "10.00"})
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(resp.data["code"], "not_found")
        # Unsigned participant: proved table membership, must sign in.
        resp = self._action("t7", "pay-wallet", token="token-a",
                            data={"amount": "10.00"})
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.data["code"], "sign_in_required")
        # Signed guest on the session pays own share; redacted reply.
        with schema_context(SCHEMA):
            r = self._round(table, "10.00", customer=self.customer,
                            items=(("TeaC", "10.00", 1),))
            svc.attach_round(r)  # signed: still waiter-confirmed (19 Dec)
            svc.confirm_round(r, waiter_user_id=1)
        resp = self._action("t7", "pay-wallet", customer=self.customer,
                            data={"amount": "10.00",
                                  "idempotency_key": "gp-pay-1"})
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertIn("payment_id", resp.data)
        self.assertNotIn("payments", resp.data)
        self.assertNotIn("SoupB", json.dumps(resp.data))
        self.assertEqual(resp.data["bill"]["balance"], "90.00")

    def test_cross_table_and_dead_session_token_rejected(self):
        _table, session, _a, _b = self._seated_two_guests()
        other = self._table(slug="t8", label="Table 8")
        with schema_context(SCHEMA):
            r = self._round(other, "20.00", items=(("OtherDish", "20.00", 1),))
            svc.attach_round(r, staff_created=True)
        # Token A means nothing at table 8.
        resp = self._get("t8", token="token-a")
        self.assertNotIn("bill", resp.data)
        self.assertEqual(
            self._action("t8", "ask-bill", token="token-a").status_code, 404)
        # Settle + clean session 1; a new session at t7 must not
        # honour the dead session's token.
        with schema_context(SCHEMA):
            svc.pay_session(session, method="cash",
                            idempotency_key="gp-settle")
            session.refresh_from_db()
            svc.leave_table(session)
            svc.clean_table(session, waiter_user_id=self.waiter.id)
            table = session.table
            r2 = self._round(table, "30.00", items=(("NewDish", "30.00", 1),))
            svc.attach_round(r2, staff_created=True)
        resp = self._get("t7", token="token-a")
        self.assertNotIn("bill", resp.data)
        self.assertNotIn("NewDish", json.dumps(resp.data))
        self.assertEqual(
            self._action("t7", "ask-bill", token="token-a").status_code, 404)

    def test_pending_round_excluded_from_guest_bill(self):
        table, session, _a, _b = self._seated_two_guests()
        with schema_context(SCHEMA):
            r = self._round(table, "25.00", items=(("PendingA", "25.00", 1),))
            svc.attach_round(r, participant_token="token-a")  # pending
        resp = self._get("t7", token="token-a")
        self.assertEqual(resp.data["bill"]["total"], "90.00")
        self.assertEqual(resp.data["bill"]["own_pending_total"], "25.00")
        self.assertEqual(resp.data["bill"]["own_share"], "50.00")


class GuestThrottleTests(SimpleTestCase):
    def test_action_throttle_scope_and_key(self):
        from django.conf import settings

        from menu.throttles import GuestTableSessionActionThrottle

        rates = settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]
        self.assertIn("guest_table_session_action", rates)
        throttle = GuestTableSessionActionThrottle()
        request = SimpleNamespace(
            META={"REMOTE_ADDR": "203.0.113.9"}, headers={})
        view = SimpleNamespace(kwargs={"table_slug": "t7"})
        key = throttle.get_cache_key(request, view)
        self.assertIn("t7", key)
        self.assertIn("203.0.113.9", key)
