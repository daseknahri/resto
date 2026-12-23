"""Kepoli next31 Track B: staff-pay sub-cent + append claim leak.

Fresh: StaffOrderPaymentView quantized the tender before
validating it, so a sub-cent amount (10.015) silently recorded
10.02 -- cash/card tenders elsewhere refuse sub-cent (next8).
It now refuses 400 bad_amount, no row written.
Carried (next30 residual, staff append claim cache-scoped): a
generic exception inside the append atomic block (not bad-state /
out-of-stock) left the pending claim in cache, so the same-key
retry was refused idempotency_in_progress for 5 minutes even
though the append rolled back. The claim is released on any
exception. Wallet OFF.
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
SCHEMA = "next31_b_" + "x" * 4
_phone = itertools.count(601299994)
_order_seq = itertools.count(1)


@pytest.mark.skipif(not _DB, reason="Postgres not available locally")
class Next31BPgTests(TransactionTestCase):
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
        tenant = Tenant(schema_name=SCHEMA, name="Next31B",
                        slug="next31-b-28", plan=cls._plan)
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
            username=f"n31b-w-{suf}", password="x",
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
            from menu.models import (
                Branch, Category, Dish, OrderItem, OrderPayment,
                Shift, SuperCategory)

            OrderPayment.objects.all().delete()
            OrderItem.objects.all().delete()
            Order.objects.all().delete()
            Shift.objects.all().delete()
            Dish.objects.all().delete()
            Category.objects.all().delete()
            SuperCategory.objects.all().delete()
            Branch.objects.all().delete()
            self.branch = Branch.objects.create(
                name="Next31B", slug="main", is_default=True,
                is_active=True)
            Shift.objects.create(
                user_id=self.waiter.id, user_name="Waiter",
                clock_in=timezone.now())

    def _order(self, status=None, payment_status=None):
        with schema_context(SCHEMA):
            return Order.objects.create(
                order_number=f"N31B-{next(_order_seq):05d}",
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
            username=f"n31b-o-{uuid.uuid4().hex[:8]}",
            password="x",
            role=User.Roles.TENANT_OWNER, tenant=self.tenant_row)


    def test_staff_payment_subcent_refused(self):
        from rest_framework.test import force_authenticate

        from menu.models import OrderPayment
        from menu.views import StaffOrderPaymentView

        with schema_context(SCHEMA):
            order = self._order(
                status=Order.Status.PENDING,
                payment_status=Order.PaymentStatus.UNPAID)
        req = self.factory.post(
            f"/api/staff/orders/{order.id}/payment/",
            {"method": "cash", "amount": "10.015",
             "idempotency_key": "n31b-subcent-1"}, format="json")
        force_authenticate(req, user=self.waiter)
        req.tenant = self.tenant_row
        with schema_context(SCHEMA):
            resp = StaffOrderPaymentView.as_view()(
                req, order_id=order.id)
            rows = OrderPayment.objects.filter(order_id=order.id).count()
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data.get("code"), "bad_amount", resp.data)
        self.assertEqual(rows, 0)

    def test_append_claim_released_on_generic_error(self):
        from unittest import mock

        from rest_framework.test import force_authenticate

        from menu import views as menu_views
        from menu.models import Category, Dish, SuperCategory
        from menu.views import StaffAppendOrderItemsView

        with schema_context(SCHEMA):
            sup = SuperCategory.objects.create(
                name="Food", slug="food", is_published=True)
            cat = Category.objects.create(
                super_category=sup, name="Mains", slug="mains",
                is_published=True)
            Dish.objects.create(
                category=cat, name="Soup", slug="soup",
                price=Decimal("50.00"), currency="MAD",
                is_published=True, is_available=True)
            order = self._order(
                status=Order.Status.CONFIRMED,
                payment_status=Order.PaymentStatus.UNPAID)
            order.fulfillment_type = Order.FulfillmentType.TABLE
            order.total = Decimal("0.00")
            order.save(update_fields=["fulfillment_type", "total"])

        def _append():
            req = self.factory.post(
                f"/api/staff/orders/{order.id}/items/",
                {"items": [{"dish_slug": "soup", "qty": 1}],
                 "idempotency_key": "n31b-append-1"}, format="json")
            force_authenticate(req, user=self.waiter)
            req.tenant = self.tenant_row
            with schema_context(SCHEMA):
                return StaffAppendOrderItemsView.as_view()(
                    req, order_id=order.id)

        with mock.patch.object(
                menu_views, "_recompute_order_totals",
                side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                _append()
        resp = _append()
        self.assertEqual(resp.status_code, 201, getattr(resp, "data", None))
        with schema_context(SCHEMA):
            self.assertEqual(order.items.count(), 1)
