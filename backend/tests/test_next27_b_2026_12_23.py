"""Kepoli next27 Track B: exact-key collisions + session-pay lane.

Fresh: next26 stopped a positive reserved-prefix row counting as a
recorded cancel refund, but a positive row carrying the EXACT
server-minted key (predictable hash of schema:order:method) still
won the get_or_create -- created=False, no negative refund row, no
refund due. Same trap on the handed-back marker key. A colliding
non-refund row now falls back to a derived key.
Carried: reserved prefixes were blocked at staff-pay write
(next26) but table-session pay_session still stored the client key
raw on SessionPayment. It now refuses reserved prefixes too.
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
SCHEMA = "next27_b_" + "x" * 4
_phone = itertools.count(601270992)
_order_seq = itertools.count(1)


@pytest.mark.skipif(not _DB, reason="Postgres not available locally")
class Next27BPgTests(TransactionTestCase):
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
        tenant = Tenant(schema_name=SCHEMA, name="Next27B",
                        slug="next27-b-26", plan=cls._plan)
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant
        cls.profile = Profile.objects.create(
            tenant=tenant, phone="+212600000001",
            is_menu_published=True, is_open=True, timezone="UTC")
        from accounts.models import Customer, User

        suf = uuid.uuid4().hex[:8]
        cls.waiter = User.objects.create_user(
            username=f"n27b-w-{suf}", password="x",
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
                name="Next27B", slug="main", is_default=True,
                is_active=True)
            Shift.objects.create(
                user_id=self.waiter.id, user_name="Waiter",
                clock_in=timezone.now())

    def _post(self, order_id):
        from menu.views import StaffRefundHandedBackView

        req = self.factory.post(
            f"/api/staff/orders/{order_id}/refund-handed-back/",
            {}, format="json")
        force_authenticate(req, user=self.waiter)
        req.tenant = self.tenant_row
        with schema_context(SCHEMA):
            return StaffRefundHandedBackView.as_view()(req, order_id=order_id)

    def _order(self, status=None, payment_status=None):
        with schema_context(SCHEMA):
            return Order.objects.create(
                order_number=f"N27B-{next(_order_seq):05d}",
                status=status or Order.Status.CANCELLED,
                fulfillment_type=Order.FulfillmentType.PICKUP,
                customer_name="Signed",
                customer_phone=self.customer.phone,
                total=Decimal("100.00"), currency="MAD",
                branch=self.branch,
                payment_status=payment_status or Order.PaymentStatus.PAID)



    def test_exact_server_key_plant_does_not_block_cancel_refund(self):
        from menu.models import OrderPayment
        from menu.views import (
            _record_cash_refund_for_cancelled_order,
            _refund_ledger_key, _staff_order_payload)

        with schema_context(SCHEMA):
            order = self._order()
            OrderPayment.objects.create(
                order=order, amount=Decimal("50.00"),
                method=OrderPayment.Method.CASH,
                idempotency_key=_refund_ledger_key(
                    "cancelcashrefund", SCHEMA, order.id, "cash"))
            recorded = _record_cash_refund_for_cancelled_order(
                order, was_paid=True)
            payload = _staff_order_payload(order, self.tenant_row.id)
            negatives = OrderPayment.objects.filter(
                order_id=order.id, amount__lt=0).count()
        self.assertEqual(recorded.get("cash"), Decimal("100.00"))
        self.assertEqual(payload["refund_due"], "100.00")
        self.assertEqual(negatives, 1)

    def test_exact_marker_key_plant_does_not_block_handback(self):
        from menu.models import OrderPayment
        from menu.views import _refund_ledger_key

        with schema_context(SCHEMA):
            order = self._order()
            OrderPayment.objects.create(
                order=order, amount=Decimal("50.00"),
                method=OrderPayment.Method.CASH,
                idempotency_key="cash-n27b")
            OrderPayment.objects.create(
                order=order, amount=Decimal("-50.00"),
                method=OrderPayment.Method.CASH,
                idempotency_key=_refund_ledger_key(
                    "cancelcashrefund", SCHEMA, order.id, "cash"))
            # Positive plant on the exact handed-back marker key.
            OrderPayment.objects.create(
                order=order, amount=Decimal("5.00"),
                method=OrderPayment.Method.CASH,
                idempotency_key=_refund_ledger_key(
                    "refundhandedback", SCHEMA, order.id, "cash:50.00"))
        resp = self._post(order.id)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["refund_due"], "0.00")

    def test_session_pay_refuses_reserved_prefix_key(self):
        from types import SimpleNamespace

        from menu.table_session_service import SessionError, pay_session

        for key in ("cancelcashrefund:x", "refundhandedback:x",
                    "voiditem:x", "compitem:x",
                    "cancelwalletrefund:x", " VoidItem:x "):
            with self.assertRaises(SessionError, msg=key) as ctx:
                pay_session(
                    SimpleNamespace(pk=999999), method="cash",
                    amount=Decimal("10.00"), idempotency_key=key)
            self.assertEqual(ctx.exception.code,
                             "reserved_idempotency_key", key)
            self.assertEqual(ctx.exception.http_status, 400, key)
