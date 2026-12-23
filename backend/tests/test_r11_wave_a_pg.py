"""W11-A (with-PG): R11-M1 staff-list net outstanding + R11-01 mark-paid
accepts an optional cash amount, on real Postgres.

Companion to test_r11_wave_a.py (mocked view calls). This file proves the
real chain end-to-end: the staff list row carries the net outstanding for
the R9-01 order, and mark-paid records the owner's cash remainder leg and
settles (or 409s overpay_cash and records nothing).

Real-DB TransactionTestCase (skips without Postgres, like the MFA B tests):
a tenant schema is created in setUpClass and dropped in tearDownClass
(BranchSliceTests pattern); _fixture_teardown is overridden because the
stock TRUNCATE cannot run while the tenant schema exists.

Public-schema rows (Customer, User) are NEVER deleted in this suite:
deleting them triggers Django's collector across the tenant/public
boundary (menu_loyaltytransaction has no public-schema table). They
cannot leak between tests — users use per-run-unique usernames, customers
per-run-unique phones — and the test DB is discarded after the run.
"""
import itertools
import uuid
from decimal import Decimal

import pytest
from django.core.cache import cache
from django.db import connection
from django.test import TransactionTestCase
from django_tenants.utils import schema_context
from rest_framework.test import APIRequestFactory, force_authenticate

import _dbprobe

_DB_AVAILABLE = _dbprobe.db_available()

SCHEMA = "r11_wave_a"

# Phone base 601020010 — reserved for this file. The 600910010 base belongs
# to test_r10_money_reads.py, 600920010 to
# test_r10_owner_clock_in_gate_pg.py, 600930010 to
# test_r10_money_leftovers_pg.py, 600940010 to test_r10_delivery_deadends_pg.py,
# 600950010 to test_r10_tzdata_pg.py, 600960010 to
# test_r10_pos_leftovers_pg.py, 600970010 to the TEST seed, 600980010 to
# test_recompute_faketenant_pg.py, 600990010 to the seed-fixes suite,
# 601000010 to the seed-fixes-2 suite, 601010010 to test_g5d4_gap5_d4_pg.py.
# Sharing a base collides on the public-schema Customer phone unique
# constraint when both files run in one pytest process (TransactionTestCase
# rows persist across files in the run).
_phone_seq = itertools.count(601020010)


def _uphone():
    return "+212" + str(next(_phone_seq))


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class WaveAPgTests(TransactionTestCase):
    def _fixture_teardown(self):
        # See BranchSliceTests / test_r10_money_reads.py: the stock
        # TransactionTestCase teardown flush (TRUNCATE) cannot run while
        # this suite's real tenant schema exists. The suite cleans up
        # after itself deterministically instead.
        pass

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from tenancy.models import Plan, Tenant

        # Defensive: a previous crashed run may have left the schema/row.
        with connection.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
        Tenant.objects.filter(schema_name=SCHEMA).delete()
        cls._plan = Plan.objects.create(
            name="R11 wave A plan", code="r11-wave-a")
        tenant = Tenant(
            schema_name=SCHEMA,
            name="R11 Wave A Tenant",
            slug="r11-wave-a",
            plan=cls._plan,
        )
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant

        from accounts.models import User

        _suffix = uuid.uuid4().hex[:8]
        cls.owner = User.objects.create_user(
            username=f"r11-wave-a-owner-{_suffix}", password="pw12345678",
            role=User.Roles.TENANT_OWNER, tenant=tenant,
        )

    @classmethod
    def tearDownClass(cls):
        try:
            from tenancy.models import Plan

            with connection.cursor() as cur:
                cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
            cls.tenant_row.delete()
            Plan.objects.filter(code="r11-wave-a").delete()
        finally:
            super().tearDownClass()

    def setUp(self):
        super().setUp()
        cache.clear()
        self.factory = APIRequestFactory()
        with schema_context(SCHEMA):
            from menu.models import Branch, Order, OrderItem, OrderPayment

            OrderPayment.objects.all().delete()
            OrderItem.objects.all().delete()
            Order.objects.all().delete()
            Branch.objects.all().delete()
            self._branch = Branch.objects.create(
                name="R11 Wave A", slug="main",
                is_default=True, is_active=True,
            )

    # ── helpers ───────────────────────────────────────────────────────────

    def _call(self, view, method, url, body, user, **kwargs):
        req = getattr(self.factory, method)(url, body or {}, format="json")
        force_authenticate(req, user=user)
        req.tenant = self.tenant_row
        with schema_context(SCHEMA):
            return view.as_view()(req, **kwargs)

    def _make_customer(self):
        from accounts.models import Customer

        return Customer.objects.create(
            name="R11", wallet_balance=Decimal("0"),
            phone=_uphone(), phone_verified=True,
            loyalty_points=0,
        )

    def _make_order(self, number, total, *, wallet_paid="0", customer=None,
                    status="pending", payment_status="unpaid"):
        from menu.models import Order

        with schema_context(SCHEMA):
            return Order.objects.create(
                order_number=number,
                source=Order.Source.DIRECT,
                status=status,
                payment_status=payment_status,
                customer=customer,
                customer_name="R11 Tester",
                total=Decimal(total),
                wallet_amount_paid=Decimal(wallet_paid),
                redeemed_loyalty_points=0,
                loyalty_discount=Decimal("0.00"),
                delivery_fee=Decimal("0.00"),
                commission_amount=Decimal("0.00"),
                commission_rate_applied=Decimal("0.00"),
                currency="MAD",
                branch=self._branch,
                fulfillment_type=Order.FulfillmentType.TABLE,
            )

    def _make_item(self, order, dish, subtotal):
        from menu.models import OrderItem

        with schema_context(SCHEMA):
            return OrderItem.objects.create(
                order=order,
                dish_slug=f"dish-{dish}",
                dish_name=f"Dish {dish}",
                unit_price=Decimal(subtotal),
                qty=1,
                subtotal=Decimal(subtotal),
                seat=0,
            )

    def _add_ledger(self, order, *, wallet="0", cash="0"):
        from menu.models import OrderPayment

        with schema_context(SCHEMA):
            if Decimal(wallet) > 0:
                OrderPayment.objects.create(
                    order=order, method=OrderPayment.Method.WALLET,
                    amount=Decimal(wallet), recorded_by_name="Sam",
                )
            if Decimal(cash) > 0:
                OrderPayment.objects.create(
                    order=order, method=OrderPayment.Method.CASH,
                    amount=Decimal(cash), recorded_by_name="Sam",
                )

    def _add_void_refund(self, order_number, amount, *, prefix="voiditem:"):
        from accounts.models import WalletTransaction

        customer = self._make_customer()
        return WalletTransaction.objects.create(
            customer=customer, type=WalletTransaction.Type.REFUND,
            amount=Decimal(amount), reference=order_number,
            tenant_id=self.tenant_row.id,
            idempotency_key=f"{prefix}{SCHEMA}:{uuid.uuid4().hex[:12]}",
            balance_after=Decimal(amount),
        )

    def _staff_list_rows(self):
        from menu.views import StaffOrderListView

        req = self.factory.get("/api/staff/orders/")
        force_authenticate(req, user=self.owner)
        req.tenant = self.tenant_row
        with schema_context(SCHEMA):
            resp = StaffOrderListView.as_view()(req)
        self.assertEqual(resp.status_code, 200)
        return {r["order_number"]: r for r in resp.data["results"]}

    # ── R11-M1: staff list rows carry the net outstanding ────────────────

    def test_staff_list_row_outstanding_is_net_r9_01(self):
        """R9-01 order on the real board: ledger WALLET 20 + CASH 80,
        counter 0 after the void, void refund 20, total 90 → the list row
        carries outstanding 10.00 (the pack's BE test)."""
        order = self._make_order("ORD-R11-B1", "90.00", wallet_paid="0")
        self._make_item(order, "a", "90.00")
        self._add_ledger(order, wallet="20.00", cash="80.00")
        self._add_void_refund("ORD-R11-B1", "20.00")
        rows = self._staff_list_rows()
        self.assertEqual(rows["ORD-R11-B1"]["outstanding"], "10.00")
        self.assertEqual(rows["ORD-R11-B1"]["amount_paid"], "100.00")

    def test_staff_list_row_no_payment_outstanding_is_total(self):
        """Regression: a tab with no payment at all still owes its total."""
        order = self._make_order("ORD-R11-B2", "45.00")
        self._make_item(order, "a", "45.00")
        rows = self._staff_list_rows()
        self.assertEqual(rows["ORD-R11-B2"]["outstanding"], "45.00")
        self.assertEqual(rows["ORD-R11-B2"]["amount_paid"], "0.00")

    # ── R11-01: mark-paid accepts an optional cash amount ────────────────

    def _wallet_partial_order(self, number):
        """Order 100 with a 40 split-bill wallet payment (ledger WALLET row
        + wallet_amount_paid counter, as the waiter sheet writes it)."""
        order = self._make_order(number, "100.00", wallet_paid="40.00")
        self._make_item(order, "a", "100.00")
        self._add_ledger(order, wallet="40.00")
        return order

    def test_mark_paid_records_cash_remainder_and_settles(self):
        """Order 100, wallet-pay 40 → POST mark-paid {cash_amount: 60} →
        200, payment_status paid, cash_recorded 60.00, and a real CASH
        OrderPayment leg for 60.00 exists (the pack's BE test)."""
        from menu.views import OwnerOrderMarkPaidView

        order = self._wallet_partial_order("ORD-R11-B3")
        resp = self._call(
            OwnerOrderMarkPaidView, "post",
            f"/api/owner/orders/{order.id}/mark-paid/",
            {"cash_amount": "60.00", "idempotency_key": "r11pg-mp-60"}, self.owner, order_id=order.id)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["payment_status"], "paid")
        self.assertEqual(resp.data["cash_recorded"], "60.00")
        from menu.models import Order, OrderPayment

        with schema_context(SCHEMA):
            fresh = Order.objects.get(pk=order.id)
            self.assertEqual(fresh.payment_status, "paid")
            leg = OrderPayment.objects.filter(
                order=fresh, method=OrderPayment.Method.CASH,
                amount=Decimal("60.00"))
            self.assertEqual(leg.count(), 1)
            self.assertEqual(leg.first().note, "Cash collected at owner mark-paid")

    def test_mark_paid_cash_overpay_409s_and_records_nothing(self):
        """Collecting 100 cash after a 40 wallet payment still 409s
        overpay_cash — and writes no CASH leg, leaving the order unpaid."""
        from menu.views import OwnerOrderMarkPaidView

        order = self._wallet_partial_order("ORD-R11-B4")
        resp = self._call(
            OwnerOrderMarkPaidView, "post",
            f"/api/owner/orders/{order.id}/mark-paid/",
            {"cash_amount": "100.00", "idempotency_key": "r11pg-mp-100"}, self.owner, order_id=order.id)
        self.assertEqual(resp.status_code, 409, resp.data)
        self.assertEqual(resp.data["code"], "overpay_cash")
        self.assertEqual(resp.data["overpay_cash"], "40.00")
        from menu.models import Order, OrderPayment

        with schema_context(SCHEMA):
            fresh = Order.objects.get(pk=order.id)
            self.assertEqual(fresh.payment_status, "unpaid")
            self.assertFalse(OrderPayment.objects.filter(
                order=fresh, method=OrderPayment.Method.CASH).exists())
