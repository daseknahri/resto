"""Kepoli next25 Track B: legacy/forged handed-back markers.

Carried: next24 made handed-back netting amount-aware, but a legacy
marker (note without an attested amount) still blanket-netted its
tender forever -- a second cancel-refund row after a legacy
hand-back stayed invisible. A legacy marker now covers only the
refund rows that existed before it (by row id), so a later row
surfaces as a remainder the endpoint can mark.
Fresh: only zero-amount rows are real markers. A positive payment
row carrying a client-supplied refundhandedback: idempotency key
and an attesting note (staff split-bill pay stores client keys
raw) hid the refund due. Wallet OFF.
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
SCHEMA = "next25_b_" + "x" * 4
_phone = itertools.count(601290991)
_order_seq = itertools.count(1)


@pytest.mark.skipif(not _DB, reason="Postgres not available locally")
class Next25BPgTests(TransactionTestCase):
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
        tenant = Tenant(schema_name=SCHEMA, name="Next25B",
                        slug="next25-b-25", plan=cls._plan)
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
            username=f"n24b-w-{suf}", password="x",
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
                name="Next25B", slug="main", is_default=True,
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

    def _order(self):
        with schema_context(SCHEMA):
            return Order.objects.create(
                order_number=f"N25B-{next(_order_seq):05d}",
                status=Order.Status.CANCELLED,
                fulfillment_type=Order.FulfillmentType.PICKUP,
                customer_name="Signed",
                customer_phone=self.customer.phone,
                total=Decimal("100.00"), currency="MAD",
                branch=self.branch,
                payment_status=Order.PaymentStatus.PAID)

    def test_legacy_marker_covers_only_prior_refunds(self):
        from menu.models import OrderPayment
        from menu.views import (
            _record_cash_refund_for_cancelled_order,
            _staff_order_payload)

        with schema_context(SCHEMA):
            order = self._order()
            OrderPayment.objects.create(
                order=order, amount=Decimal("50.00"),
                method=OrderPayment.Method.CASH)
            _record_cash_refund_for_cancelled_order(order, was_paid=True)
            # Legacy hand-back marker: no attested amount in the note.
            OrderPayment.objects.create(
                order=order, amount=Decimal("0.00"),
                method=OrderPayment.Method.CASH,
                idempotency_key="refundhandedback:legacy-n25b",
                note="cash refund handed back")
            payload = _staff_order_payload(order, self.tenant_row.id)
        self.assertEqual(payload["refund_due"], "0.00")
        with schema_context(SCHEMA):
            OrderPayment.objects.create(
                order=order, amount=Decimal("-20.00"),
                method=OrderPayment.Method.CASH,
                idempotency_key="cancelcashrefund:late-correction-n25b")
            payload = _staff_order_payload(order, self.tenant_row.id)
        self.assertEqual(payload["refund_due"], "20.00")
        resp = self._post(order.id)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["marked"], {"cash": "20.00"})
        self.assertEqual(resp.data["refund_due"], "0.00")

    def test_forged_positive_marker_hides_nothing(self):
        from menu.models import OrderPayment
        from menu.views import (
            _record_cash_refund_for_cancelled_order,
            _staff_order_payload)

        with schema_context(SCHEMA):
            order = self._order()
            OrderPayment.objects.create(
                order=order, amount=Decimal("50.00"),
                method=OrderPayment.Method.CASH)
            _record_cash_refund_for_cancelled_order(order, was_paid=True)
            # A real payment row (positive) with a forged marker key
            # + attesting note must not net the refund due.
            OrderPayment.objects.create(
                order=order, amount=Decimal("0.01"),
                method=OrderPayment.Method.CASH,
                idempotency_key="refundhandedback:forged-n25b",
                note="cash refund handed back: 9999.00")
            payload = _staff_order_payload(order, self.tenant_row.id)
        self.assertEqual(payload["refund_due"], "100.00")
        resp = self._post(order.id)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["marked"], {"cash": "100.00"})
        self.assertEqual(resp.data["refund_due"], "0.00")
