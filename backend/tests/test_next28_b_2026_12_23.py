"""Kepoli next28 Track B: double-plant fallback + checkout lane.

Fresh: next27's derived-key fallback was one level deep -- a plant
on BOTH the exact server key and the :n27 derived key still won the
get_or_create, so no cancel-refund row landed and the refund due
never surfaced. The fallback now walks bounded derived levels and
also requires the record's method to match (a negative row of the
wrong tender under the exact key counted as the refund).
Carried: reserved ledger prefixes are blocked at staff-pay
(next26) and session-pay (next27) write, but checkout/order
placement still stored a client key with a reserved prefix raw on
Order. It now refuses reserved prefixes at write (400), while a
legacy already-placed order still replays. Wallet OFF.
"""
import itertools
import uuid
from decimal import Decimal

import pytest
from django.core.cache import cache
from django.test import TransactionTestCase
from django.utils import timezone
from django_tenants.utils import schema_context
from rest_framework.test import APIRequestFactory

import _dbprobe
from menu.models import Order

_DB = _dbprobe.db_available()
SCHEMA = "next28_b_" + "x" * 4
_phone = itertools.count(601280992)
_order_seq = itertools.count(1)


@pytest.mark.skipif(not _DB, reason="Postgres not available locally")
class Next28BPgTests(TransactionTestCase):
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
        cls._plan.can_checkout = True
        cls._plan.can_whatsapp_order = True
        cls._plan.save()
        tenant = Tenant(schema_name=SCHEMA, name="Next28B",
                        slug="next28-b-28", plan=cls._plan)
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
            username=f"n28b-w-{suf}", password="x",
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
                name="Next28B", slug="main", is_default=True,
                is_active=True)
            Shift.objects.create(
                user_id=self.waiter.id, user_name="Waiter",
                clock_in=timezone.now())

    def _order(self, status=None, payment_status=None):
        with schema_context(SCHEMA):
            return Order.objects.create(
                order_number=f"N28B-{next(_order_seq):05d}",
                status=status or Order.Status.CANCELLED,
                fulfillment_type=Order.FulfillmentType.PICKUP,
                customer_name="Signed",
                customer_phone=self.customer.phone,
                total=Decimal("100.00"), currency="MAD",
                branch=self.branch,
                payment_status=payment_status or Order.PaymentStatus.PAID)

    def test_double_plant_does_not_block_cancel_refund(self):
        from menu.models import OrderPayment
        from menu.views import (
            _record_cash_refund_for_cancelled_order,
            _refund_ledger_key, _staff_order_payload)

        with schema_context(SCHEMA):
            order = self._order()
            exact = _refund_ledger_key(
                "cancelcashrefund", SCHEMA, order.id, "cash")
            for key, amount in ((exact, "50.00"),
                                (f"{exact}:n27", "5.00")):
                OrderPayment.objects.create(
                    order=order, amount=Decimal(amount),
                    method=OrderPayment.Method.CASH,
                    idempotency_key=key)
            recorded = _record_cash_refund_for_cancelled_order(
                order, was_paid=True)
            payload = _staff_order_payload(order, self.tenant_row.id)
            negatives = OrderPayment.objects.filter(
                order_id=order.id, amount__lt=0).count()
        self.assertEqual(recorded.get("cash"), Decimal("100.00"))
        self.assertEqual(payload["refund_due"], "100.00")
        self.assertEqual(negatives, 1)

    def test_wrong_tender_negative_is_not_the_refund_record(self):
        from menu.models import OrderPayment
        from menu.views import _create_refund_row, _refund_ledger_key

        with schema_context(SCHEMA):
            order = self._order()
            exact = _refund_ledger_key(
                "cancelcashrefund", SCHEMA, order.id, "cash")
            OrderPayment.objects.create(
                order=order, amount=Decimal("-50.00"),
                method=OrderPayment.Method.CARD,
                idempotency_key=exact)
            row, created = _create_refund_row(exact, {
                "order_id": order.id,
                "amount": Decimal("-50.00"),
                "method": OrderPayment.Method.CASH,
                "note": "cash refund due on cancellation",
            })
        self.assertTrue(created)
        self.assertEqual(row.method, OrderPayment.Method.CASH)

    def test_checkout_refuses_reserved_prefix_key(self):
        from menu.views import PlaceOrderView

        for key in ("cancelcashrefund:x", "refundhandedback:x",
                    "voiditem:x", "compitem:x",
                    "cancelwalletrefund:x", " VoidItem:x "):
            req = self.factory.post(
                "/api/place-order/",
                {"idempotency_key": key, "items": []}, format="json")
            req.tenant = self.tenant_row
            with schema_context(SCHEMA):
                resp = PlaceOrderView.as_view()(req)
            self.assertEqual(resp.status_code, 400, (key, resp.data))
            self.assertEqual(
                resp.data.get("code"), "reserved_idempotency_key", key)
