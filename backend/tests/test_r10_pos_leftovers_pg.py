"""W10-I (R10-05, R10-06, with-PG): POS leftovers end-to-end against a real
Postgres tenant schema.

R10-05: staff order list/detail/mutation views scope to the staff member's
branch (same rule the transfer uses); cross-branch access 403s with the
transfer's error shape (code cross_branch). The branch is derived
transitively (SectionServer -> TableSection.branch); a waiter assigned to
sections in two branches may work in both.
R10-06: reservations carry the table (Lead.table_slug/table_label, no
cross-schema FK possible); the floor feed shows tonight's bookings.

Companion to test_r10_pos_leftovers.py (no-PG helper/serializer units).
Pattern copied from test_r10_table_floor_pg.py: real-DB
TransactionTestCase, tenant schema created in setUpClass and dropped in
tearDownClass, _fixture_teardown overridden because the stock TRUNCATE
cannot run while the tenant schema exists.

Phone base 600960010 — reserved for this file. The 600910010 base belongs
to test_r10_money_reads.py / test_customer_topup_status.py, 600920010 to
test_r10_owner_clock_in_gate_pg.py, 600930010 to
test_r10_money_leftovers_pg.py, 600940010 to test_r10_table_floor_pg.py,
and 600950010 to test_r10_owner_clock_in_gate_pg.py (second suite).
(Standing note from W10-F: a shared base collides on the public-schema
Customer phone unique constraint.)
"""
import itertools
import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.cache import cache
from django.test import TransactionTestCase
from django.utils import timezone
from django_tenants.utils import get_public_schema_name, schema_context
from rest_framework.test import APIRequestFactory, force_authenticate

import _dbprobe

_DB_AVAILABLE = _dbprobe.db_available()

SCHEMA = "r10_pos_leftovers"

_phone_seq = itertools.count(600960010)


def _uphone():
    return "+212" + str(next(_phone_seq))


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class PosLeftoversPgTests(TransactionTestCase):
    def _fixture_teardown(self):
        # See test_r10_money_reads.py: the stock TransactionTestCase teardown
        # flush (TRUNCATE) cannot run while this suite's real tenant schema
        # exists. The suite cleans up after itself deterministically instead.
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
        cls._plan = Plan.objects.create(name="R10 POS leftovers plan", code="r10-pos-leftovers")
        tenant = Tenant(
            schema_name=SCHEMA,
            name="R10 POS Leftovers Tenant",
            slug="r10-pos-leftovers",
            plan=cls._plan,
        )
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant

        from accounts.models import User

        _suffix = uuid.uuid4().hex[:8]
        cls.owner = User.objects.create_user(
            username=f"r10-posleft-owner-{_suffix}", password="x",
            role=User.Roles.TENANT_OWNER, tenant=tenant,
        )
        # staffA: serves section A (branch A). staffB: no sections at all
        # (unscoped for branch, but still section-gated on table orders).
        cls.staff_a = User.objects.create_user(
            username=f"r10-posleft-staff-a-{_suffix}", password="x",
            role=User.Roles.TENANT_STAFF, tenant=tenant,
            perm_manage_orders=True, perm_void=True,
        )
        cls.staff_b = User.objects.create_user(
            username=f"r10-posleft-staff-b-{_suffix}", password="x",
            role=User.Roles.TENANT_STAFF, tenant=tenant,
            perm_manage_orders=True,
        )

    @classmethod
    def tearDownClass(cls):
        try:
            from django.db import connection
            from tenancy.models import Plan

            with connection.cursor() as cur:
                cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
            cls.tenant_row.delete()
            Plan.objects.filter(code="r10-pos-leftovers").delete()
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
                WaiterCall,
            )

            OrderPayment.objects.all().delete()
            OrderItem.objects.all().delete()
            Order.objects.all().delete()
            TableLink.objects.all().delete()
            Dish.objects.all().delete()
            Category.objects.all().delete()
            SuperCategory.objects.all().delete()
            SectionServer.objects.all().delete()
            TableSection.objects.all().delete()
            Branch.objects.all().delete()
            Shift.objects.all().delete()
            WaiterCall.objects.all().delete()
            self._branch_a = Branch.objects.create(
                name="R10 Leftovers A", slug="branch-a",
                is_default=True, is_active=True,
            )
            self._branch_b = Branch.objects.create(
                name="R10 Leftovers B", slug="branch-b",
                is_default=False, is_active=True,
            )
            self._section_a = TableSection.objects.create(
                name="Hall A", branch=self._branch_a,
            )
            self._section_b = TableSection.objects.create(
                name="Hall B", branch=self._branch_b,
            )
            self._t1 = TableLink.objects.create(
                label="T1", slug="t1", status=TableLink.Status.OPEN,
                section=self._section_a,
            )
            self._t2 = TableLink.objects.create(
                label="T2", slug="t2", status=TableLink.Status.OPEN,
                section=self._section_b,
            )
            # Inactive table: a reservation for it must 400 (R10-06).
            self._t3 = TableLink.objects.create(
                label="T3", slug="t3", status=TableLink.Status.OPEN,
                is_active=False,
            )
            SectionServer.objects.create(section=self._section_a, user_id=self.staff_a.id)
            for user in (self.staff_a, self.staff_b):
                Shift.objects.create(
                    user_id=user.id, user_name=user.username,
                    clock_in=timezone.now(), clock_out=None,
                )
            _sc, _cat, self._dish = self._make_menu()
        # Public-schema leads for this tenant (previous test's rows + their
        # timeline events) must not leak into this test's list/floor reads.
        with schema_context(get_public_schema_name()):
            from sales.models import Lead, ReservationTimelineEvent

            _lead_ids = list(
                Lead.objects.filter(tenant_id=self.tenant_row.id).values_list("id", flat=True)
            )
            ReservationTimelineEvent.objects.filter(lead_id__in=_lead_ids).delete()
            Lead.objects.filter(tenant_id=self.tenant_row.id).delete()
        from tenancy.models import Profile

        Profile.objects.update_or_create(
            tenant=self.tenant_row,
            defaults={"is_menu_published": True, "published_at": timezone.now()},
        )

    # ── helpers ───────────────────────────────────────────────────────────

    def _call(self, view, method, url, body, user, **kwargs):
        req = getattr(self.factory, method)(url, body or {}, format="json")
        if user is not None:
            force_authenticate(req, user=user)
        req.tenant = self.tenant_row
        with schema_context(SCHEMA):
            return view.as_view()(req, **kwargs)

    def _call_viewset(self, viewset_cls, actions, method, url, body, user, **kwargs):
        req = getattr(self.factory, method)(url, body or {}, format="json")
        if user is not None:
            force_authenticate(req, user=user)
        req.tenant = self.tenant_row
        with schema_context(SCHEMA):
            return viewset_cls.as_view(actions)(req, **kwargs)

    def _make_menu(self, section_slug="lunch"):
        """One published super-category -> category -> dish (all visible)."""
        from menu.models import Category, Dish, SuperCategory

        with schema_context(SCHEMA):
            sc = SuperCategory.objects.create(
                name="Lunch", slug=section_slug,
                is_published=True, is_temporarily_disabled=False,
            )
            cat = Category.objects.create(
                name="Mains", slug=f"{section_slug}-mains", super_category=sc,
                is_published=True, is_temporarily_disabled=False,
            )
            dish = Dish.objects.create(
                name="Tagine", slug=f"{section_slug}-tagine", category=cat,
                price=Decimal("45.00"), is_published=True,
            )
        return sc, cat, dish

    def _make_order(self, number, total, *, status="pending", fulfillment="table",
                    table_slug="", branch=None, customer=None):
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
                branch=branch,
                fulfillment_type=fulfillment,
                table_slug=table_slug,
                customer=customer,
            )

    def _make_item(self, order, qty=1):
        from menu.models import OrderItem

        with schema_context(SCHEMA):
            return OrderItem.objects.create(
                order=order, dish_slug=self._dish.slug, dish_name="Tagine",
                unit_price=Decimal("45.00"), qty=qty,
                subtotal=Decimal("45.00") * qty,
            )

    def _make_lead(self, *, name="R10 Guest", status="new", booked_for=None,
                   party_size=2, table_slug="", table_label="", source="table_reservation"):
        from sales.models import Lead

        with schema_context(get_public_schema_name()):
            return Lead.objects.create(
                name=name, phone=_uphone(), source=source, status=status,
                tenant=self.tenant_row, booked_for=booked_for,
                party_size=party_size, table_slug=table_slug,
                table_label=table_label,
            )

    def _lead_row(self, lead_id):
        from sales.models import Lead

        with schema_context(get_public_schema_name()):
            return Lead.objects.filter(pk=lead_id).first()

    def _tonight(self):
        """A booked_for inside the TENANT-local today (the floor feed's day).

        Stay inside the local day: within an hour of local midnight a +45min
        booking would land tomorrow and vanish from today's feed, so use +5min
        then (still future — the validator allows a 2-minute grace).
        """
        from tenancy.models import Profile
        from tenancy.openstate import tenant_timezone

        profile = Profile.objects.filter(tenant=self.tenant_row).first()
        local_now = timezone.now().astimezone(tenant_timezone(profile))
        minutes = 5 if (local_now.hour == 23 and local_now.minute >= 15) else 45
        return timezone.now() + timedelta(minutes=minutes)

    def _orders_fixture(self):
        """Six orders covering every branch/fulfilment combination.

        ordA_table: table t1 (section A), branch A — staffA's own.
        ordB_pickup: pickup, branch B — shared by the section rule, so only
            the branch gate can refuse it (the sharpest R10-05 case).
        ordA_pickup: pickup, branch A.
        ordB_table: table t2 (section B, no server), branch B — orphan by
            the section rule, again only the branch gate refuses it.
        ordNull_pickup: pickup, branch NULL — shared, like transfer/merge.
        ordA_table_Bbranch: table t1 (section A) but stamped branch B — the
            section gate PASSES and only the branch gate refuses it.
        """
        o = {}
        o["a_table"] = self._make_order(
            "R10I-A-TABLE", "45.00", fulfillment="table", table_slug="t1",
            branch=self._branch_a)
        o["b_pickup"] = self._make_order(
            "R10I-B-PICKUP", "30.00", fulfillment="pickup",
            branch=self._branch_b)
        o["a_pickup"] = self._make_order(
            "R10I-A-PICKUP", "30.00", fulfillment="pickup",
            branch=self._branch_a)
        o["b_table"] = self._make_order(
            "R10I-B-TABLE", "45.00", fulfillment="table", table_slug="t2",
            branch=self._branch_b)
        o["null_pickup"] = self._make_order(
            "R10I-NULL-PICKUP", "30.00", fulfillment="pickup", branch=None)
        o["a_table_b_branch"] = self._make_order(
            "R10I-AT-BB", "45.00", fulfillment="table", table_slug="t1",
            branch=self._branch_b)
        return o

    def _staff_list_ids(self, user, params=None):
        from menu.views import StaffOrderListView

        url = "/api/staff/orders/"
        if params:
            url += "?" + "&".join(f"{k}={v}" for k, v in params.items())
        resp = self._call(StaffOrderListView, "get", url, None, user)
        self.assertEqual(resp.status_code, 200, resp.data)
        return {row["id"] for row in resp.data["results"]}

    def _assert_cross_branch(self, resp):
        self.assertEqual(resp.status_code, 403, resp.data)
        self.assertEqual(resp.data.get("code"), "cross_branch")

    # ── R10-05: staff list ────────────────────────────────────────────────

    def test_staff_list_excludes_other_branch_orders(self):
        o = self._orders_fixture()
        ids = self._staff_list_ids(self.staff_a)
        self.assertIn(o["a_table"].id, ids)
        self.assertIn(o["a_pickup"].id, ids)
        self.assertIn(o["null_pickup"].id, ids)
        self.assertNotIn(o["b_pickup"].id, ids)
        self.assertNotIn(o["b_table"].id, ids)
        self.assertNotIn(o["a_table_b_branch"].id, ids)

    def test_staff_list_branch_param(self):
        o = self._orders_fixture()
        # ?branch=B intersects the staff scope (A) -> nothing.
        self.assertEqual(
            self._staff_list_ids(self.staff_a, {"branch": self._branch_b.id}), set())
        # ?branch=A narrows to A only (NULL-branch orders drop out: the param
        # is an explicit narrow, like the owner list).
        self.assertEqual(
            self._staff_list_ids(self.staff_a, {"branch": self._branch_a.id}),
            {o["a_table"].id, o["a_pickup"].id})
        # A non-integer ?branch= is ignored, like the owner list.
        self.assertEqual(
            self._staff_list_ids(self.staff_a, {"branch": "abc"}),
            self._staff_list_ids(self.staff_a))

    def test_staff_list_recent_is_branch_scoped(self):
        o = self._orders_fixture()
        with schema_context(SCHEMA):
            from menu.models import Order

            Order.objects.filter(pk=o["a_table"].id).update(status=Order.Status.COMPLETED)
            Order.objects.filter(pk=o["b_table"].id).update(status=Order.Status.COMPLETED)
        ids = self._staff_list_ids(self.staff_a, {"recent": "1"})
        self.assertIn(o["a_table"].id, ids)
        self.assertNotIn(o["b_table"].id, ids)

    # ── R10-05: staff mutations ───────────────────────────────────────────

    def test_append_to_cross_branch_order_403s(self):
        from menu.views import StaffAppendOrderItemsView

        o = self._orders_fixture()
        body = {"items": [{"dish_slug": self._dish.slug, "qty": 1}]}
        for key in ("b_table", "a_table_b_branch"):
            resp = self._call(
                StaffAppendOrderItemsView, "post",
                f"/api/staff/orders/{o[key].id}/items/", body, self.staff_a,
                order_id=o[key].id)
            self._assert_cross_branch(resp)
        # Same-branch control: appending works (201).
        resp = self._call(
            StaffAppendOrderItemsView, "post",
            f"/api/staff/orders/{o['a_table'].id}/items/", body, self.staff_a,
            order_id=o["a_table"].id)
        self.assertEqual(resp.status_code, 201, resp.data)

    def test_void_cross_branch_item_403s(self):
        from menu.views import StaffVoidOrderItemView

        o = self._orders_fixture()
        item_b = self._make_item(o["b_table"])
        item_a = self._make_item(o["a_table"])
        resp = self._call(
            StaffVoidOrderItemView, "post",
            f"/api/staff/orders/{o['b_table'].id}/items/{item_b.id}/void/",
            {"reason": "wrong dish"}, self.staff_a,
            order_id=o["b_table"].id, item_id=item_b.id)
        self._assert_cross_branch(resp)
        # Same-branch control: voiding works (200).
        resp = self._call(
            StaffVoidOrderItemView, "post",
            f"/api/staff/orders/{o['a_table'].id}/items/{item_a.id}/void/",
            {"reason": "wrong dish"}, self.staff_a,
            order_id=o["a_table"].id, item_id=item_a.id)
        self.assertEqual(resp.status_code, 200, resp.data)

    def test_payment_on_cross_branch_pickup_403s(self):
        from menu.views import StaffOrderPaymentView

        o = self._orders_fixture()
        resp = self._call(
            StaffOrderPaymentView, "post",
            f"/api/staff/orders/{o['b_pickup'].id}/payments/",
            {"method": "cash"}, self.staff_a, order_id=o["b_pickup"].id)
        self._assert_cross_branch(resp)
        # Same-branch control: cash payment works (201).
        resp = self._call(
            StaffOrderPaymentView, "post",
            f"/api/staff/orders/{o['a_pickup'].id}/payments/",
            {"method": "cash"}, self.staff_a, order_id=o["a_pickup"].id)
        self.assertEqual(resp.status_code, 201, resp.data)

    def test_item_ready_on_cross_branch_order_403s(self):
        from menu.views import StaffOrderItemReadyView

        o = self._orders_fixture()
        item_b = self._make_item(o["b_table"])
        item_a = self._make_item(o["a_table"])
        resp = self._call(
            StaffOrderItemReadyView, "patch",
            f"/api/staff/order-items/{item_b.id}/ready/",
            {"ready": True}, self.staff_a, item_id=item_b.id)
        self._assert_cross_branch(resp)
        # Same-branch control: marking ready works (200).
        resp = self._call(
            StaffOrderItemReadyView, "patch",
            f"/api/staff/order-items/{item_a.id}/ready/",
            {"ready": True}, self.staff_a, item_id=item_a.id)
        self.assertEqual(resp.status_code, 200, resp.data)

    # ── R10-05: owner endpoints driven as staff ───────────────────────────

    def test_status_patch_on_cross_branch_order_403s(self):
        from menu.views import OwnerOrderStatusUpdateView

        o = self._orders_fixture()
        resp = self._call(
            OwnerOrderStatusUpdateView, "patch",
            f"/api/owner/orders/{o['b_pickup'].id}/status/",
            {"status": "confirmed"}, self.staff_a, order_id=o["b_pickup"].id)
        self._assert_cross_branch(resp)
        # Same-branch control: advancing works (200).
        resp = self._call(
            OwnerOrderStatusUpdateView, "patch",
            f"/api/owner/orders/{o['a_pickup'].id}/status/",
            {"status": "confirmed"}, self.staff_a, order_id=o["a_pickup"].id)
        self.assertEqual(resp.status_code, 200, resp.data)

    def test_mark_paid_on_cross_branch_order_403s(self):
        from menu.views import OwnerOrderMarkPaidView

        o = self._orders_fixture()
        resp = self._call(
            OwnerOrderMarkPaidView, "post",
            f"/api/owner/orders/{o['b_pickup'].id}/mark-paid/",
            {}, self.staff_a, order_id=o["b_pickup"].id)
        self._assert_cross_branch(resp)
        # Same-branch control: settling works (200).
        resp = self._call(
            OwnerOrderMarkPaidView, "post",
            f"/api/owner/orders/{o['a_pickup'].id}/mark-paid/",
            {}, self.staff_a, order_id=o["a_pickup"].id)
        self.assertEqual(resp.status_code, 200, resp.data)

    def test_detail_on_cross_branch_order_403s(self):
        from menu.views import OwnerOrderDetailView

        o = self._orders_fixture()
        resp = self._call(
            OwnerOrderDetailView, "get",
            f"/api/owner/orders/{o['b_pickup'].id}/", None, self.staff_a,
            order_id=o["b_pickup"].id)
        self._assert_cross_branch(resp)
        # Same-branch + NULL-branch controls: readable (200).
        for key in ("a_pickup", "null_pickup"):
            resp = self._call(
                OwnerOrderDetailView, "get",
                f"/api/owner/orders/{o[key].id}/", None, self.staff_a,
                order_id=o[key].id)
            self.assertEqual(resp.status_code, 200, resp.data)

    # ── R10-05: owner + unassigned staff ──────────────────────────────────

    def test_owner_is_unaffected(self):
        from menu.views import OwnerOrderDetailView, OwnerOrderStatusUpdateView

        o = self._orders_fixture()
        ids = self._staff_list_ids(self.owner)
        for order in o.values():
            self.assertIn(order.id, ids)
        resp = self._call(
            OwnerOrderDetailView, "get",
            f"/api/owner/orders/{o['b_pickup'].id}/", None, self.owner,
            order_id=o["b_pickup"].id)
        self.assertEqual(resp.status_code, 200, resp.data)
        resp = self._call(
            OwnerOrderStatusUpdateView, "patch",
            f"/api/owner/orders/{o['b_pickup'].id}/status/",
            {"status": "confirmed"}, self.owner, order_id=o["b_pickup"].id)
        self.assertEqual(resp.status_code, 200, resp.data)

    def test_unassigned_staff_is_unscoped_for_branch_but_section_gated(self):
        from menu.views import OwnerOrderDetailView, OwnerOrderStatusUpdateView

        o = self._orders_fixture()
        # staffB has no sections -> branch None: both branches' PICKUP orders
        # are visible (pickup is shared by the section rule too), and so is
        # the t2 table order — section B has no server, so t2 is an orphan
        # table (shared by the section rule). Only the CLAIMED t1 order is
        # hidden from a waiter with no sections.
        ids = self._staff_list_ids(self.staff_b)
        self.assertIn(o["a_pickup"].id, ids)
        self.assertIn(o["b_pickup"].id, ids)
        self.assertIn(o["null_pickup"].id, ids)
        self.assertIn(o["b_table"].id, ids)
        self.assertNotIn(o["a_table"].id, ids)
        # Mutating a foreign-branch pickup works (unscoped).
        resp = self._call(
            OwnerOrderStatusUpdateView, "patch",
            f"/api/owner/orders/{o['b_pickup'].id}/status/",
            {"status": "confirmed"}, self.staff_b, order_id=o["b_pickup"].id)
        self.assertEqual(resp.status_code, 200, resp.data)
        # R11-14 (flip of the round-10 documented 200): the section gate
        # now applies to the owner detail endpoint too — reading the
        # claimed t1 order as a waiter with no sections 403s
        # section_denied.
        resp = self._call(
            OwnerOrderDetailView, "get",
            f"/api/owner/orders/{o['a_table'].id}/", None, self.staff_b,
            order_id=o["a_table"].id)
        self.assertEqual(resp.status_code, 403, resp.data)
        self.assertEqual(resp.data.get("code"), "section_denied")
        # But a MUTATION on that same order still hits the section gate.
        from menu.views import StaffAppendOrderItemsView

        resp = self._call(
            StaffAppendOrderItemsView, "post",
            f"/api/staff/orders/{o['a_table'].id}/items/",
            {"items": [{"dish_slug": self._dish.slug, "qty": 1}]},
            self.staff_b, order_id=o["a_table"].id)
        self.assertEqual(resp.status_code, 403, resp.data)
        self.assertEqual(resp.data.get("code"), "section_denied")

    # ── R10-06: reservation create carries the table ──────────────────────

    def _create_reservation(self, table_slug=None, **overrides):
        from sales.views import LeadViewSet

        body = {
            "name": "R10 Guest",
            "phone": _uphone(),
            "source": "table_reservation",
            "booked_for": self._tonight().isoformat(),
            "party_size": 2,
        }
        # None = omit table_slug entirely (no table context); "" = explicit
        # empty (same outcome on the backend — no table stored).
        if table_slug is not None:
            body["table_slug"] = table_slug
        body.update(overrides)
        return self._call_viewset(
            LeadViewSet, {"post": "create"}, "post",
            "/api/leads/", body, None)

    def test_create_reservation_with_table_stores_slug_and_label(self):
        resp = self._create_reservation(table_slug="t1")
        self.assertEqual(resp.status_code, 201, resp.data)
        lead = self._lead_row(resp.data["id"])
        self.assertEqual(lead.table_slug, "t1")
        self.assertEqual(lead.table_label, "T1")
        # The create payload itself carries the stored table.
        self.assertEqual(resp.data["table_slug"], "t1")
        self.assertEqual(resp.data["table_label"], "T1")

    def test_create_reservation_unknown_table_400s(self):
        resp = self._create_reservation(table_slug="nope")
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data.get("code"), "unknown_table")
        with schema_context(get_public_schema_name()):
            from sales.models import Lead

            self.assertEqual(
                Lead.objects.filter(tenant_id=self.tenant_row.id).count(), 0)

    def test_create_reservation_inactive_table_400s(self):
        resp = self._create_reservation(table_slug="t3")
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data.get("code"), "unknown_table")

    def test_create_reservation_without_table_stores_none(self):
        resp = self._create_reservation()
        self.assertEqual(resp.status_code, 201, resp.data)
        lead = self._lead_row(resp.data["id"])
        self.assertEqual(lead.table_slug, "")
        self.assertEqual(lead.table_label, "")

    # ── R10-06: owner assignment flow ─────────────────────────────────────

    def _patch_reservation(self, lead_id, body, user=None):
        from sales.views import OwnerReservationDetailView

        return self._call(
            OwnerReservationDetailView, "patch",
            f"/api/owner/reservations/{lead_id}/", body, user or self.owner,
            lead_id=lead_id)

    def test_owner_patch_assigns_and_clears_table(self):
        lead = self._make_lead(booked_for=self._tonight())
        resp = self._patch_reservation(lead.id, {"table_slug": "t2"})
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["table_slug"], "t2")
        self.assertEqual(resp.data["table_label"], "T2")
        self.assertEqual(self._lead_row(lead.id).table_slug, "t2")
        # Clearing with "" empties both fields.
        resp = self._patch_reservation(lead.id, {"table_slug": ""})
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["table_slug"], "")
        self.assertEqual(resp.data["table_label"], "")
        self.assertEqual(self._lead_row(lead.id).table_slug, "")

    def test_owner_patch_unknown_table_400s(self):
        lead = self._make_lead(booked_for=self._tonight())
        resp = self._patch_reservation(lead.id, {"table_slug": "nope"})
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data.get("code"), "unknown_table")
        self.assertEqual(self._lead_row(lead.id).table_slug, "")

    def test_owner_patch_booked_for_only_preserves_table(self):
        lead = self._make_lead(
            booked_for=self._tonight(), table_slug="t1", table_label="T1")
        new_time = (timezone.now() + timedelta(hours=6)).isoformat()
        resp = self._patch_reservation(lead.id, {"booked_for": new_time})
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["table_slug"], "t1")
        self.assertEqual(resp.data["table_label"], "T1")

    def test_owner_list_shows_table(self):
        from sales.views import OwnerReservationListView

        lead = self._make_lead(
            booked_for=self._tonight(), table_slug="t1", table_label="T1")
        resp = self._call(
            OwnerReservationListView, "get", "/api/owner/reservations/",
            None, self.owner)
        self.assertEqual(resp.status_code, 200, resp.data)
        rows = {row["id"]: row for row in resp.data["results"]}
        self.assertIn(lead.id, rows)
        self.assertEqual(rows[lead.id]["table_slug"], "t1")
        self.assertEqual(rows[lead.id]["table_label"], "T1")

    # ── R10-06: floor feed ────────────────────────────────────────────────

    def test_floor_feed_shows_tonights_bookings_on_the_right_table(self):
        from menu.views import StaffTableListView

        tonight = self._tonight()
        kept_t1 = self._make_lead(
            booked_for=tonight, party_size=2, table_slug="t1", table_label="T1")
        kept_t2 = self._make_lead(
            name="R10 Guest 2", status="contacted", booked_for=tonight,
            party_size=4, table_slug="t2", table_label="T2")
        # Yesterday's booking and today's LOST booking must NOT show.
        self._make_lead(
            name="R10 Yesterday", booked_for=timezone.now() - timedelta(days=1),
            table_slug="t1", table_label="T1")
        self._make_lead(
            name="R10 Lost", status="lost", booked_for=tonight,
            table_slug="t1", table_label="T1")
        resp = self._call(
            StaffTableListView, "get", "/api/staff/tables/", None, self.staff_a)
        self.assertEqual(resp.status_code, 200, resp.data)
        by_slug = {row["slug"]: row for row in resp.data}
        self.assertEqual(len(by_slug["t1"]["reservations"]), 1)
        self.assertEqual(by_slug["t1"]["reservations"][0]["id"], kept_t1.id)
        self.assertEqual(by_slug["t1"]["reservations"][0]["party_size"], 2)
        self.assertEqual(by_slug["t1"]["reservations"][0]["name"], "R10 Guest")
        self.assertEqual(len(by_slug["t2"]["reservations"]), 1)
        self.assertEqual(by_slug["t2"]["reservations"][0]["id"], kept_t2.id)
        self.assertEqual(by_slug["t2"]["reservations"][0]["party_size"], 4)
