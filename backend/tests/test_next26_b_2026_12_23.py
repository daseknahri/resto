"""Kepoli next26 Track B: reserved-prefix idempotency keys.

Carried: reserved-prefix client keys (voiditem:/compitem: named in
next25, same family cancelcashrefund:/cancelwalletrefund:/
refundhandedback:) were not blocked at write time -- staff
split-bill pay stores the client key raw on the OrderPayment row.
Fresh: _record_cash_refund_for_cancelled_order treated ANY row
carrying a cancelcashrefund:/cancelwalletrefund: key as "refund
already recorded" for that tender, so a positive payment row with
such a key pre-planted before cancellation blocked the negative
refund row entirely and the refund due never surfaced. Only a
negative row is a real refund record; staff pay now also refuses
reserved prefixes at write. Wallet OFF.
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
SCHEMA = "next26_b_" + "x" * 4
_phone = itertools.count(601290992)
_order_seq = itertools.count(1)


@pytest.mark.skipif(not _DB, reason="Postgres not available locally")
class Next26BPgTests(TransactionTestCase):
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
        tenant = Tenant(schema_name=SCHEMA, name="Next26B",
                        slug="next26-b-26", plan=cls._plan)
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
            username=f"n26b-w-{suf}", password="x",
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
                name="Next26B", slug="main", is_default=True,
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
                order_number=f"N26B-{next(_order_seq):05d}",
                status=status or Order.Status.CANCELLED,
                fulfillment_type=Order.FulfillmentType.PICKUP,
                customer_name="Signed",
                customer_phone=self.customer.phone,
                total=Decimal("100.00"), currency="MAD",
                branch=self.branch,
                payment_status=payment_status or Order.PaymentStatus.PAID)


    def test_positive_reserved_key_row_does_not_block_cancel_refund(self):
        from menu.models import OrderPayment
        from menu.views import (
            _record_cash_refund_for_cancelled_order,
            _staff_order_payload)

        with schema_context(SCHEMA):
            order = self._order()
            # Staff took 50 cash; the row carries a reserved-prefix
            # client key (pre-planted or accidental).
            OrderPayment.objects.create(
                order=order, amount=Decimal("50.00"),
                method=OrderPayment.Method.CASH,
                idempotency_key="cancelcashrefund:planted-n26b")
            recorded = _record_cash_refund_for_cancelled_order(
                order, was_paid=True)
            payload = _staff_order_payload(order, self.tenant_row.id)
        self.assertEqual(recorded.get("cash"), Decimal("100.00"))
        self.assertEqual(payload["refund_due"], "100.00")

    def test_staff_pay_refuses_reserved_prefix_key(self):
        from menu.models import OrderPayment
        from menu.views import StaffOrderPaymentView

        with schema_context(SCHEMA):
            order = self._order(status=Order.Status.CONFIRMED,
                                payment_status=Order.PaymentStatus.UNPAID)
        for key in ("cancelcashrefund:x", "refundhandedback:x",
                    "voiditem:x", "compitem:x",
                    "cancelwalletrefund:x"):
            req = self.factory.post(
                f"/api/staff/orders/{order.id}/payments/",
                {"method": "cash", "amount": "10.00",
                 "idempotency_key": key}, format="json")
            force_authenticate(req, user=self.waiter)
            req.tenant = self.tenant_row
            with schema_context(SCHEMA):
                resp = StaffOrderPaymentView.as_view()(
                    req, order_id=order.id)
                count = OrderPayment.objects.filter(
                    order_id=order.id).count()
            self.assertEqual(resp.status_code, 400, (key, resp.data))
            self.assertEqual(
                resp.data.get("code"), "reserved_idempotency_key", key)
            self.assertEqual(count, 0, key)
