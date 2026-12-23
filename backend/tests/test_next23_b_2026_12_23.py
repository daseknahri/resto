"""Kepoli next23 Track B: refund keys on long tenant schemas.

Fresh: the cancel-refund ledger keys embed the tenant schema name
(cancelcashrefund:{schema}:{order}:{method}) in a max_length=64
column -- a long schema name overflowed the column and the cancel
500'd; the handed-back marker truncated to 64, so cash/card markers
collided into one key and one tender stayed due forever. Keys are
now hashed (prefix kept, so payload netting and old rows still
read), with a prefix+method existence guard so a replay after the
format change cannot double-record.
Carried (waiter mark-refunded button) is in Next23RefundDue.test.js.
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
SCHEMA = "next23_b_" + "x" * 38
_phone = itertools.count(601290980)
_order_seq = itertools.count(1)


@pytest.mark.skipif(not _DB, reason="Postgres not available locally")
class Next23BPgTests(TransactionTestCase):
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
        tenant = Tenant(schema_name=SCHEMA, name="Next23B",
                        slug="next23-b-23", plan=cls._plan)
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
            username=f"n23b-w-{suf}", password="x",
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
                name="Next23B", slug="main", is_default=True,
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

    def test_long_schema_refund_keys_fit_and_clear(self):
        from menu.models import OrderPayment
        from menu.views import (
            _record_cash_refund_for_cancelled_order, _staff_order_payload)

        with schema_context(SCHEMA):
            order = Order.objects.create(
                order_number=f"N23B-{next(_order_seq):05d}",
                status=Order.Status.CANCELLED,
                fulfillment_type=Order.FulfillmentType.PICKUP,
                customer_name="Signed",
                customer_phone=self.customer.phone,
                total=Decimal("100.00"), currency="MAD",
                branch=self.branch,
                payment_status=Order.PaymentStatus.PAID)
            OrderPayment.objects.create(
                order=order, amount=Decimal("50.00"),
                method=OrderPayment.Method.CASH)
            OrderPayment.objects.create(
                order=order, amount=Decimal("30.00"),
                method=OrderPayment.Method.CARD)
            OrderPayment.objects.create(
                order=order, amount=Decimal("20.00"),
                method=OrderPayment.Method.WALLET)
            recorded = _record_cash_refund_for_cancelled_order(
                order, was_paid=True)
            # Replay must not double-record.
            _record_cash_refund_for_cancelled_order(order, was_paid=True)
            before = _staff_order_payload(order, self.tenant_row.id)
            keys = list(OrderPayment.objects.filter(order=order)
                        .exclude(idempotency_key__isnull=True)
                        .values_list("idempotency_key", flat=True))
        self.assertEqual(recorded, {"cash": Decimal("50.00"),
                                    "card": Decimal("30.00")})
        self.assertEqual(before["refund_due"], "80.00")
        self.assertTrue(all(len(k) <= 64 for k in keys), keys)
        self.assertEqual(len(keys), len(set(keys)))

        resp = self._post(order.id)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["refund_due"], "0.00")
        self.assertEqual(resp.data["marked"], {"card": "30.00",
                                               "cash": "50.00"})
        replay = self._post(order.id)
        self.assertEqual(replay.status_code, 200, replay.data)
        with schema_context(SCHEMA):
            markers = OrderPayment.objects.filter(
                order=order,
                idempotency_key__startswith="refundhandedback:")
            self.assertEqual(markers.count(), 2)
            ledger = sum(
                (p.amount for p in OrderPayment.objects.filter(order=order)),
                Decimal("0"))
        self.assertEqual(ledger, Decimal("0.00"))
