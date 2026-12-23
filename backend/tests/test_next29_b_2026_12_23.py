"""Kepoli next29 Track B: partial refund plant + remaining lanes.

Fresh: a negative cancel-refund row of the right tender but the
WRONG amount (a -1.00 plant under the exact server key) counted
as the recorded refund -- _existing_refund_methods skipped the
tender and _create_refund_row matched sign/order/method only, so
a 100.00 refund due surfaced as 1.00. The remainder now records
under a derived key; amount must match to count as the record.
Carried (next28 residual): reserved prefixes on the remaining
cache-only lanes (staff append, mark-paid, drawer transaction)
were namespaced/inert, not blocked at write. They now refuse
400 reserved_idempotency_key like staff/session/checkout.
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
from rest_framework.test import APIRequestFactory

import _dbprobe
from menu.models import Order

_DB = _dbprobe.db_available()
SCHEMA = "next29_b_" + "x" * 4
_phone = itertools.count(601299992)
_order_seq = itertools.count(1)


@pytest.mark.skipif(not _DB, reason="Postgres not available locally")
class Next29BPgTests(TransactionTestCase):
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
        tenant = Tenant(schema_name=SCHEMA, name="Next29B",
                        slug="next29-b-28", plan=cls._plan)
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
            username=f"n29b-w-{suf}", password="x",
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
                name="Next29B", slug="main", is_default=True,
                is_active=True)
            Shift.objects.create(
                user_id=self.waiter.id, user_name="Waiter",
                clock_in=timezone.now())

    def _order(self, status=None, payment_status=None):
        with schema_context(SCHEMA):
            return Order.objects.create(
                order_number=f"N29B-{next(_order_seq):05d}",
                status=status or Order.Status.CANCELLED,
                fulfillment_type=Order.FulfillmentType.PICKUP,
                customer_name="Signed",
                customer_phone=self.customer.phone,
                total=Decimal("100.00"), currency="MAD",
                branch=self.branch,
                payment_status=payment_status or Order.PaymentStatus.PAID)

    def test_partial_negative_plant_does_not_hide_refund_due(self):
        from menu.models import OrderPayment
        from menu.views import (
            _record_cash_refund_for_cancelled_order,
            _refund_ledger_key, _staff_order_payload)

        from accounts.models import User

        owner = User.objects.create_user(
            username=f"n29b-o-{uuid.uuid4().hex[:8]}",
            password="<redacted>",
            role=User.Roles.TENANT_OWNER, tenant=self.tenant_row)
        with schema_context(SCHEMA):
            order = self._order()
            exact = _refund_ledger_key(
                "cancelcashrefund", SCHEMA, order.id, "cash")
            OrderPayment.objects.create(
                order=order, amount=Decimal("100.00"),
                method=OrderPayment.Method.CASH,
                idempotency_key="n29b-cash-100")
            OrderPayment.objects.create(
                order=order, amount=Decimal("-1.00"),
                method=OrderPayment.Method.CASH,
                idempotency_key=exact)
            recorded = _record_cash_refund_for_cancelled_order(
                order, was_paid=True)
            payload = _staff_order_payload(order, self.tenant_row.id)
            neg_total = sum(
                (p.amount for p in OrderPayment.objects.filter(
                    order_id=order.id, amount__lt=0)),
                Decimal("0"))
        self.assertEqual(recorded.get("cash"), Decimal("99.00"))
        self.assertEqual(payload["refund_due"], "100.00")
        self.assertEqual(neg_total, Decimal("-100.00"))

    def test_wrong_amount_negative_is_not_the_refund_record(self):
        from menu.models import OrderPayment
        from menu.views import _create_refund_row, _refund_ledger_key

        from accounts.models import User

        owner = User.objects.create_user(
            username=f"n29b-o-{uuid.uuid4().hex[:8]}",
            password="<redacted>",
            role=User.Roles.TENANT_OWNER, tenant=self.tenant_row)
        with schema_context(SCHEMA):
            order = self._order()
            exact = _refund_ledger_key(
                "cancelcashrefund", SCHEMA, order.id, "cash")
            OrderPayment.objects.create(
                order=order, amount=Decimal("-1.00"),
                method=OrderPayment.Method.CASH,
                idempotency_key=exact)
            row, created = _create_refund_row(exact, {
                "order_id": order.id,
                "amount": Decimal("-50.00"),
                "method": OrderPayment.Method.CASH,
                "note": "cash refund due on cancellation",
            })
            # Exact replay of the new row still dedupes.
            row2, created2 = _create_refund_row(exact, {
                "order_id": order.id,
                "amount": Decimal("-50.00"),
                "method": OrderPayment.Method.CASH,
                "note": "cash refund due on cancellation",
            })
        self.assertTrue(created)
        self.assertEqual(row.amount, Decimal("-50.00"))
        self.assertFalse(created2)
        self.assertEqual(row2.id, row.id)

    def test_reserved_prefix_refused_on_cache_only_lanes(self):
        from rest_framework.test import force_authenticate

        from menu.views import (
            DrawerTransactionView, OwnerOrderMarkPaidView,
            StaffAppendOrderItemsView)

        from accounts.models import User

        owner = User.objects.create_user(
            username=f"n29b-o-{uuid.uuid4().hex[:8]}",
            password="<redacted>",
            role=User.Roles.TENANT_OWNER, tenant=self.tenant_row)
        with schema_context(SCHEMA):
            order = self._order(
                status=Order.Status.PENDING,
                payment_status=Order.PaymentStatus.UNPAID)
            order.fulfillment_type = Order.FulfillmentType.TABLE
            order.save(update_fields=["fulfillment_type"])
        for key in ("voiditem:x", " CancelCashRefund:x "):
            req = self.factory.post(
                f"/api/staff/orders/{order.id}/items/",
                {"idempotency_key": key,
                 "items": [{"dish_slug": "x", "qty": 1}]},
                format="json")
            force_authenticate(req, user=self.waiter)
            req.tenant = self.tenant_row
            with schema_context(SCHEMA):
                resp = StaffAppendOrderItemsView.as_view()(
                    req, order_id=order.id)
            self.assertEqual(resp.status_code, 400, (key, resp.data))
            self.assertEqual(
                resp.data.get("code"), "reserved_idempotency_key", key)

            req = self.factory.post(
                f"/api/owner/orders/{order.id}/mark-paid/",
                {"idempotency_key": key}, format="json")
            force_authenticate(req, user=self.waiter)
            req.tenant = self.tenant_row
            with schema_context(SCHEMA):
                resp = OwnerOrderMarkPaidView.as_view()(
                    req, order_id=order.id)
            self.assertEqual(resp.status_code, 400, (key, resp.data))
            self.assertEqual(
                resp.data.get("code"), "reserved_idempotency_key", key)

            req = self.factory.post(
                "/api/owner/drawer/transaction/",
                {"idempotency_key": key, "kind": "pay_in",
                 "amount": "10.00", "reason": "float"},
                format="json")
            force_authenticate(req, user=owner)
            req.tenant = self.tenant_row
            with schema_context(SCHEMA):
                resp = DrawerTransactionView.as_view()(req)
            self.assertEqual(resp.status_code, 400, (key, resp.data))
            self.assertEqual(
                resp.data.get("code"), "reserved_idempotency_key", key)
