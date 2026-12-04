"""W11-C (with-PG): seat-split allocation (R11-M3) + void commission on
comped items (R11-M5), on real Postgres.

Companion to test_r11_wave_c.py (pure unit tests of the allocation helper).
This file proves the real chain end-to-end: the seat split bills each seat
its share of the order total (not its food subtotal), both seats settle and
the order flips PAID with nothing left over; and a void after a comp leaves
commission at 0.00 because the comped line no longer counts in the base.

Real-DB TransactionTestCase (skips without Postgres, like the MFA B tests):
a tenant schema is created in setUpClass and dropped in tearDownClass
(BranchSliceTests pattern); _fixture_teardown is overridden because the
stock TRUNCATE cannot run while the tenant schema exists.

Public-schema rows (Customer, User) are NEVER deleted in this suite:
deleting them triggers Django's collector across the tenant/public
boundary (menu_loyaltytransaction has no public-schema table). They
cannot leak between tests - users use per-run-unique usernames - and the
test DB is discarded after the run.
"""
import uuid
from decimal import Decimal

import pytest
from django.core.cache import cache
from django.db import connection
from django.test import TransactionTestCase
from django.utils import timezone
from django_tenants.utils import schema_context
from rest_framework.test import APIRequestFactory, force_authenticate

import _dbprobe

_DB_AVAILABLE = _dbprobe.db_available()

SCHEMA = "r11_wave_c"


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class WaveCPgTests(TransactionTestCase):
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
            name="R11 wave C plan", code="r11-wave-c")
        tenant = Tenant(
            schema_name=SCHEMA,
            name="R11 Wave C Tenant",
            slug="r11-wave-c",
            plan=cls._plan,
        )
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant

        from tenancy.models import Profile

        Profile.objects.get_or_create(
            tenant=tenant, defaults={"timezone": "UTC"})
        Profile.objects.filter(tenant=tenant).update(timezone="UTC")

        from accounts.models import User

        _suffix = uuid.uuid4().hex[:8]
        cls.owner = User.objects.create_user(
            username=f"r11-wave-c-owner-{_suffix}", password="pw12345678",
            role=User.Roles.TENANT_OWNER, tenant=tenant,
        )

    @classmethod
    def tearDownClass(cls):
        try:
            from tenancy.models import Plan

            with connection.cursor() as cur:
                cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
            cls.tenant_row.delete()
            Plan.objects.filter(code="r11-wave-c").delete()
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
                name="R11 Wave C", slug="main",
                is_default=True, is_active=True,
            )

    # -- helpers -----------------------------------------------------------

    def _call(self, view, method, url, body, user, **kwargs):
        req = getattr(self.factory, method)(url, body or {}, format="json")
        force_authenticate(req, user=user)
        req.tenant = self.tenant_row
        with schema_context(SCHEMA):
            return view.as_view()(req, **kwargs)

    def _make_order(self, number, total, *, status="pending",
                    payment_status="unpaid", source="direct",
                    promo="0", loyalty="0", tip="0", fee="0",
                    commission_rate="0", commission="0"):
        from menu.models import Order

        with schema_context(SCHEMA):
            order = Order.objects.create(
                order_number=number,
                source=(Order.Source.MARKETPLACE if source == "marketplace"
                        else Order.Source.DIRECT),
                status=status,
                payment_status=payment_status,
                customer_name="R11 Tester",
                total=Decimal(total),
                wallet_amount_paid=Decimal("0"),
                redeemed_loyalty_points=0,
                promotion_discount=Decimal(promo),
                loyalty_discount=Decimal(loyalty),
                tip_amount=Decimal(tip),
                delivery_fee=Decimal(fee),
                commission_amount=Decimal(commission),
                commission_rate_applied=Decimal(commission_rate),
                currency="MAD",
                branch=self._branch,
                fulfillment_type=Order.FulfillmentType.TABLE,
            )
            Order.objects.filter(pk=order.pk).update(
                status_updated_at=timezone.now())
            return order

    def _make_item(self, order, dish, subtotal, *, seat=0, **flags):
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
                **flags,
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
        self.assertEqual(resp.status_code, 200, resp.data)
        return {s["seat"]: s for s in resp.data["seats"]}

    def _comp(self, order, item, reason="wrong dish"):
        from menu.views import StaffCompOrderItemView

        resp = self._call(
            StaffCompOrderItemView, "post",
            f"/api/staff/orders/{order.id}/items/{item.id}/comp/",
            {"reason": reason}, self.owner,
            order_id=order.id, item_id=item.id)
        self.assertEqual(resp.status_code, 200, resp.data)
        return resp

    def _void(self, order, item, reason="wrong dish"):
        from menu.views import StaffVoidOrderItemView

        resp = self._call(
            StaffVoidOrderItemView, "post",
            f"/api/staff/orders/{order.id}/items/{item.id}/void/",
            {"reason": reason}, self.owner,
            order_id=order.id, item_id=item.id)
        self.assertEqual(resp.status_code, 200, resp.data)
        return resp

    def _pay_cash(self, order, amount, key):
        from menu.views import StaffOrderPaymentView

        resp = self._call(
            StaffOrderPaymentView, "post",
            f"/api/staff/orders/{order.id}/payments/",
            {"method": "cash", "amount": str(amount),
             "idempotency_key": key},
            self.owner, order_id=order.id)
        # The view returns 201 Created for a recorded leg.
        self.assertIn(resp.status_code, (200, 201), resp.data)
        return resp

    # -- R11-M3: seat-split allocation --------------------------------------

    def test_chain_a_promo_split_settles_paid(self):
        """Chain A: 2x30 food, promo -10, tip 0 -> seat payables 25.00 +
        25.00 (food subtotals stay 30.00), sum == order total 50.00; both
        cash legs settle and the order flips PAID."""
        from menu.models import Order

        order = self._make_order("ORD-R11-M3A", "50.00", promo="10.00")
        self._make_item(order, 1, "30.00", seat=1)
        self._make_item(order, 2, "30.00", seat=2)
        seats = self._seat_split(order)
        self.assertEqual(seats[1]["subtotal"], "30.00")
        self.assertEqual(seats[2]["subtotal"], "30.00")
        self.assertEqual(seats[1]["payable"], "25.00")
        self.assertEqual(seats[2]["payable"], "25.00")
        self.assertEqual(
            Decimal(seats[1]["payable"]) + Decimal(seats[2]["payable"]),
            Decimal("50.00"))

        self._pay_cash(order, "25.00", "r11-m3a-seat1")
        self._pay_cash(order, "25.00", "r11-m3a-seat2")
        self.assertEqual(
            self._refetch_order(order.id).payment_status,
            Order.PaymentStatus.PAID)

    def test_chain_b_ui_leg_settles_paid(self):
        """Chain B (the UI-leg order): food 130, promo -10, tip +13 ->
        payables 66.50 + 66.50, sum == 133.00; both settle, order PAID."""
        from menu.models import Order

        order = self._make_order(
            "ORD-R11-M3B", "133.00", promo="10.00", tip="13.00")
        self._make_item(order, 1, "65.00", seat=1)
        self._make_item(order, 2, "65.00", seat=2)
        seats = self._seat_split(order)
        self.assertEqual(seats[1]["payable"], "66.50")
        self.assertEqual(seats[2]["payable"], "66.50")
        self.assertEqual(
            Decimal(seats[1]["payable"]) + Decimal(seats[2]["payable"]),
            Decimal("133.00"))

        self._pay_cash(order, "66.50", "r11-m3b-seat1")
        self._pay_cash(order, "66.50", "r11-m3b-seat2")
        self.assertEqual(
            self._refetch_order(order.id).payment_status,
            Order.PaymentStatus.PAID)

    def test_largest_seat_takes_rounding_remainder(self):
        """Food 10/40/10, promo 7, total 53: seats 1 and 3 quantize to
        8.83; the largest seat (seat 2) takes 35.34 so the sum is exactly
        53.00 -- the remainder follows the largest seat, not the first."""
        order = self._make_order("ORD-R11-M3C", "53.00", promo="7.00")
        self._make_item(order, 1, "10.00", seat=1)
        self._make_item(order, 2, "40.00", seat=2)
        self._make_item(order, 3, "10.00", seat=3)
        seats = self._seat_split(order)
        self.assertEqual(seats[1]["payable"], "8.83")
        self.assertEqual(seats[2]["payable"], "35.34")
        self.assertEqual(seats[3]["payable"], "8.83")
        self.assertEqual(
            sum(Decimal(s["payable"]) for s in seats.values()),
            Decimal("53.00"))

    def test_tie_remainder_goes_to_lowest_seat(self):
        """Food 10/10/10, promo 10, total 20: two seats quantize to 6.67
        and the tied-largest seat with the lowest number (seat 1) takes
        6.66. Sum is exactly 20.00."""
        order = self._make_order("ORD-R11-M3D", "20.00", promo="10.00")
        self._make_item(order, 1, "10.00", seat=1)
        self._make_item(order, 2, "10.00", seat=2)
        self._make_item(order, 3, "10.00", seat=3)
        seats = self._seat_split(order)
        self.assertEqual(seats[1]["payable"], "6.66")
        self.assertEqual(seats[2]["payable"], "6.67")
        self.assertEqual(seats[3]["payable"], "6.67")
        self.assertEqual(
            sum(Decimal(s["payable"]) for s in seats.values()),
            Decimal("20.00"))

    def test_no_adjustments_payable_equals_subtotal(self):
        """Regression: with no promo/tip, payable == subtotal per seat."""
        order = self._make_order("ORD-R11-M3E", "100.00")
        self._make_item(order, 1, "40.00", seat=1)
        self._make_item(order, 2, "60.00", seat=2)
        seats = self._seat_split(order)
        self.assertEqual(seats[1]["payable"], "40.00")
        self.assertEqual(seats[2]["payable"], "60.00")

    # -- R11-M5: void commission on comped items ----------------------------

    def test_void_commission_excludes_comped_items(self):
        """Marketplace order, rate 10%, food 100 (comp 60 + void 40),
        commission 10.00. Comp the 60 -> commission 4.00 (base 40).
        Void the 40 -> commission 0.00: the comped line must not count
        in the void's base. Old code recomputed from non-voided only
        (comped 60 still counted) and left 6.00."""
        order = self._make_order(
            "ORD-R11-M5A", "100.00", source="marketplace",
            commission_rate="0.10", commission="10.00")
        comp_item = self._make_item(order, 1, "60.00", seat=1)
        void_item = self._make_item(order, 2, "40.00", seat=2)

        self._comp(order, comp_item)
        self.assertEqual(
            self._refetch_order(order.id).commission_amount, Decimal("4.00"))

        self._void(order, void_item)
        refreshed = self._refetch_order(order.id)
        self.assertEqual(refreshed.commission_amount, Decimal("0.00"))
        self.assertEqual(refreshed.total, Decimal("0.00"))

    def test_void_commission_unchanged_without_comped_items(self):
        """Regression: void with no comped items -> commission follows the
        remaining food exactly (100 -> void 40 -> base 60 -> 6.00)."""
        order = self._make_order(
            "ORD-R11-M5B", "100.00", source="marketplace",
            commission_rate="0.10", commission="10.00")
        self._make_item(order, 1, "60.00", seat=1)
        void_item = self._make_item(order, 2, "40.00", seat=2)

        self._void(order, void_item)
        refreshed = self._refetch_order(order.id)
        self.assertEqual(refreshed.commission_amount, Decimal("6.00"))
        self.assertEqual(refreshed.total, Decimal("60.00"))
