"""Confirm centre v1 (29 Dec 2026): attempt history, snooze,
queue ordering/header, new-customer flag, metrics truth, decision
hooks on the existing confirm/cancel/bulk paths, P1 gate, roles.

Real-DB TransactionTestCase (tenant schema created/dropped like
test_r10_owner_clock_in_gate_pg.py) + pure snooze/gating units.
Wallet flags untouched; confirming moves no money.
"""
import itertools
import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from django.core.cache import cache
from django.test import SimpleTestCase, TransactionTestCase
from django.utils import timezone
from django_tenants.utils import schema_context
from rest_framework.test import APIRequestFactory, force_authenticate

import _dbprobe

_DB_AVAILABLE = _dbprobe.db_available()
SCHEMA = "confirm_centre_cc"
_seq = itertools.count(1)


class SnoozeResolutionTests(SimpleTestCase):
    def test_1h_3h_exact(self):
        from menu.confirm_centre import resolve_snooze
        now = datetime(2026, 12, 29, 10, 0, tzinfo=ZoneInfo("UTC"))
        tz = ZoneInfo("Africa/Casablanca")
        self.assertEqual(resolve_snooze("1h", now=now, tz=tz),
                         now + timedelta(hours=1))
        self.assertEqual(resolve_snooze("3h", now=now, tz=tz),
                         now + timedelta(hours=3))
        self.assertIsNone(resolve_snooze("bogus", now=now, tz=tz))

    def test_tomorrow_0900_tenant_time(self):
        from menu.confirm_centre import resolve_snooze
        tz = ZoneInfo("Africa/Casablanca")  # UTC+0 year-round
        now = datetime(2026, 12, 29, 15, 0, tzinfo=tz)
        got = resolve_snooze("tomorrow", now=now, tz=tz)
        self.assertEqual((got.day, got.hour, got.minute), (30, 9, 0))

    def test_tomorrow_after_midnight_min_6h(self):
        from menu.confirm_centre import resolve_snooze
        tz = ZoneInfo("Africa/Casablanca")
        # 02:00 tap: next 09:00 is 7h away -> same morning is NOT
        # used; spec: next calendar day 09:00, at least 6h away.
        now = datetime(2026, 12, 30, 2, 0, tzinfo=tz)
        got = resolve_snooze("tomorrow", now=now, tz=tz)
        self.assertEqual((got.day, got.hour), (31, 9))
        # 04:00 tap on 29th: tomorrow 09:00 (30th) is 29h away.
        now = datetime(2026, 12, 29, 4, 0, tzinfo=tz)
        got = resolve_snooze("tomorrow", now=now, tz=tz)
        self.assertEqual((got.day, got.hour), (30, 9))


class ProductGateTests(SimpleTestCase):
    def test_confirm_routes_are_p2_p1_blocked(self):
        from tenancy.product_gating import classify_route, product_blocked
        for path in ("/api/owner/orders/confirmation-queue/",
                     "/api/owner/orders/confirmation-metrics/",
                     "/api/owner/orders/12/confirmation-attempts/",
                     "/api/owner/orders/12/quote-price/"):
            self.assertEqual(classify_route(path), "p2", path)
            self.assertTrue(product_blocked(path, "menu_whatsapp"), path)
            self.assertFalse(product_blocked(path, "online_ordering"), path)
            self.assertFalse(product_blocked(path, "full_pos"), path)


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class ConfirmCentrePgTests(TransactionTestCase):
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
        cls._plan, _ = Plan.objects.get_or_create(
            code="online_ordering",
            defaults={"name": "Confirm centre P2 plan"})
        tenant = Tenant(schema_name=SCHEMA, name="Confirm Centre Tenant",
                        slug="confirm-centre-cc", plan=cls._plan)
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant
        from accounts.models import User
        suffix = uuid.uuid4().hex[:8]
        cls.owner = User.objects.create_user(
            username=f"cc-owner-{suffix}", password="x-test-only",
            role=User.Roles.TENANT_OWNER, tenant=tenant)
        cls.staff_no_perm = User.objects.create_user(
            username=f"cc-staff-{suffix}", password="x-test-only",
            role=User.Roles.TENANT_STAFF, tenant=tenant,
            perm_manage_orders=False)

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
        with schema_context(SCHEMA):
            from menu.models import ConfirmationAttempt, Order, OrderItem
            ConfirmationAttempt.objects.all().delete()
            OrderItem.objects.all().delete()
            Order.objects.all().delete()

    # -- helpers ------------------------------------------------------
    def _order(self, phone="0612345678", status="pending",
               fulfillment="delivery", total="120.00", age_hours=1,
               **kw):
        from menu.models import Order
        n = next(_seq)
        with schema_context(SCHEMA):
            order = Order.objects.create(
                order_number=f"CC-{n:05d}", status=status,
                fulfillment_type=fulfillment, customer_name="Client",
                customer_phone=phone, total=Decimal(total), **kw)
            Order.objects.filter(id=order.id).update(
                created_at=timezone.now() - timedelta(hours=age_hours))
            order.refresh_from_db()
            return order

    def _call(self, method, path, view, user=None, data=None, **view_kw):
        req = getattr(self.factory, method)(path, data or {},
                                            format="json")
        force_authenticate(req, user=user or self.owner)
        req.tenant = self.tenant_row
        with schema_context(SCHEMA):
            return view(req, **view_kw)

    def _queue(self, params=""):
        from menu.confirm_centre import ConfirmationQueueView
        return self._call("get", f"/api/owner/orders/confirmation-queue/{params}",
                          ConfirmationQueueView.as_view())

    def _attempt(self, order_id, data, user=None):
        from menu.confirm_centre import ConfirmationAttemptsView
        return self._call(
            "post", f"/api/owner/orders/{order_id}/confirmation-attempts/",
            ConfirmationAttemptsView.as_view(), user=user, data=data,
            order_id=order_id)

    # -- attempts -----------------------------------------------------
    def test_no_answer_snooze_keeps_pending_and_sets_callback(self):
        order = self._order()
        key = str(uuid.uuid4())
        resp = self._attempt(order.id, {
            "outcome": "no_answer", "snooze": "1h", "channel": "call",
            "idempotency_key": key})
        self.assertEqual(resp.status_code, 201, resp.data)
        with schema_context(SCHEMA):
            order.refresh_from_db()
            self.assertEqual(order.status, "pending")
            self.assertEqual(order.attempt_count, 1)
            self.assertIsNotNone(order.next_callback_at)
            self.assertEqual(order.confirmation_attempts.count(), 1)
        self.assertEqual(resp.data["header"]["waiting_snoozed"], 1)
        self.assertEqual(resp.data["header"]["waiting_due"], 0)
        # Replay: same key -> 200, no double count.
        resp2 = self._attempt(order.id, {
            "outcome": "no_answer", "snooze": "1h", "channel": "call",
            "idempotency_key": key})
        self.assertEqual(resp2.status_code, 200)
        self.assertTrue(resp2.data["replayed"])
        with schema_context(SCHEMA):
            order.refresh_from_db()
            self.assertEqual(order.attempt_count, 1)
        # Same key, different outcome -> 409.
        resp3 = self._attempt(order.id, {
            "outcome": "callback_later", "snooze": "3h",
            "idempotency_key": key})
        self.assertEqual(resp3.status_code, 409)

    def test_snooze_cleared_returns_to_due(self):
        order = self._order()
        self._attempt(order.id, {"outcome": "callback_later",
                                 "snooze": "tomorrow",
                                 "idempotency_key": str(uuid.uuid4())})
        resp = self._attempt(order.id, {"outcome": "snooze_cleared",
                                        "idempotency_key": str(uuid.uuid4())})
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertIsNone(resp.data["order"]["next_callback_at"])
        self.assertEqual(resp.data["header"]["waiting_due"], 1)

    def test_bad_payloads_422_and_decided_409(self):
        order = self._order()
        for data in (
                {"outcome": "no_answer", "idempotency_key": str(uuid.uuid4())},
                {"outcome": "no_answer", "snooze": "2h",
                 "idempotency_key": str(uuid.uuid4())},
                {"outcome": "confirmed", "idempotency_key": str(uuid.uuid4())},
                {"outcome": "no_answer", "snooze": "1h"},
                {"outcome": "no_answer", "snooze": "1h",
                 "idempotency_key": "not-a-uuid"},
                {"outcome": "snooze_cleared", "snooze": "1h",
                 "idempotency_key": str(uuid.uuid4())}):
            resp = self._attempt(order.id, data)
            self.assertEqual(resp.status_code, 422, (data, resp.data))
        decided = self._order(status="confirmed")
        resp = self._attempt(decided.id, {
            "outcome": "no_answer", "snooze": "1h",
            "idempotency_key": str(uuid.uuid4())})
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "already_decided")

    def test_table_and_waiter_round_excluded(self):
        table = self._order(fulfillment="table")
        resp = self._attempt(table.id, {
            "outcome": "no_answer", "snooze": "1h",
            "idempotency_key": str(uuid.uuid4())})
        self.assertEqual(resp.status_code, 422)
        self._order(confirm_state="pending_confirm")
        queue = self._queue()
        self.assertEqual(queue.data["header"]["waiting_total"], 0)

    def test_staff_without_orders_perm_403(self):
        order = self._order()
        resp = self._attempt(order.id, {
            "outcome": "no_answer", "snooze": "1h",
            "idempotency_key": str(uuid.uuid4())}, user=self.staff_no_perm)
        self.assertEqual(resp.status_code, 403)
        from menu.confirm_centre import ConfirmationQueueView
        resp = self._call("get", "/api/owner/orders/confirmation-queue/",
                          ConfirmationQueueView.as_view(),
                          user=self.staff_no_perm)
        self.assertEqual(resp.status_code, 403)

    # -- queue --------------------------------------------------------
    def test_queue_ordering_header_and_new_customer(self):
        old = self._order(phone="0611111111", age_hours=5)
        new_phone = self._order(phone="0622222222", age_hours=1)
        snoozed = self._order(phone="0633333333", age_hours=3)
        self._attempt(snoozed.id, {"outcome": "no_answer", "snooze": "3h",
                                   "idempotency_key": str(uuid.uuid4())})
        # Prior cancelled order for old's phone: not "new", counted.
        self._order(phone="+212611111111", status="cancelled", age_hours=48)
        resp = self._queue("?state=all")
        self.assertEqual(resp.status_code, 200, resp.data)
        header = resp.data["header"]
        self.assertEqual((header["waiting_total"], header["waiting_due"],
                          header["waiting_snoozed"]), (3, 2, 1))
        ids = [r["id"] for r in resp.data["results"]]
        self.assertEqual(ids, [old.id, new_phone.id, snoozed.id])
        by_id = {r["id"]: r for r in resp.data["results"]}
        self.assertFalse(by_id[old.id]["is_new_customer"])
        self.assertEqual(by_id[old.id]["prior_cancelled_count"], 1)
        self.assertTrue(by_id[new_phone.id]["is_new_customer"])
        due = self._queue()
        self.assertEqual([r["id"] for r in due.data["results"]],
                         [old.id, new_phone.id])

    def test_quote_order_shows_no_numeric_total(self):
        from menu.models import OrderItem
        order = self._order(total="0.00")
        with schema_context(SCHEMA):
            OrderItem.objects.create(
                order=order, dish_slug="tapis", dish_name="Nettoyage",
                unit_price=Decimal("0"), qty=1, selling_mode="quote")
        resp = self._queue()
        row = resp.data["results"][0]
        self.assertTrue(row["quote"])
        self.assertIsNone(row["total"])

    # -- decision hooks ----------------------------------------------
    def _patch_status(self, order_id, data):
        from menu.views import OwnerOrderStatusUpdateView
        return self._call("patch", f"/api/owner/orders/{order_id}/status/",
                          OwnerOrderStatusUpdateView.as_view(), data=data,
                          order_id=order_id)

    def test_confirm_patch_writes_attempt_clears_snooze(self):
        order = self._order()
        self._attempt(order.id, {"outcome": "no_answer", "snooze": "1h",
                                 "idempotency_key": str(uuid.uuid4())})
        resp = self._patch_status(order.id, {
            "status": "confirmed", "channel": "call",
            "idempotency_key": str(uuid.uuid4())})
        self.assertEqual(resp.status_code, 200, getattr(resp, "data", resp))
        with schema_context(SCHEMA):
            order.refresh_from_db()
            self.assertEqual(order.status, "confirmed")
            self.assertIsNone(order.next_callback_at)
            self.assertIsNotNone(order.first_confirmed_at)
            self.assertEqual(order.attempt_count, 2)
            outcomes = list(order.confirmation_attempts
                            .values_list("outcome", flat=True))
            self.assertEqual(outcomes, ["no_answer", "confirmed"])
            self.assertEqual(order.attempt_count,
                             order.confirmation_attempts.count())

    def test_cancel_unreachable_outcome(self):
        order = self._order()
        resp = self._patch_status(order.id, {
            "status": "cancelled", "confirmation_outcome": "unreachable",
            "channel": "call"})
        self.assertEqual(resp.status_code, 200, getattr(resp, "data", resp))
        with schema_context(SCHEMA):
            order.refresh_from_db()
            self.assertIsNone(order.next_callback_at)
            self.assertEqual(
                list(order.confirmation_attempts
                     .values_list("outcome", flat=True)), ["unreachable"])

    def test_bulk_confirm_writes_attempt_per_order(self):
        a, b = self._order(), self._order(phone="0644444444")
        from menu.views import OwnerOrderBulkStatusView
        resp = self._call("post", "/api/owner/orders/bulk-status/",
                          OwnerOrderBulkStatusView.as_view(),
                          data={"status": "confirmed",
                                "order_ids": [a.id, b.id]})
        self.assertEqual(resp.status_code, 200, getattr(resp, "data", resp))
        self.assertEqual(resp.data["updated"], 2)
        with schema_context(SCHEMA):
            for order in (a, b):
                order.refresh_from_db()
                self.assertIsNotNone(order.first_confirmed_at)
                self.assertEqual(
                    list(order.confirmation_attempts
                         .values_list("outcome", flat=True)), ["confirmed"])

    # -- metrics ------------------------------------------------------
    def test_metrics_rate_avg_and_sample_floor(self):
        for i in range(3):
            order = self._order(phone=f"06555555{i:02d}", age_hours=2)
            self._patch_status(order.id, {"status": "confirmed",
                                          "channel": "call"})
        lost = self._order(phone="0666666666", age_hours=2)
        self._patch_status(lost.id, {"status": "cancelled"})
        self._order(phone="0677777777")  # still pending: excluded
        from menu.confirm_centre import ConfirmationMetricsView
        resp = self._call(
            "get", "/api/owner/orders/confirmation-metrics/?period=today",
            ConfirmationMetricsView.as_view())
        self.assertEqual(resp.status_code, 200, resp.data)
        d = resp.data
        self.assertEqual((d["confirmed_n"], d["cancelled_n"],
                          d["decided_n"]), (3, 1, 4))
        self.assertEqual(d["confirmation_rate"], 0.75)
        self.assertFalse(d["rate_sample_floor_met"])  # decided 4 < 5
        self.assertEqual(d["confirm_time_sample_n"], 3)
        self.assertGreater(d["avg_confirm_seconds"], 0)
        self.assertEqual(d["header"]["waiting_total"], 1)
