"""W10-F money leftovers (with-PG): M4, M5, R10-08, R10-09 on real Postgres.

Companion to test_r10_money_leftovers.py (mocked view calls). This file
proves the real chain end-to-end: the net-collected figure on real ledger +
refund rows, a real void/comp-all restoring redeemed points through the
actual views, a real charge sync deferring on an unreadable outstanding
and applying on retry, and the real owner list outstanding.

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
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.core.cache import cache
from django.db import connection
from django.test import TransactionTestCase
from django.utils import timezone
from django_tenants.utils import schema_context
from rest_framework.test import APIRequestFactory, force_authenticate

import _dbprobe

_DB_AVAILABLE = _dbprobe.db_available()

SCHEMA = "r10_money_leftovers"

# Phone base 600930010 — reserved for this file. The 600910010 base belongs
# to test_r10_money_reads.py and 600920010 to
# test_r10_owner_clock_in_gate_pg.py; sharing a base collides on the
# public-schema Customer phone unique constraint when both files run in one
# pytest process (TransactionTestCase rows persist across files in the run).
_phone_seq = itertools.count(600930010)


def _uphone():
    return "+212" + str(next(_phone_seq))


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class MoneyLeftoversPgTests(TransactionTestCase):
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
            name="R10 money leftovers plan", code="r10-money-leftovers")
        tenant = Tenant(
            schema_name=SCHEMA,
            name="R10 Money Leftovers Tenant",
            slug="r10-money-leftovers",
            plan=cls._plan,
        )
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant

        from accounts.models import User

        _suffix = uuid.uuid4().hex[:8]
        cls.owner = User.objects.create_user(
            username=f"r10-leftovers-owner-{_suffix}", password="test-pass-123",
            role=User.Roles.TENANT_OWNER, tenant=tenant,
        )

    @classmethod
    def tearDownClass(cls):
        try:
            from tenancy.models import Plan

            with connection.cursor() as cur:
                cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
            cls.tenant_row.delete()
            Plan.objects.filter(code="r10-money-leftovers").delete()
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
                name="R10 Money Leftovers", slug="main",
                is_default=True, is_active=True,
            )

    # ── helpers ───────────────────────────────────────────────────────────

    def _call(self, view, method, url, body, user, **kwargs):
        req = getattr(self.factory, method)(url, body or {}, format="json")
        force_authenticate(req, user=user)
        req.tenant = self.tenant_row
        with schema_context(SCHEMA):
            return view.as_view()(req, **kwargs)

    def _make_customer(self, *, loyalty_points=0):
        from accounts.models import Customer

        return Customer.objects.create(
            name="R10", wallet_balance=Decimal("0"),
            phone=_uphone(), phone_verified=True,
            loyalty_points=loyalty_points,
        )

    def _make_order(self, number, total, *, wallet_paid="0", customer=None,
                    redeemed=0, discount="0.00",
                    status="pending", payment_status="unpaid"):
        from menu.models import Order

        with schema_context(SCHEMA):
            return Order.objects.create(
                order_number=number,
                source=Order.Source.DIRECT,
                status=status,
                payment_status=payment_status,
                customer=customer,
                customer_name="R10 Tester",
                total=Decimal(total),
                wallet_amount_paid=Decimal(wallet_paid),
                redeemed_loyalty_points=redeemed,
                loyalty_discount=Decimal(discount),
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

    def _refetch_order(self, order_id):
        from menu.models import Order

        with schema_context(SCHEMA):
            return Order.objects.get(pk=order_id)

    def _refetch_customer(self, customer_id):
        from accounts.models import Customer

        return Customer.objects.get(pk=customer_id)

    def _net(self, order):
        from menu.views import _order_collected_net

        with schema_context(SCHEMA):
            return _order_collected_net(order, self.tenant_row.id)

    def _void(self, order, item):
        from menu.views import StaffVoidOrderItemView

        resp = self._call(
            StaffVoidOrderItemView, "post",
            f"/api/staff/orders/{order.id}/items/{item.id}/void/",
            {"reason": "wrong dish"}, self.owner,
            order_id=order.id, item_id=item.id)
        self.assertEqual(resp.status_code, 200)
        return resp

    def _comp(self, order, item):
        from menu.views import StaffCompOrderItemView

        resp = self._call(
            StaffCompOrderItemView, "post",
            f"/api/staff/orders/{order.id}/items/{item.id}/comp/",
            {"reason": "on the house"}, self.owner,
            order_id=order.id, item_id=item.id)
        self.assertEqual(resp.status_code, 200)
        return resp

    # ── R10-08: net collected on real rows ────────────────────────────────

    def test_mixed_order_net_is_40(self):
        order = self._make_order("ORD-R10-F1", "80.00", wallet_paid="40.00")
        self._add_ledger(order, wallet="20.00")
        self._add_void_refund("ORD-R10-F1", "60.00")
        self.assertEqual(self._net(order), Decimal("40"))

    def test_legacy_order_net_is_50(self):
        order = self._make_order("ORD-R10-F2", "50.00", wallet_paid="50.00")
        self._add_void_refund("ORD-R10-F2", "50.00")
        self.assertEqual(self._net(order), Decimal("50"))

    def test_current_ledger_order_net_unchanged(self):
        """Regression: ledger WALLET 100, counter 50, refund 50 → 50, exactly
        as the old gross-minus-refunds formula gave."""
        order = self._make_order("ORD-R10-F3", "100.00", wallet_paid="50.00")
        self._add_ledger(order, wallet="100.00")
        self._add_void_refund("ORD-R10-F3", "50.00")
        self.assertEqual(self._net(order), Decimal("50"))

    # ── M5: real void/comp-all restores redeemed points ───────────────────

    def test_void_all_restores_redeemed_points(self):
        """M5 (PG): order 100 with 40 redeemed (balance 60); void the only
        item through the real view → total 0, balance 100, figures 0."""
        cust = self._make_customer(loyalty_points=60)
        order = self._make_order("ORD-R10-F4", "60.00", customer=cust,
                                 redeemed=40, discount="40.00")
        item = self._make_item(order, 1, "100.00")
        self._void(order, item)
        fresh = self._refetch_order(order.id)
        self.assertEqual(fresh.total, Decimal("0.00"))
        self.assertEqual(fresh.redeemed_loyalty_points, 0)
        self.assertEqual(fresh.loyalty_discount, Decimal("0.00"))
        self.assertEqual(
            self._refetch_customer(cust.id).loyalty_points, 100)

    def test_comp_all_restores_redeemed_points(self):
        cust = self._make_customer(loyalty_points=60)
        order = self._make_order("ORD-R10-F5", "60.00", customer=cust,
                                 redeemed=40, discount="40.00")
        item = self._make_item(order, 1, "100.00")
        self._comp(order, item)
        fresh = self._refetch_order(order.id)
        self.assertEqual(fresh.total, Decimal("0.00"))
        self.assertEqual(fresh.redeemed_loyalty_points, 0)
        self.assertEqual(fresh.loyalty_discount, Decimal("0.00"))
        self.assertEqual(
            self._refetch_customer(cust.id).loyalty_points, 100)

    def test_partial_void_keeps_redemption(self):
        """M5 control (PG): void one of two items → discount + redeemed
        figure untouched, balance untouched."""
        cust = self._make_customer(loyalty_points=60)
        order = self._make_order("ORD-R10-F6", "60.00", customer=cust,
                                 redeemed=40, discount="40.00")
        i1 = self._make_item(order, 1, "50.00")
        self._make_item(order, 2, "50.00")
        self._void(order, i1)
        fresh = self._refetch_order(order.id)
        self.assertEqual(fresh.total, Decimal("10.00"))
        self.assertEqual(fresh.redeemed_loyalty_points, 40)
        self.assertEqual(fresh.loyalty_discount, Decimal("40.00"))
        self.assertEqual(
            self._refetch_customer(cust.id).loyalty_points, 60)

    # ── M4: real sync defers on unreadable outstanding, applies on retry ──

    def _make_charge_request(self, order_number, amount, customer):
        from accounts.models import WalletChargeRequest

        return WalletChargeRequest.objects.create(
            customer=customer, tenant_id=self.tenant_row.id,
            restaurant_name="R10", amount=Decimal(amount),
            order_number=order_number, status=WalletChargeRequest.Status.CHARGED,
            bill_synced=False, wallet_tx_id=55,
            idempotency_key=f"r10f-{uuid.uuid4().hex[:12]}",
            expires_at=timezone.now() + timedelta(hours=1),
        )

    def test_sync_defers_on_unreadable_outstanding_then_applies(self):
        """M4 (PG): stub the net read to raise → nothing applied, request
        stays unsynced; healthy retry → the 40 charge lands on the bill."""
        from menu.views import _sync_charged_request_bills

        cust = self._make_customer()
        order = self._make_order("ORD-R10-F7", "50.00")
        cr = self._make_charge_request("ORD-R10-F7", "40.00", cust)
        with schema_context(SCHEMA):
            with patch("menu.views._order_collected_net",
                       side_effect=Exception("ledger down")):
                applied = _sync_charged_request_bills(
                    self.tenant_row.id, ["ORD-R10-F7"])
            self.assertEqual(applied, {})
            from accounts.models import WalletChargeRequest
            self.assertFalse(
                WalletChargeRequest.objects.get(pk=cr.pk).bill_synced)
            fresh = self._refetch_order(order.id)
            self.assertEqual(fresh.wallet_amount_paid, Decimal("0"))
            self.assertEqual(fresh.payment_status, "unpaid")
            # Healthy retry applies the charge.
            applied = _sync_charged_request_bills(
                self.tenant_row.id, ["ORD-R10-F7"])
            self.assertEqual(applied, {"ORD-R10-F7": Decimal("40.00")})
            self.assertTrue(
                WalletChargeRequest.objects.get(pk=cr.pk).bill_synced)
            fresh = self._refetch_order(order.id)
            self.assertEqual(fresh.wallet_amount_paid, Decimal("40.00"))
            from menu.models import OrderPayment
            self.assertTrue(OrderPayment.objects.filter(
                order_id=order.id,
                method=OrderPayment.Method.WALLET,
                amount=Decimal("40.00"),
            ).exists())

    def test_sync_healthy_overpay_still_orphan_refunds(self):
        """M4 control (PG): healthy read, charge 60 > outstanding 50 →
        overpay skip + orphan refund, bill untouched."""
        from menu.views import _sync_charged_request_bills

        cust = self._make_customer()
        order = self._make_order("ORD-R10-F8", "50.00")
        cr = self._make_charge_request("ORD-R10-F8", "60.00", cust)
        with schema_context(SCHEMA):
            applied = _sync_charged_request_bills(
                self.tenant_row.id, ["ORD-R10-F8"])
        self.assertEqual(applied, {})
        from accounts.models import WalletChargeRequest, WalletTransaction
        fresh_cr = WalletChargeRequest.objects.get(pk=cr.pk)
        self.assertTrue(fresh_cr.bill_synced)
        self.assertTrue(fresh_cr.charge_refunded)
        self.assertTrue(WalletTransaction.objects.filter(
            customer=cust, type=WalletTransaction.Type.REFUND,
            amount=Decimal("60.00"),
            idempotency_key__startswith="chargeorphan:",
        ).exists())
        fresh = self._refetch_order(order.id)
        self.assertEqual(fresh.wallet_amount_paid, Decimal("0"))

    # ── R10-09: real owner list outstanding ───────────────────────────────

    def test_owner_list_outstanding_is_net(self):
        """R10-09 (PG): mixed append case → 40.00, legacy void case → 0.00,
        plain cash partial → 15.00, through the real list view."""
        from menu.views import OwnerOrderListView

        mixed = self._make_order("ORD-R10-F9", "80.00", wallet_paid="40.00")
        self._add_ledger(mixed, wallet="20.00")
        self._add_void_refund("ORD-R10-F9", "60.00")
        legacy = self._make_order("ORD-R10-FA", "50.00", wallet_paid="50.00")
        self._add_void_refund("ORD-R10-FA", "50.00")
        control = self._make_order("ORD-R10-FB", "25.00")
        self._add_ledger(control, cash="10.00")
        req = self.factory.get("/api/owner/orders/")
        force_authenticate(req, user=self.owner)
        req.tenant = self.tenant_row
        with schema_context(SCHEMA):
            resp = OwnerOrderListView.as_view()(req)
        self.assertEqual(resp.status_code, 200)
        rows = {r["order_number"]: r for r in resp.data["results"]}
        self.assertEqual(rows["ORD-R10-F9"]["outstanding"], "40.00")
        self.assertEqual(rows["ORD-R10-FA"]["outstanding"], "0.00")
        self.assertEqual(rows["ORD-R10-FB"]["outstanding"], "15.00")
