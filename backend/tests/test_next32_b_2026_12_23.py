"""Kepoli next32 Track B: session-pay + wallet-lane sub-cent.

Fresh: table-session pay_session _money()-rounded a sub-cent
tender (10.015 recorded 10.02, HALF_UP) instead of refusing --
staff-pay refuses sub-cent since next31, cash/card since next8.
Carried (sub-cent family): OwnerWalletCharge/Topup quantized
before validating, so 10.015 silently became 10.02 and JSON
Both lanes now refuse sub-cent/bool/non-finite as invalid
amount (bool/non-finite already refused, pinned). Wallet OFF.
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
SCHEMA = "next32_b_" + "x" * 4
_phone = itertools.count(601299995)
_order_seq = itertools.count(1)


@pytest.mark.skipif(not _DB, reason="Postgres not available locally")
class Next32BPgTests(TransactionTestCase):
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
        tenant = Tenant(schema_name=SCHEMA, name="Next32B",
                        slug="next32-b-28", plan=cls._plan)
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
            username=f"n32b-w-{suf}", password="x",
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
                SessionPayment, Shift, SuperCategory, TableLink,
                TableSession)

            SessionPayment.objects.all().delete()
            OrderPayment.objects.all().delete()
            OrderItem.objects.all().delete()
            Order.objects.all().delete()
            Shift.objects.all().delete()
            Dish.objects.all().delete()
            Category.objects.all().delete()
            SuperCategory.objects.all().delete()
            TableSession.objects.all().delete()
            TableLink.objects.all().delete()
            Branch.objects.all().delete()
            self.branch = Branch.objects.create(
                name="Next32B", slug="main", is_default=True,
                is_active=True)
            Shift.objects.create(
                user_id=self.waiter.id, user_name="Waiter",
                clock_in=timezone.now())

    def _order(self, status=None, payment_status=None):
        with schema_context(SCHEMA):
            return Order.objects.create(
                order_number=f"N32B-{next(_order_seq):05d}",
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
            username=f"n32b-o-{uuid.uuid4().hex[:8]}",
            password="x",
            role=User.Roles.TENANT_OWNER, tenant=self.tenant_row)


    def _table_session_order(self):
        from menu.models import OrderItem, TableLink, TableSession

        with schema_context(SCHEMA):
            table = TableLink.objects.create(label="Table 7", slug="t7")
            session = TableSession.objects.create(
                table=table, status=TableSession.Status.DINING,
                opened_via="qr_round")
            order = self._order(
                status=Order.Status.PENDING,
                payment_status=Order.PaymentStatus.UNPAID)
            order.fulfillment_type = Order.FulfillmentType.TABLE
            order.table_label = table.label
            order.table_slug = table.slug
            order.session = session
            order.confirm_state = Order.ConfirmState.CONFIRMED
            order.save()
            OrderItem.objects.create(
                order=order, dish_slug="tagine", dish_name="Tagine",
                unit_price=Decimal("100.00"), qty=1,
                subtotal=Decimal("100.00"), station="kitchen")
            return session

    def test_session_pay_subcent_refused(self):
        from menu import table_session_service as svc
        from menu.models import SessionPayment

        session = self._table_session_order()
        with schema_context(SCHEMA):
            with self.assertRaises(svc.SessionError) as ctx:
                svc.pay_session(
                    session, method="cash",
                    amount=Decimal("10.015"),
                    idempotency_key="n32b-session-subcent")
            self.assertEqual(ctx.exception.code, "bad_amount")
            self.assertEqual(SessionPayment.objects.count(), 0)
            # A cent-exact tender still records.
            payment, _bill = svc.pay_session(
                session, method="cash", amount=Decimal("10.01"),
                idempotency_key="n32b-session-exact")
            self.assertEqual(payment.amount, Decimal("10.01"))

    def test_wallet_charge_topup_subcent_and_bool_refused(self):
        from django.core import signing
        from rest_framework.test import force_authenticate

        from accounts.views import _WALLET_PAY_SALT
        from menu.views import OwnerWalletChargeView, OwnerWalletTopupView

        from accounts.models import TenantCustomerLink

        TenantCustomerLink.objects.get_or_create(
            tenant_id=self.tenant_row.id, customer=self.customer,
            defaults={"linked_by_user_id": 1})
        owner = self._owner()
        token = signing.dumps(
            {"cid": self.customer.id}, salt=_WALLET_PAY_SALT)
        for amount in ("10.015", True):
            with self.subTest(lane="charge", amount=amount):
                req = self.factory.post(
                    "/api/owner/wallet/charge/",
                    {"token": token, "amount": amount},
                    format="json")
                force_authenticate(req, user=owner)
                req.tenant = self.tenant_row
                with schema_context(SCHEMA):
                    resp = OwnerWalletChargeView.as_view()(req)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(
                    resp.data.get("detail"), "Invalid amount.", resp.data)
            with self.subTest(lane="topup", amount=amount):
                req = self.factory.post(
                    "/api/owner/wallet/topup/",
                    {"amount": amount}, format="json")
                force_authenticate(req, user=owner)
                req.tenant = self.tenant_row
                with schema_context(SCHEMA):
                    resp = OwnerWalletTopupView.as_view()(req)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(
                    resp.data.get("detail"), "Invalid amount.", resp.data)
