"""W10-C R10-02 (with-PG): comp handling in the seat split, against a real
Postgres tenant schema.

Companion to the no-PG tests in test_seat_level_ordering.py (mocked view
calls). This file proves the real chain end-to-end: comp an item through
StaffCompOrderItemView, then GET the seat split — the comped seat bills
0.00, the other seat is untouched, and order.total agrees (it is the same
_recompute_order_totals predicate on both sides).

Real-DB TransactionTestCase (skips without Postgres, like the MFA B tests
and test_r10_money_reads.py): a tenant schema is created in setUpClass
and dropped in tearDownClass; _fixture_teardown is overridden because the
stock TRUNCATE cannot run while the tenant schema exists.

Public-schema rows (Customer, User) are NEVER deleted in this suite:
deleting them triggers Django's collector across the tenant/public
boundary (menu_loyaltytransaction has no public-schema table). They
cannot leak between tests — users use per-run-unique usernames — and the
test DB is discarded after the run.
"""
import uuid
from decimal import Decimal

import pytest
from django.core.cache import cache
from django.test import TransactionTestCase
from django_tenants.utils import schema_context
from rest_framework.test import APIRequestFactory, force_authenticate

import _dbprobe

_DB_AVAILABLE = _dbprobe.db_available()

SCHEMA = "r10_seat_split_comp"


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class SeatSplitCompPgTests(TransactionTestCase):
    def _fixture_teardown(self):
        # See BranchSliceTests / test_r10_money_reads.py: the stock
        # TransactionTestCase teardown flush (TRUNCATE) cannot run while
        # this suite's real tenant schema exists. The suite cleans up
        # after itself deterministically instead.
        pass

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from django.db import connection
        from tenancy.models import Plan, Tenant

        # Defensive: a previous crashed run may have left the schema/row.
        with connection.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
        Tenant.objects.filter(schema_name=SCHEMA).delete()
        cls._plan = Plan.objects.create(name="R10 seat-split comp plan", code="r10-seat-split-comp")
        tenant = Tenant(
            schema_name=SCHEMA,
            name="R10 Seat-split Comp Tenant",
            slug="r10-seat-split-comp",
            plan=cls._plan,
        )
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant

        from accounts.models import User

        _suffix = uuid.uuid4().hex[:8]
        cls.owner = User.objects.create_user(
            username=f"r10-seatsplit-owner-{_suffix}", password="test-pass-123",
            role=User.Roles.TENANT_OWNER, tenant=tenant,
        )

    @classmethod
    def tearDownClass(cls):
        try:
            from django.db import connection
            from tenancy.models import Plan

            with connection.cursor() as cur:
                cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
            cls.tenant_row.delete()
            Plan.objects.filter(code="r10-seat-split-comp").delete()
        finally:
            super().tearDownClass()

    def setUp(self):
        super().setUp()
        cache.clear()
        self.factory = APIRequestFactory()
        # Tenant-schema cleanup only (see module docstring for why the
        # public-schema rows are never deleted).
        with schema_context(SCHEMA):
            from menu.models import Branch, Order, OrderPayment, Shift, WaiterCall

            OrderPayment.objects.all().delete()
            Order.objects.all().delete()
            Branch.objects.all().delete()
            Shift.objects.all().delete()
            WaiterCall.objects.all().delete()
            self._branch = Branch.objects.create(
                name="R10 Seat-split", slug="main",
                is_default=True, is_active=True,
            )

    # ── helpers ───────────────────────────────────────────────────────────

    def _call(self, view, method, url, body, user, **kwargs):
        req = getattr(self.factory, method)(url, body or {}, format="json")
        force_authenticate(req, user=user)
        req.tenant = self.tenant_row
        with schema_context(SCHEMA):
            return view.as_view()(req, **kwargs)

    def _make_order(self, number, total, *, status="pending"):
        from menu.models import Order

        with schema_context(SCHEMA):
            return Order.objects.create(
                order_number=number,
                source=Order.Source.MARKETPLACE,
                status=status,
                payment_status=Order.PaymentStatus.UNPAID,
                customer_name="R10 Tester",
                total=Decimal(total),
                wallet_amount_paid=Decimal("0"),
                delivery_fee=Decimal("0.00"),
                commission_amount=Decimal("0.00"),
                commission_rate_applied=Decimal("0.00"),
                currency="MAD",
                branch=self._branch,
                fulfillment_type=Order.FulfillmentType.TABLE,
            )

    def _make_item(self, order, dish, subtotal, *, seat=0):
        from menu.models import OrderItem

        with schema_context(SCHEMA):
            return OrderItem.objects.create(
                order=order,
                dish_slug=f"dish-{dish}",
                dish_name=f"Dish {dish}",
                unit_price=Decimal(subtotal),
                qty=1,
                subtotal=Decimal(subtotal),
                seat=seat,
            )

    def _refetch_order(self, order_id):
        from menu.models import Order

        with schema_context(SCHEMA):
            return Order.objects.get(pk=order_id)

    def _seat_split(self, order):
        from menu.views import StaffSeatSplitView

        resp = self._call(
            StaffSeatSplitView, "get",
            f"/api/staff/orders/{order.id}/seat-split/",
            None, self.owner, order_id=order.id)
        self.assertEqual(resp.status_code, 200)
        return {s["seat"]: s for s in resp.data["seats"]}

    def _comp(self, order, item, reason="wrong dish"):
        from menu.views import StaffCompOrderItemView

        resp = self._call(
            StaffCompOrderItemView, "post",
            f"/api/staff/orders/{order.id}/items/{item.id}/comp/",
            {"reason": reason}, self.owner,
            order_id=order.id, item_id=item.id)
        self.assertEqual(resp.status_code, 200)
        return resp

    # ── R10-02 ────────────────────────────────────────────────────────────

    def test_comped_item_excluded_from_seat_total(self):
        """R10-02 (PG): comp the seat-1 40-dish through the real comp view —
        the seat split bills seat 1 at 0.00 (line still listed, is_comped)
        and seat 2 at 60.00; order.total agrees at 60.00."""
        order = self._make_order("ORD-R10-SC1", "100.00")
        i1 = self._make_item(order, 1, "40.00", seat=1)
        i2 = self._make_item(order, 2, "60.00", seat=2)
        self._comp(order, i1)
        seats = self._seat_split(order)
        self.assertEqual(seats[1]["subtotal"], "0.00")
        self.assertEqual(len(seats[1]["items"]), 1)
        self.assertTrue(seats[1]["items"][0]["is_comped"])
        self.assertEqual(seats[2]["subtotal"], "60.00")
        self.assertFalse(seats[2]["items"][0]["is_comped"])
        self.assertEqual(self._refetch_order(order.id).total, Decimal("60.00"))

    def test_split_then_comp_re_split_agrees(self):
        """R10-02 (PG): split first (seat 1 bills 40.00), comp the item,
        re-split — the second split agrees at 0.00."""
        order = self._make_order("ORD-R10-SC2", "40.00")
        item = self._make_item(order, 1, "40.00", seat=1)
        seats = self._seat_split(order)
        self.assertEqual(seats[1]["subtotal"], "40.00")
        self._comp(order, item)
        seats = self._seat_split(order)
        self.assertEqual(seats[1]["subtotal"], "0.00")
        self.assertTrue(seats[1]["items"][0]["is_comped"])

    def test_no_comp_control_unchanged(self):
        """R10-02 control (PG): with no comp, the split is unchanged —
        seat 1 bills 40.00, seat 2 bills 60.00."""
        order = self._make_order("ORD-R10-SC3", "100.00")
        self._make_item(order, 1, "40.00", seat=1)
        self._make_item(order, 2, "60.00", seat=2)
        seats = self._seat_split(order)
        self.assertEqual(seats[1]["subtotal"], "40.00")
        self.assertEqual(seats[2]["subtotal"], "60.00")
