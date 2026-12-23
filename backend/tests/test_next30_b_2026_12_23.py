"""Kepoli next30 Track B: status idem lane + reserved wallet lanes.

Fresh: the owner status PATCH idempotency cache was lane-blind --
the marker keyed only schema/order/key, so reusing the same key
for a DIFFERENT transition (confirm, then cancel with the same
key) replayed 200 success and silently dropped the cancel (and
its refund). The marker now carries the transition; a different
status falls through and applies, an exact retry still replays.
Carried (next29 residual): reserved prefixes on the loyalty /
owner-charge / owner-topup lanes were namespaced, not blocked at
write. They now refuse 400 reserved_idempotency_key like the
other lanes. Wallet OFF.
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
SCHEMA = "next30_b_" + "x" * 4
_phone = itertools.count(601299993)
_order_seq = itertools.count(1)


@pytest.mark.skipif(not _DB, reason="Postgres not available locally")
class Next30BPgTests(TransactionTestCase):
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
        tenant = Tenant(schema_name=SCHEMA, name="Next30B",
                        slug="next30-b-28", plan=cls._plan)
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
            username=f"n30b-w-{suf}", password="x",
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
                name="Next30B", slug="main", is_default=True,
                is_active=True)
            Shift.objects.create(
                user_id=self.waiter.id, user_name="Waiter",
                clock_in=timezone.now())

    def _order(self, status=None, payment_status=None):
        with schema_context(SCHEMA):
            return Order.objects.create(
                order_number=f"N30B-{next(_order_seq):05d}",
                status=status or Order.Status.CANCELLED,
                fulfillment_type=Order.FulfillmentType.PICKUP,
                customer_name="Signed",
                customer_phone=self.customer.phone,
                total=Decimal("100.00"), currency="MAD",
                branch=self.branch,
                payment_status=payment_status or Order.PaymentStatus.PAID)

    def _owner(self):
        from accounts.models import User

        return User.objects.create_user(
            username=f"n30b-o-{uuid.uuid4().hex[:8]}",
            password="x",
            role=User.Roles.TENANT_OWNER, tenant=self.tenant_row)

    def test_status_idem_key_reuse_for_cancel_not_dropped(self):
        from rest_framework.test import force_authenticate

        from menu.views import OwnerOrderStatusUpdateView

        owner = self._owner()
        with schema_context(SCHEMA):
            order = self._order(
                status=Order.Status.PENDING,
                payment_status=Order.PaymentStatus.UNPAID)
        key = "n30b-status-key-1"
        for target in ("confirmed", "cancelled"):
            req = self.factory.patch(
                f"/api/owner/orders/{order.id}/status/",
                {"status": target, "idempotency_key": key},
                format="json")
            force_authenticate(req, user=owner)
            req.tenant = self.tenant_row
            with schema_context(SCHEMA):
                resp = OwnerOrderStatusUpdateView.as_view()(
                    req, order_id=order.id)
            self.assertEqual(resp.status_code, 200, (target, resp.data))
            self.assertEqual(resp.data.get("status"), target, target)
        with schema_context(SCHEMA):
            order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CANCELLED)

    def test_reserved_prefix_refused_on_wallet_lanes(self):
        from rest_framework.test import force_authenticate

        from menu.views import (
            CustomerLoyaltyRedeemView, OwnerWalletChargeView,
            OwnerWalletTopupView)

        owner = self._owner()
        key = "voiditem:x"
        # Loyalty redeem (customer principal).
        req = self.factory.post(
            "/api/customer/loyalty/redeem/",
            {"points": 100, "idempotency_key": key}, format="json")
        force_authenticate(req, user=self.customer)
        req.tenant = self.tenant_row
        with schema_context(SCHEMA):
            resp = CustomerLoyaltyRedeemView.as_view()(req)
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(
            resp.data.get("code"), "reserved_idempotency_key", resp.data)
        # Owner wallet charge.
        req = self.factory.post(
            "/api/owner/wallet/charge/",
            {"amount": "10.00", "idempotency_key": key},
            format="json")
        force_authenticate(req, user=owner)
        req.tenant = self.tenant_row
        with schema_context(SCHEMA):
            resp = OwnerWalletChargeView.as_view()(req)
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(
            resp.data.get("code"), "reserved_idempotency_key", resp.data)
        # Owner wallet topup.
        req = self.factory.post(
            "/api/owner/wallet/topup/",
            {"amount": "10.00", "idempotency_key": key},
            format="json")
        force_authenticate(req, user=owner)
        req.tenant = self.tenant_row
        with schema_context(SCHEMA):
            resp = OwnerWalletTopupView.as_view()(req)
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(
            resp.data.get("code"), "reserved_idempotency_key", resp.data)
