"""next142 confirm-card facts + contact-tap logging + E034 rename.

Queue payload carries call facts (address/quarter/landmark/
instructions, delivery fee inside total, amount to collect,
customer note). call_started/whatsapp_opened log history without
incrementing attempt_count, moving the callback, or polluting
attempts metrics. Optional note rides no-answer attempts.
Index name fits Django E034 (<=30 chars).
"""
import itertools
import uuid
from decimal import Decimal

import pytest
from django.core.cache import cache
from django.test import SimpleTestCase, TransactionTestCase
from django_tenants.utils import schema_context
from rest_framework.test import APIRequestFactory, force_authenticate

import _dbprobe

_DB_AVAILABLE = _dbprobe.db_available()
SCHEMA = "confirm_card_142"
_seq = itertools.count(1)


class E034NameTests(SimpleTestCase):
    def test_tablesession_index_name_within_30(self):
        from menu.table_session_models import TableSession
        names = [i.name for i in TableSession._meta.indexes]
        self.assertIn("tblsess_status_created_idx", names)
        for n in names:
            self.assertLessEqual(len(n), 30, n)

    def test_contact_outcomes_registered(self):
        from menu.confirm_centre import ATTEMPT_OUTCOMES, CONTACT_OUTCOMES
        from menu.models import ConfirmationAttempt
        self.assertEqual(CONTACT_OUTCOMES,
                         ("call_started", "whatsapp_opened"))
        for o in CONTACT_OUTCOMES:
            self.assertIn(o, ATTEMPT_OUTCOMES)
            self.assertIn(o, ConfirmationAttempt.Outcome.values)


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class ConfirmCardPgTests(TransactionTestCase):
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
            defaults={"name": "Confirm card 142 plan"})
        tenant = Tenant(schema_name=SCHEMA, name="Confirm Card 142",
                        slug="confirm-card-142", plan=cls._plan)
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant
        from accounts.models import User
        suffix = uuid.uuid4().hex[:8]
        cls.owner = User.objects.create_user(
            username=f"cc142-owner-{suffix}", password="x",
            role=User.Roles.TENANT_OWNER, tenant=tenant)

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

    def _order(self, **kw):
        from menu.models import Order
        n = next(_seq)
        defaults = dict(
            order_number=f"C142-{n:05d}", status="pending",
            fulfillment_type="delivery", customer_name="Client",
            customer_phone="0612345678", total=Decimal("135.00"),
            delivery_fee=Decimal("15.00"))
        defaults.update(kw)
        with schema_context(SCHEMA):
            return Order.objects.create(**defaults)

    def _call(self, method, path, view, data=None, **view_kw):
        req = getattr(self.factory, method)(path, data or {},
                                            format="json")
        force_authenticate(req, user=self.owner)
        req.tenant = self.tenant_row
        with schema_context(SCHEMA):
            return view(req, **view_kw)

    def _queue_row(self, order_id):
        from menu.confirm_centre import ConfirmationQueueView
        resp = self._call(
            "get", "/api/owner/orders/confirmation-queue/?state=all",
            ConfirmationQueueView.as_view())
        self.assertEqual(resp.status_code, 200, resp.data)
        rows = [r for r in resp.data["results"] if r["id"] == order_id]
        self.assertEqual(len(rows), 1, resp.data)
        return rows[0]

    def _attempt(self, order_id, data):
        from menu.confirm_centre import ConfirmationAttemptsView
        return self._call(
            "post", f"/api/owner/orders/{order_id}/confirmation-attempts/",
            ConfirmationAttemptsView.as_view(), data=data,
            order_id=order_id)

    def test_queue_payload_call_facts_and_collect(self):
        order = self._order(
            delivery_address="Rue 12, imm 3", delivery_quarter="Centre",
            delivery_landmark="pres de la pharmacie",
            delivery_instructions="2e etage", customer_note="Sans piment",
            wallet_amount_paid=Decimal("35.00"))
        row = self._queue_row(order.id)
        self.assertEqual(row["delivery_address"], "Rue 12, imm 3")
        self.assertEqual(row["delivery_quarter"], "Centre")
        self.assertEqual(row["delivery_landmark"], "pres de la pharmacie")
        self.assertEqual(row["delivery_instructions"], "2e etage")
        self.assertEqual(row["customer_note"], "Sans piment")
        self.assertEqual(row["delivery_fee"], "15.00")
        self.assertEqual(row["wallet_amount_paid"], "35.00")
        # total 135 (fee inside) - 35 already paid = 100 to collect
        self.assertEqual(row["amount_to_collect"], "100.00")

    def test_collect_zero_when_paid_and_null_unpriced_quote(self):
        paid = self._order(payment_status="paid")
        self.assertEqual(self._queue_row(paid.id)["amount_to_collect"],
                         "0.00")
        quote = self._order(total=Decimal("0.00"),
                            delivery_fee=Decimal("0.00"))
        with schema_context(SCHEMA):
            from menu.models import OrderItem
            OrderItem.objects.create(
                order=quote, dish_name="Devis", qty=1,
                unit_price=Decimal("0.00"),
                selling_mode="quote")
        row = self._queue_row(quote.id)
        self.assertIsNone(row["amount_to_collect"])
        self.assertIsNone(row["total"])

    def test_contact_taps_log_without_count_or_callback_move(self):
        order = self._order()
        # Snooze first so we can prove taps do not clear it.
        r = self._attempt(order.id, {
            "outcome": "no_answer", "snooze": "1h", "channel": "call",
            "note": "sonne occupe",
            "idempotency_key": str(uuid.uuid4())})
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(r.data["attempt"]["note"], "sonne occupe")
        with schema_context(SCHEMA):
            order.refresh_from_db()
            callback = order.next_callback_at
            self.assertEqual(order.attempt_count, 1)
        for outcome, channel in (("call_started", "call"),
                                 ("whatsapp_opened", "whatsapp")):
            r = self._attempt(order.id, {
                "outcome": outcome, "channel": channel,
                "idempotency_key": str(uuid.uuid4())})
            self.assertEqual(r.status_code, 201, r.data)
        with schema_context(SCHEMA):
            order.refresh_from_db()
            self.assertEqual(order.attempt_count, 1)
            self.assertEqual(order.next_callback_at, callback)
            self.assertEqual(order.status, "pending")
            outcomes = list(order.confirmation_attempts.order_by("id")
                            .values_list("outcome", flat=True))
            self.assertEqual(
                outcomes,
                ["no_answer", "call_started", "whatsapp_opened"])

    def test_contact_tap_with_snooze_422_and_metrics_exclude_taps(self):
        order = self._order()
        r = self._attempt(order.id, {
            "outcome": "call_started", "snooze": "1h",
            "idempotency_key": str(uuid.uuid4())})
        self.assertEqual(r.status_code, 422)
        self._attempt(order.id, {
            "outcome": "call_started", "channel": "call",
            "idempotency_key": str(uuid.uuid4())})
        self._attempt(order.id, {
            "outcome": "no_answer", "snooze": "1h", "channel": "call",
            "idempotency_key": str(uuid.uuid4())})
        from menu.confirm_centre import ConfirmationMetricsView
        resp = self._call(
            "get", "/api/owner/orders/confirmation-metrics/?period=today",
            ConfirmationMetricsView.as_view())
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["attempts_total"], 1)
        self.assertEqual(resp.data["no_answer_n"], 1)
