"""Kepoli next22 Track B: mark-refunded action (carried).

Next20 surfaced refund_due, next21 rendered it, but staff had no way
to record that the cash/card was actually handed back -- the drawer
line stayed red forever. POST /api/staff/orders/<id>/refund-handed-back/
writes a zero-amount marker row per tender due (ledger sums unchanged,
idempotency-keyed), the staff payload then nets that tender's due to
zero, and a replay is a no-op. Nothing due and no marker = 409.
FE fresh (Infinity refund_due/split) is in Next22RefundDue.test.js.
Wallet OFF.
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
SCHEMA = "next22_b_23"
_phone = itertools.count(601290930)
_order_seq = itertools.count(1)


@pytest.mark.skipif(not _DB, reason="Postgres not available locally")
class Next22BPgTests(TransactionTestCase):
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
        tenant = Tenant(schema_name=SCHEMA, name="Next22B",
                        slug="next22-b-23", plan=cls._plan)
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant
        cls.profile = Profile.objects.create(
            tenant=tenant, phone="+212600000000",
            is_menu_published=True, is_open=True, timezone="UTC")
        from accounts.models import Customer, User

        suf = uuid.uuid4().hex[:8]
        cls.waiter = User.objects.create_user(
            username=f"n22b-w-{suf}", password="x",
            role=User.Roles.TENANT_STAFF, tenant=tenant,
            perm_manage_orders=True, perm_void=True)
        cls.customer = Customer.objects.create(
            phone="+212" + str(next(_phone)), phone_verified=True,
            name="Signed", wallet_balance=Decimal("500.00"))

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
            from menu.models import Branch, OrderItem, OrderPayment, Shift

            OrderPayment.objects.all().delete()
            OrderItem.objects.all().delete()
            Order.objects.all().delete()
            Shift.objects.all().delete()
            Branch.objects.all().delete()
            self.branch = Branch.objects.create(
                name="Next22B", slug="main", is_default=True,
                is_active=True)
            Shift.objects.create(
                user_id=self.waiter.id, user_name="Waiter",
                clock_in=timezone.now())

    def _order(self, total="80.00", **kw):
        defaults = dict(
            order_number=f"N22B-{next(_order_seq):05d}",
            status=Order.Status.CANCELLED,
            fulfillment_type=Order.FulfillmentType.PICKUP,
            customer_name="Signed",
            customer_phone=self.customer.phone,
            total=Decimal(total), currency="MAD", branch=self.branch,
            payment_status=Order.PaymentStatus.PAID)
        defaults.update(kw)
        with schema_context(SCHEMA):
            return Order.objects.create(**defaults)

    def _post(self, order_id):
        from menu.views import StaffRefundHandedBackView

        req = self.factory.post(
            f"/api/staff/orders/{order_id}/refund-handed-back/",
            {}, format="json")
        force_authenticate(req, user=self.waiter)
        req.tenant = self.tenant_row
        with schema_context(SCHEMA):
            return StaffRefundHandedBackView.as_view()(req, order_id=order_id)

    def test_mark_refunded_clears_due_idempotently(self):
        from menu.models import OrderPayment
        from menu.views import (
            _record_cash_refund_for_cancelled_order, _staff_order_payload)

        order = self._order()
        with schema_context(SCHEMA):
            OrderPayment.objects.create(
                order=order, amount=Decimal("50.00"),
                method=OrderPayment.Method.CASH)
            OrderPayment.objects.create(
                order=order, amount=Decimal("30.00"),
                method=OrderPayment.Method.CARD)
            _record_cash_refund_for_cancelled_order(order, was_paid=True)
            before = _staff_order_payload(order, self.tenant_row.id)
        self.assertEqual(before["refund_due"], "80.00")

        resp = self._post(order.id)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["refund_due"], "0.00")
        self.assertEqual(resp.data["marked"], {"card": "30.00",
                                               "cash": "50.00"})

        with schema_context(SCHEMA):
            order.refresh_from_db()
            after = _staff_order_payload(order, self.tenant_row.id)
            markers = list(OrderPayment.objects.filter(
                order=order,
                idempotency_key__startswith="refundhandedback:"))
            ledger = sum(
                (p.amount for p in OrderPayment.objects.filter(order=order)),
                Decimal("0"))
        self.assertEqual(after["refund_due"], "0.00")
        self.assertEqual(after["refund_due_by_method"], {})
        self.assertEqual(len(markers), 2)
        self.assertTrue(all(m.amount == 0 for m in markers))
        # Ledger still nets to zero: markers move no money.
        self.assertEqual(ledger, Decimal("0.00"))

        replay = self._post(order.id)
        self.assertEqual(replay.status_code, 200, replay.data)
        with schema_context(SCHEMA):
            self.assertEqual(OrderPayment.objects.filter(
                order=order,
                idempotency_key__startswith="refundhandedback:").count(), 2)

    def test_nothing_due_is_409(self):
        order = self._order(total="10.00",
                            payment_status=Order.PaymentStatus.UNPAID)
        resp = self._post(order.id)
        self.assertEqual(resp.status_code, 409, resp.data)
