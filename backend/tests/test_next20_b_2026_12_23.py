"""Kepoli next20 Track B: collected/refund drift + refund-due surface.

Fresh: _order_collected_breakdown / _net_collected_from_parts /
_record_cash_refund_for_cancelled_order / _refund_wallet_for_
cancelled_order parsed ledger + wallet money raw -- a NaN ledger row
crashed every settle door (Decimal NaN in max()), a non-finite row
read as fully collected (amount_due 0, bill closes on money that
never arrived) and a cancel minted an infinite refund-due row.
Only finite money counts; finite negative correction rows still net.
Carried (refund-due drawer): cash/card cancel refunds were recorded
as negative ledger rows nobody could see -- the staff order payload
now surfaces refund_due (+ per-method) from the cancelcashrefund
rows so the drawer obligation is visible where staff work.
Wallet OFF (refund paths still guard the ledger).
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
SCHEMA = "next20_b_23"
_phone = itertools.count(601290920)
_order_seq = itertools.count(1)


@pytest.mark.skipif(not _DB, reason="Postgres not available locally")
class Next20BPgTests(TransactionTestCase):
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
        tenant = Tenant(schema_name=SCHEMA, name="Next20B",
                        slug="next20-b-23", plan=cls._plan)
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant
        cls.profile = Profile.objects.create(
            tenant=tenant, phone="+212600000000",
            is_menu_published=True, is_open=True, timezone="UTC",
            cod_enabled=True, cod_min_paid_orders=0,
            cod_max_total=Decimal("1000.00"),
            cod_max_orders_per_customer_per_day=10,
            guest_cod_enabled=True,
            guest_cod_max_total=Decimal("300.00"),
            guest_cod_max_orders_per_phone_per_day=3,
            guest_cod_max_orders_per_ip_per_hour=0,
            guest_cod_duplicate_window_minutes=0,
            guest_cod_no_show_block_threshold=3,
            marketplace_commission_pct=Decimal("0.10"))

        from accounts.models import Customer, User

        suf = uuid.uuid4().hex[:8]
        cls.waiter = User.objects.create_user(
            username=f"n20b-w-{suf}", password="test-pass-123",
            role=User.Roles.TENANT_STAFF, tenant=tenant,
            perm_manage_orders=True, perm_void=True)
        cls.customer = Customer.objects.create(
            phone="+212" + str(next(_phone)), phone_verified=True,
            name="Signed", wallet_balance=Decimal("500.00"),
            loyalty_points=100)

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
        from accounts.models import Customer, WalletTransaction
        from tenancy.models import Profile

        WalletTransaction.objects.filter(customer=self.customer).delete()
        Customer.objects.filter(pk=self.customer.pk).update(
            wallet_balance=Decimal("500.00"), loyalty_points=100,
            is_suspended=False)
        self.customer.refresh_from_db()
        Profile.objects.filter(pk=self.profile.pk).update(
            is_menu_published=True, is_open=True, timezone="UTC",
            business_hours_schedule={})
        self.profile.refresh_from_db()
        with schema_context(SCHEMA):
            from menu.models import (
                Branch, Category, ClosureDate, Dish, DishOption,
                GuestCodPhoneFlag, HappyHour, OptionGroup, OrderItem,
                OrderPayment, Promotion, Rating, SessionParticipant,
                SessionPayment, Shift, SuperCategory, TableLink,
                TableSession,
            )

            for model in (Rating, SessionPayment, SessionParticipant,
                          OrderPayment, OrderItem, Order, TableSession,
                          TableLink, Promotion, DishOption, OptionGroup,
                          HappyHour, Dish, Category, SuperCategory,
                          Shift, Branch, GuestCodPhoneFlag, ClosureDate):
                model.objects.all().delete()
            self.branch = Branch.objects.create(
                name="Next20B", slug="main", is_default=True, is_active=True)
            super_category = SuperCategory.objects.create(
                name="Food", slug="food", is_published=True)
            self.category = Category.objects.create(
                super_category=super_category, name="Mains", slug="mains",
                is_published=True)
            Shift.objects.create(
                user_id=self.waiter.id, user_name="Waiter",
                clock_in=timezone.now())


    def _order(self, total="80.00", **kw):
        defaults = dict(
            order_number=f"N20B-{next(_order_seq):05d}",
            status=Order.Status.PENDING,
            fulfillment_type=Order.FulfillmentType.PICKUP,
            customer_name="Signed",
            customer_phone=self.customer.phone,
            total=Decimal(total), currency="MAD", branch=self.branch)
        defaults.update(kw)
        with schema_context(SCHEMA):
            return Order.objects.create(**defaults)

    def _refresh(self, obj):
        with schema_context(SCHEMA):
            obj.refresh_from_db()
        return obj

    def _drift_payment(self, order, amount, method):
        from django.db import connection
        from menu.models import OrderPayment

        with schema_context(SCHEMA):
            row = OrderPayment.objects.create(
                order=order, amount=Decimal("10.00"), method=method)
            with connection.cursor() as cur:
                cur.execute(
                    "UPDATE menu_orderpayment SET amount = %s::numeric "
                    "WHERE id = %s", [str(amount), row.id])
            row.refresh_from_db()
            return row


    def test_collected_drift_never_crashes_or_reads_paid(self):
        from menu.models import OrderPayment
        from menu.views import (
            _customer_order_amount_due, _net_collected_from_parts,
            _order_collected, _order_collected_net)

        # Pure netting: non-finite parts read 0, finite negatives net.
        self.assertEqual(
            _net_collected_from_parts(
                Decimal("NaN"), Decimal("Infinity"),
                Decimal("NaN"), Decimal("Infinity")),
            Decimal("0"))
        self.assertEqual(
            _net_collected_from_parts(
                Decimal("50.00"), Decimal("0"), Decimal("0"),
                Decimal("0")),
            Decimal("50.00"))

        order = self._order(total="80.00")
        self._drift_payment(order, Decimal("NaN"),
                            OrderPayment.Method.CASH)
        self._drift_payment(order, Decimal("NaN"),
                            OrderPayment.Method.CARD)
        with schema_context(SCHEMA):
            OrderPayment.objects.create(
                order=order, amount=Decimal("30.00"),
                method=OrderPayment.Method.CASH)
            collected = _order_collected(order)
            net = _order_collected_net(order, self.tenant_row.id)
            due = _customer_order_amount_due(order, self.tenant_row.id)
        self.assertEqual(collected, Decimal("30.00"))
        self.assertEqual(net, Decimal("30.00"))
        self.assertEqual(due, Decimal("50.00"))

    def test_cancel_refund_drift_mints_no_infinite_refund(self):
        from menu.models import OrderPayment
        from menu.views import _record_cash_refund_for_cancelled_order

        order = self._order(
            total="80.00", payment_status=Order.PaymentStatus.PAID)
        self._drift_payment(order, Decimal("NaN"),
                            OrderPayment.Method.CASH)
        with schema_context(SCHEMA):
            OrderPayment.objects.create(
                order=order, amount=Decimal("25.00"),
                method=OrderPayment.Method.CARD)
            recorded = _record_cash_refund_for_cancelled_order(
                order, was_paid=True)
            rows = list(OrderPayment.objects.filter(order=order))
        for amount in recorded.values():
            self.assertTrue(amount.is_finite() and amount > 0)
        # Real card 25 + legacy uncovered cash (80 total - 25
        # collected = 55 implied cash); the NaN row itself
        # counts 0, never an infinite refund.
        self.assertEqual(recorded.get(OrderPayment.Method.CARD),
                         Decimal("25.00"))
        self.assertEqual(recorded.get(OrderPayment.Method.CASH),
                         Decimal("55.00"))
        for row in rows:
            if (row.idempotency_key or "").startswith("cancelcashrefund"):
                self.assertTrue(row.amount.is_finite())

    def test_staff_payload_surfaces_refund_due(self):
        from menu.models import OrderPayment
        from menu.views import (
            _record_cash_refund_for_cancelled_order, _staff_order_payload)

        order = self._order(
            total="80.00", status=Order.Status.CANCELLED,
            payment_status=Order.PaymentStatus.PAID)
        with schema_context(SCHEMA):
            OrderPayment.objects.create(
                order=order, amount=Decimal("50.00"),
                method=OrderPayment.Method.CASH)
            OrderPayment.objects.create(
                order=order, amount=Decimal("30.00"),
                method=OrderPayment.Method.CARD)
            _record_cash_refund_for_cancelled_order(order, was_paid=True)
            payload = _staff_order_payload(
                self._refresh(order), self.tenant_row.id)
        self.assertEqual(payload["refund_due"], "80.00")
        self.assertEqual(payload["refund_due_by_method"],
                         {"cash": "50.00", "card": "30.00"})

        clean = self._order(total="10.00")
        with schema_context(SCHEMA):
            payload2 = _staff_order_payload(clean, self.tenant_row.id)
        self.assertEqual(payload2["refund_due"], "0.00")
        self.assertEqual(payload2["refund_due_by_method"], {})
