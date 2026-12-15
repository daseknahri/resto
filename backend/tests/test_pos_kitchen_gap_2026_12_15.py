"""POS daily-use + kitchen/waiter gap hunt (15 Dec 2026) targeted tests.

Covers:
1. Kitchen-only role was dead: clock-in/out/my-shift and the staff order
   list required perm_manage_orders, and the waiter section gate hid /
   403d claimed-section table tickets for the cook. A kitchen-only staffer
   (incl. one landing on the KDS via PIN switch) can now clock in, read
   the board across sections, and tick items ready -- while payments and
   other manage-orders mutations stay closed.
2. StaffAppendOrderItemsView guards ran on an unlocked read: a settle /
   complete committing during dish resolution let items land on a PAID /
   COMPLETED tab. Re-checked under the order lock; qty capped at 99 like
   place-order; out-of-range seat falls back to unassigned instead of a
   PositiveSmallInteger 500.
3. Void/comp paid-cash guard re-checked under the order lock: a cash
   settle committing between the unlocked guard and the lock no longer
   lets the void/comp shrink a paid tab below the cash collected.
"""
import itertools
import uuid
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.core.cache import cache
from django.test import TransactionTestCase
from django.utils import timezone
from django_tenants.utils import schema_context
from rest_framework.test import APIRequestFactory, force_authenticate

import _dbprobe

_DB_AVAILABLE = _dbprobe.db_available()
SCHEMA = "posk_20261215"
_seq = itertools.count(1)


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class PosKitchenGapPgTests(TransactionTestCase):
    def _fixture_teardown(self):
        pass

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from django.db import connection
        from tenancy.models import Plan, Tenant

        with connection.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
        Tenant.objects.filter(schema_name=SCHEMA).delete()
        cls._plan = Plan.objects.create(
            name="POSK plan", code="posk-20261215")
        tenant = Tenant(
            schema_name=SCHEMA, name="POSK Tenant",
            slug="posk-20261215", plan=cls._plan,
        )
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant

        from accounts.models import User
        from tenancy.models import Profile

        Profile.objects.create(tenant=tenant, auto_accept_orders=True)
        suffix = uuid.uuid4().hex[:8]
        cls.owner = User.objects.create_user(
            username=f"posk-owner-{suffix}", password="posk-pass-12345",
            role=User.Roles.TENANT_OWNER, tenant=tenant)
        cls.kitchen = User.objects.create_user(
            username=f"posk-kitchen-{suffix}", password="posk-pass-12345",
            role=User.Roles.TENANT_STAFF, tenant=tenant,
            perm_manage_orders=False, perm_kitchen=True)
        cls.waiter = User.objects.create_user(
            username=f"posk-waiter-{suffix}", password="posk-pass-12345",
            role=User.Roles.TENANT_STAFF, tenant=tenant,
            perm_manage_orders=True, perm_void=True)

    @classmethod
    def tearDownClass(cls):
        try:
            from django.db import connection
            from tenancy.models import Plan

            with connection.cursor() as cur:
                cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
            cls.tenant_row.delete()
            Plan.objects.filter(code="posk-20261215").delete()
        finally:
            super().tearDownClass()

    def setUp(self):
        super().setUp()
        cache.clear()
        self.factory = APIRequestFactory()
        with schema_context(SCHEMA):
            from menu.models import (
                Branch, Category, Dish, Order, OrderItem, OrderPayment,
                SectionServer, Shift, SuperCategory, TableLink, TableSection,
            )

            OrderPayment.objects.all().delete()
            OrderItem.objects.all().delete()
            Order.objects.all().delete()
            Dish.objects.all().delete()
            Category.objects.all().delete()
            SuperCategory.objects.all().delete()
            SectionServer.objects.all().delete()
            TableLink.objects.all().delete()
            TableSection.objects.all().delete()
            Shift.objects.all().delete()
            Branch.objects.all().delete()
            self._branch = Branch.objects.create(
                name="Main", slug="main", is_default=True, is_active=True)
            sup = SuperCategory.objects.create(name="Food", slug="food")
            cat = Category.objects.create(
                name="Mains", slug="mains", super_category=sup)
            self._dish = Dish.objects.create(
                name="Tagine", slug="tagine", category=cat,
                price=Decimal("50.00"), is_available=True, is_published=True)

    # ── helpers ──────────────────────────────────────────────────────────
    def _call(self, view, method, url, body, user, **kwargs):
        req = getattr(self.factory, method)(url, body or {}, format="json")
        force_authenticate(req, user=user)
        req.tenant = self.tenant_row
        with schema_context(SCHEMA):
            return view.as_view()(req, **kwargs)

    def _order(self, total="50.00", **kw):
        from menu.models import Order, OrderItem

        n = next(_seq)
        defaults = dict(
            order_number=f"ORD-POSK-{n}",
            status=Order.Status.PREPARING,
            payment_status=Order.PaymentStatus.UNPAID,
            fulfillment_type=Order.FulfillmentType.TABLE,
            table_label="T1",
            table_slug="t1",
            total=Decimal(total),
            currency="MAD",
            branch=self._branch,
        )
        defaults.update(kw)
        with schema_context(SCHEMA):
            order = Order.objects.create(**defaults)
            item = OrderItem.objects.create(
                order=order, dish_slug="tagine", dish_name="Tagine",
                unit_price=Decimal("50.00"), qty=1,
                subtotal=Decimal("50.00"))
        return order, item

    def _clock_in(self, user):
        from menu.models import Shift

        with schema_context(SCHEMA):
            return Shift.objects.create(
                user_id=user.id, user_name=user.username,
                clock_in=timezone.now())

    def _claim_section_for_waiter(self):
        """Waiter claims T1's section; the cook is NOT a section server."""
        from menu.models import SectionServer, TableLink, TableSection

        with schema_context(SCHEMA):
            section = TableSection.objects.create(
                name="Terrace", branch=self._branch)
            TableLink.objects.create(
                label="T1", slug="t1", section=section)
            SectionServer.objects.create(
                section=section, user_id=self.waiter.id)

    # ── 1. kitchen-only daily flow ───────────────────────────────────────
    def test_kitchen_only_clock_list_and_item_ready_across_sections(self):
        from menu.views import (
            StaffClockInView, StaffClockOutView, StaffMyShiftView,
            StaffOrderItemReadyView, StaffOrderListView,
        )

        self._claim_section_for_waiter()
        order, item = self._order()

        # Clock-in was 403 (manage_orders required) while every KDS
        # mutation demanded an open shift -- the role could never work.
        resp = self._call(StaffClockInView, "post", "/api/staff/clock-in/",
                          {}, self.kitchen)
        self.assertEqual(resp.status_code, 201, resp.data)
        resp = self._call(StaffMyShiftView, "get", "/api/staff/my-shift/",
                          None, self.kitchen)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertIsNotNone(resp.data)

        # The KDS board read was 403, and the section filter would have
        # hidden this claimed-section ticket anyway.
        resp = self._call(StaffOrderListView, "get", "/api/staff/orders/",
                          None, self.kitchen)
        self.assertEqual(resp.status_code, 200, resp.data)
        rows = resp.data.get("results", resp.data)
        self.assertIn(order.id, [r["id"] for r in rows])

        # Item-ready was section_denied for the cook.
        resp = self._call(
            StaffOrderItemReadyView, "patch",
            f"/api/staff/order-items/{item.id}/ready/",
            {"ready": True}, self.kitchen, item_id=item.id)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertTrue(resp.data["is_ready"])

        resp = self._call(StaffClockOutView, "post", "/api/staff/clock-out/",
                          {}, self.kitchen)
        self.assertEqual(resp.status_code, 200, resp.data)

    def test_kitchen_only_still_cannot_take_payment(self):
        from menu.views import StaffOrderPaymentView

        self._clock_in(self.kitchen)
        order, _item = self._order()
        resp = self._call(
            StaffOrderPaymentView, "post",
            f"/api/staff/orders/{order.id}/payments/",
            {"method": "cash", "amount": "50.00"}, self.kitchen,
            order_id=order.id)
        self.assertEqual(resp.status_code, 403, resp.data)

    def test_waiter_section_gate_unchanged_for_other_waiter(self):
        # A manage-orders waiter outside the claimed section still gets
        # section_denied -- only kitchen-only is exempt.
        from accounts.models import User
        from menu.views import StaffOrderItemReadyView

        self._claim_section_for_waiter()
        _order, item = self._order()
        other = User.objects.create_user(
            username=f"posk-other-{uuid.uuid4().hex[:8]}",
            password="posk-pass-12345", role=User.Roles.TENANT_STAFF,
            tenant=self.tenant_row, perm_manage_orders=True)
        self._clock_in(other)
        resp = self._call(
            StaffOrderItemReadyView, "patch",
            f"/api/staff/order-items/{item.id}/ready/",
            {"ready": True}, other, item_id=item.id)
        self.assertEqual(resp.status_code, 403, resp.data)
        self.assertEqual(resp.data["code"], "section_denied")

    # ── 2. append guards ─────────────────────────────────────────────────
    def test_append_rechecks_paid_completed_under_lock(self):
        from menu.models import Order, OrderItem
        from menu.views import StaffAppendOrderItemsView

        self._clock_in(self.waiter)
        order, _item = self._order()

        # Simulate the interleaving: the tab is settled + completed after
        # the append's unlocked guard read, during dish resolution.
        import menu.views as views_mod
        real_price = views_mod.effective_unit_price

        def settle_mid_append(dish, hh):
            with schema_context(SCHEMA):
                Order.objects.filter(pk=order.pk).update(
                    status=Order.Status.COMPLETED,
                    payment_status=Order.PaymentStatus.PAID,
                    paid_at=timezone.now())
            return real_price(dish, hh)

        with patch.object(views_mod, "effective_unit_price",
                          side_effect=settle_mid_append):
            resp = self._call(
                StaffAppendOrderItemsView, "post",
                f"/api/staff/orders/{order.id}/items/",
                {"items": [{"dish_slug": "tagine", "qty": 1}]},
                self.waiter, order_id=order.id)
        self.assertEqual(resp.status_code, 409, resp.data)
        self.assertIn(resp.data["code"], ("bad_status", "already_paid"))
        with schema_context(SCHEMA):
            self.assertEqual(
                OrderItem.objects.filter(order_id=order.id).count(), 1)
            order.refresh_from_db()
            self.assertEqual(order.total, Decimal("50.00"))

    def test_append_qty_cap_and_seat_fallback(self):
        from menu.views import StaffAppendOrderItemsView

        self._clock_in(self.waiter)
        order, _item = self._order()
        resp = self._call(
            StaffAppendOrderItemsView, "post",
            f"/api/staff/orders/{order.id}/items/",
            {"items": [{"dish_slug": "tagine", "qty": 1000}]},
            self.waiter, order_id=order.id)
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data["code"], "invalid_items")

        # Out-of-range seat used to 500 at insert (PositiveSmallInteger);
        # now falls back to unassigned and the append succeeds.
        resp = self._call(
            StaffAppendOrderItemsView, "post",
            f"/api/staff/orders/{order.id}/items/",
            {"items": [{"dish_slug": "tagine", "qty": 1, "seat": 40000}]},
            self.waiter, order_id=order.id)
        self.assertEqual(resp.status_code, 201, resp.data)
        seats = [i["seat"] for i in resp.data["items"]]
        self.assertIn(0, seats)
        self.assertNotIn(40000, seats)

    # ── 3. void/comp paid-cash race ──────────────────────────────────────
    def test_void_rechecks_paid_cash_under_lock(self):
        from menu.models import Order
        from menu.views import StaffVoidOrderItemView

        self._clock_in(self.waiter)
        order, item = self._order()

        # Cash settle commits between the unlocked guard and the order
        # lock (restock_ingredients runs in that window for a slugged
        # dish). The void must roll back, not shrink the paid tab.
        def settle_mid_void(_qty_map):
            with schema_context(SCHEMA):
                Order.objects.filter(pk=order.pk).update(
                    payment_status=Order.PaymentStatus.PAID,
                    paid_at=timezone.now())

        with patch("menu.order_service.restock_ingredients",
                   side_effect=settle_mid_void):
            resp = self._call(
                StaffVoidOrderItemView, "post",
                f"/api/staff/orders/{order.id}/items/{item.id}/void/",
                {"reason": "mistake"}, self.waiter,
                order_id=order.id, item_id=item.id)
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data["code"], "cannot_void_paid")
        with schema_context(SCHEMA):
            item.refresh_from_db()
            self.assertFalse(item.is_voided)
            order.refresh_from_db()
            self.assertEqual(order.total, Decimal("50.00"))

    def test_comp_rechecks_paid_cash_under_lock(self):
        from menu.models import Order
        from menu.views import StaffCompOrderItemView

        self._clock_in(self.waiter)
        order, item = self._order()

        # Cash settle commits just before the comp acquires the order
        # lock (after its unlocked guard + CAS mark). Rollback must undo
        # the comp mark.
        real_sfu = Order.objects.select_for_update

        def settle_then_lock(*args, **kwargs):
            with schema_context(SCHEMA):
                Order.objects.filter(pk=order.pk).update(
                    payment_status=Order.PaymentStatus.PAID,
                    paid_at=timezone.now())
            return real_sfu(*args, **kwargs)

        with patch.object(Order.objects, "select_for_update",
                          side_effect=settle_then_lock):
            resp = self._call(
                StaffCompOrderItemView, "post",
                f"/api/staff/orders/{order.id}/items/{item.id}/comp/",
                {"reason": "goodwill"}, self.waiter,
                order_id=order.id, item_id=item.id)
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data["code"], "cannot_comp_paid")
        with schema_context(SCHEMA):
            item.refresh_from_db()
            self.assertFalse(item.is_comped)
            order.refresh_from_db()
            self.assertEqual(order.total, Decimal("50.00"))
