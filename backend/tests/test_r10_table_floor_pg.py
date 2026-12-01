"""W10-G (R10-03, R10-04, U6, with-PG): table / floor state end-to-end
against a real Postgres tenant schema.

R10-03: pausing/unpublishing the only super-category (or category, or dish)
via the menu PATCH endpoints unpublishes the storefront through the B3
backstop; pausing one of two sections, or a visibility-neutral rename,
leaves it published.
R10-04: Confirm (single PATCH and bulk) sets TableLink OCCUPIED; cancelling
the last live order releases it to OPEN; completing a confirmed order
dirties it (R7-21/R8-13); a pickup confirm never touches a table.
U6: the /tables/ list exposes the stored status per row, so the owner
Tables page renders it.

Companion to test_r10_table_floor.py (no-PG helper/serializer units).
Pattern copied from test_r10_owner_clock_in_gate_pg.py: real-DB
TransactionTestCase, tenant schema created in setUpClass and dropped in
tearDownClass, _fixture_teardown overridden because the stock TRUNCATE
cannot run while the tenant schema exists.

Phone base 600940010 — reserved for this file. The 600910010 base belongs
to test_r10_money_reads.py / test_customer_topup_status.py, 600920010 to
test_r10_owner_clock_in_gate_pg.py, and 600930010 to
test_r10_money_leftovers_pg.py. (Standing note from W10-F: a shared base
collides on the public-schema Customer phone unique constraint.)
"""
import itertools
import uuid
from decimal import Decimal

import pytest
from django.core.cache import cache
from django.test import TransactionTestCase
from django.utils import timezone
from django_tenants.utils import schema_context
from rest_framework.test import APIRequestFactory, force_authenticate

import _dbprobe

_DB_AVAILABLE = _dbprobe.db_available()

SCHEMA = "r10_table_floor"

_phone_seq = itertools.count(600940010)


def _uphone():
    return "+212" + str(next(_phone_seq))


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class TableFloorPgTests(TransactionTestCase):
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
        cls._plan = Plan.objects.create(name="R10 table floor plan", code="r10-table-floor")
        tenant = Tenant(
            schema_name=SCHEMA,
            name="R10 Table Floor Tenant",
            slug="r10-table-floor",
            plan=cls._plan,
        )
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant

        from accounts.models import User

        _suffix = uuid.uuid4().hex[:8]
        cls.owner = User.objects.create_user(
            username=f"r10-tablefloor-owner-{_suffix}", password="x",
            role=User.Roles.TENANT_OWNER, tenant=tenant,
        )
        cls.staff = User.objects.create_user(
            username=f"r10-tablefloor-staff-{_suffix}", password="x",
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
            Plan.objects.filter(code="r10-table-floor").delete()
        finally:
            super().tearDownClass()

    def setUp(self):
        super().setUp()
        cache.clear()
        self.factory = APIRequestFactory()
        # Tenant-schema cleanup only (see module docstring for why the
        # public-schema rows are never deleted). Profile lives in the public
        # schema (tenancy is a shared app) and is reset to published here.
        with schema_context(SCHEMA):
            from menu.models import (
                Branch, Category, Dish, Order, OrderPayment, Shift,
                SuperCategory, TableLink, WaiterCall,
            )

            OrderPayment.objects.all().delete()
            Order.objects.all().delete()
            TableLink.objects.all().delete()
            Dish.objects.all().delete()
            Category.objects.all().delete()
            SuperCategory.objects.all().delete()
            Branch.objects.all().delete()
            Shift.objects.all().delete()
            WaiterCall.objects.all().delete()
            self._branch = Branch.objects.create(
                name="R10 Table Floor", slug="main",
                is_default=True, is_active=True,
            )
        from tenancy.models import Profile

        Profile.objects.update_or_create(
            tenant=self.tenant_row,
            defaults={"is_menu_published": True, "published_at": timezone.now()},
        )

    # ── helpers ───────────────────────────────────────────────────────────

    def _call(self, view, method, url, body, user, **kwargs):
        req = getattr(self.factory, method)(url, body or {}, format="json")
        force_authenticate(req, user=user)
        req.tenant = self.tenant_row
        with schema_context(SCHEMA):
            return view.as_view()(req, **kwargs)

    def _call_viewset(self, viewset_cls, actions, method, url, body, user, **kwargs):
        req = getattr(self.factory, method)(url, body or {}, format="json")
        force_authenticate(req, user=user)
        req.tenant = self.tenant_row
        with schema_context(SCHEMA):
            return viewset_cls.as_view(actions)(req, **kwargs)

    def _make_order(self, number, total, *, status="pending", fulfillment="table",
                    table_slug="", customer=None):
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
                fulfillment_type=fulfillment,
                table_slug=table_slug,
                customer=customer,
            )

    def _make_table(self, slug, label=None):
        from menu.models import TableLink

        with schema_context(SCHEMA):
            return TableLink.objects.create(
                label=label or slug.upper(), slug=slug, status=TableLink.Status.OPEN,
            )

    def _table_status(self, slug):
        from menu.models import TableLink

        with schema_context(SCHEMA):
            return TableLink.objects.filter(slug=slug).values_list("status", flat=True).first()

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

    def _profile_published(self):
        from tenancy.models import Profile

        return Profile.objects.filter(tenant=self.tenant_row).values_list(
            "is_menu_published", flat=True
        ).first()

    def _confirm_order(self, order, user=None):
        from menu.views import OwnerOrderStatusUpdateView

        return self._call(
            OwnerOrderStatusUpdateView, "patch",
            f"/api/owner/orders/{order.id}/status/",
            {"status": "confirmed"}, user or self.owner, order_id=order.id)

    def _advance_order(self, order, *statuses):
        """Step an order through statuses via the owner PATCH (each step
        asserted 200). The machine is linear — CONFIRMED -> PREPARING ->
        READY -> COMPLETED — so a complete needs the intermediate taps."""
        from menu.views import OwnerOrderStatusUpdateView

        for target in statuses:
            resp = self._call(
                OwnerOrderStatusUpdateView, "patch",
                f"/api/owner/orders/{order.id}/status/",
                {"status": target}, self.owner, order_id=order.id)
            self.assertEqual(resp.status_code, 200, f"advance to {target}: {resp.data}")

    def _list_tables(self):
        from menu.views import TableLinkViewSet

        resp = self._call_viewset(
            TableLinkViewSet, {"get": "list"}, "get", "/api/tables/", None, self.owner)
        self.assertEqual(resp.status_code, 200)
        data = resp.data
        return data["results"] if isinstance(data, dict) else data

    # ── R10-03: backstop runs on update, counts visible content ──────────

    def test_pause_only_super_category_unpublishes(self):
        """R10-03: pausing the only super-category empties the visible menu —
        the storefront must unpublish (previously only delete ran the check)."""
        from menu.views import SuperCategoryViewSet

        sc, _cat, _dish = self._make_menu()
        self.assertTrue(self._profile_published())
        resp = self._call_viewset(
            SuperCategoryViewSet, {"patch": "partial_update"}, "patch",
            f"/api/menu/super-categories/{sc.id}/",
            {"is_temporarily_disabled": True}, self.owner, pk=sc.id)
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(self._profile_published())

    def test_unpublish_only_super_category_unpublishes(self):
        from menu.views import SuperCategoryViewSet

        sc, _cat, _dish = self._make_menu()
        resp = self._call_viewset(
            SuperCategoryViewSet, {"patch": "partial_update"}, "patch",
            f"/api/menu/super-categories/{sc.id}/",
            {"is_published": False}, self.owner, pk=sc.id)
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(self._profile_published())

    def test_pause_only_category_unpublishes(self):
        from menu.views import CategoryViewSet

        _sc, cat, _dish = self._make_menu()
        resp = self._call_viewset(
            CategoryViewSet, {"patch": "partial_update"}, "patch",
            f"/api/menu/categories/{cat.id}/",
            {"is_temporarily_disabled": True}, self.owner, pk=cat.id)
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(self._profile_published())

    def test_dish_unpublish_unpublishes(self):
        from menu.views import DishViewSet

        _sc, _cat, dish = self._make_menu()
        resp = self._call_viewset(
            DishViewSet, {"patch": "partial_update"}, "patch",
            f"/api/menu/dishes/{dish.id}/",
            {"is_published": False}, self.owner, pk=dish.id)
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(self._profile_published())

    def test_pause_one_of_two_super_categories_keeps_published(self):
        """The backstop counts what remains visible — a second live section
        keeps the storefront published."""
        from menu.views import SuperCategoryViewSet

        sc1, _c1, _d1 = self._make_menu("lunch")
        self._make_menu("dinner")
        resp = self._call_viewset(
            SuperCategoryViewSet, {"patch": "partial_update"}, "patch",
            f"/api/menu/super-categories/{sc1.id}/",
            {"is_temporarily_disabled": True}, self.owner, pk=sc1.id)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(self._profile_published())

    def test_rename_super_category_does_not_unpublish(self):
        """Visibility-neutral update: the hook gate must not fire the counts."""
        from menu.views import SuperCategoryViewSet

        sc, _cat, _dish = self._make_menu()
        resp = self._call_viewset(
            SuperCategoryViewSet, {"patch": "partial_update"}, "patch",
            f"/api/menu/super-categories/{sc.id}/",
            {"name": "Lunch Deluxe"}, self.owner, pk=sc.id)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(self._profile_published())

    def test_tables_create_ignores_client_supplied_status(self):
        """U6: a client-supplied status on input never reaches validated_data
        (read-only fields are dropped) — the row is created with the model
        default OPEN. The slug UniqueValidator needs a real DB, so this case
        cannot run in the no-PG file."""
        from menu.serializers import TableLinkSerializer

        # The slug UniqueValidator queries menu_tablelink, which lives in
        # the TENANT schema — validate + save inside schema_context, or the
        # lookup hits the public schema where the table does not exist.
        with schema_context(SCHEMA):
            serializer = TableLinkSerializer(
                data={"label": "T9", "slug": "t9", "status": "dirty"}
            )
            self.assertTrue(serializer.is_valid(), serializer.errors)
            self.assertNotIn("status", serializer.validated_data)
            row = serializer.save()
            self.assertEqual(row.status, "open")

    # ── R10-04: Confirm occupies, cancel releases, complete dirties ──────

    def test_confirm_occupies_table(self):
        """R10-04: PENDING -> CONFIRMED on a TABLE order sets OCCUPIED."""
        self._make_table("t1")
        order = self._make_order("ORD-R10G-C1", "25.00", table_slug="t1")
        self.assertEqual(self._table_status("t1"), "open")
        resp = self._confirm_order(order)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self._table_status("t1"), "occupied")

    def test_bulk_confirm_occupies_tables(self):
        """R10-04: the bulk Confirm path occupies each table too."""
        from menu.views import OwnerOrderBulkStatusView

        self._make_table("t1")
        self._make_table("t2")
        o1 = self._make_order("ORD-R10G-B1", "25.00", table_slug="t1")
        o2 = self._make_order("ORD-R10G-B2", "25.00", table_slug="t2")
        resp = self._call(
            OwnerOrderBulkStatusView, "post", "/api/owner/orders/bulk-status/",
            {"order_ids": [o1.id, o2.id], "status": "confirmed"}, self.owner)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["updated"], 2)
        self.assertEqual(self._table_status("t1"), "occupied")
        self.assertEqual(self._table_status("t2"), "occupied")

    def test_cancel_confirmed_order_releases_table(self):
        """R10-04 (inverse): cancelling the last live order re-opens the table."""
        from menu.views import OwnerOrderStatusUpdateView

        self._make_table("t1")
        order = self._make_order("ORD-R10G-X1", "25.00", table_slug="t1")
        self.assertEqual(self._confirm_order(order).status_code, 200)
        self.assertEqual(self._table_status("t1"), "occupied")
        resp = self._call(
            OwnerOrderStatusUpdateView, "patch",
            f"/api/owner/orders/{order.id}/status/",
            {"status": "cancelled"}, self.owner, order_id=order.id)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self._table_status("t1"), "open")

    def test_cancel_pending_order_leaves_table_open(self):
        """A never-confirmed order never occupied the table — cancel is a no-op
        on the floor (still OPEN, not flipped by the release path)."""
        from menu.views import OwnerOrderStatusUpdateView

        self._make_table("t1")
        order = self._make_order("ORD-R10G-X2", "25.00", table_slug="t1")
        resp = self._call(
            OwnerOrderStatusUpdateView, "patch",
            f"/api/owner/orders/{order.id}/status/",
            {"status": "cancelled"}, self.owner, order_id=order.id)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self._table_status("t1"), "open")

    def test_second_live_order_keeps_table_occupied_on_cancel(self):
        """Release only fires when NO live order remains for the slug."""
        from menu.views import OwnerOrderStatusUpdateView

        self._make_table("t1")
        o1 = self._make_order("ORD-R10G-X3", "25.00", table_slug="t1")
        o2 = self._make_order("ORD-R10G-X4", "25.00", table_slug="t1")
        self.assertEqual(self._confirm_order(o1).status_code, 200)
        self.assertEqual(self._confirm_order(o2).status_code, 200)
        resp = self._call(
            OwnerOrderStatusUpdateView, "patch",
            f"/api/owner/orders/{o1.id}/status/",
            {"status": "cancelled"}, self.owner, order_id=o1.id)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self._table_status("t1"), "occupied")

    def test_confirm_on_dirty_table_occupies_it(self):
        """R10-04 decision: Confirm flips DIRTY -> OCCUPIED — a confirmed live
        order means the table is in service; the dirty marker is superseded
        (settle re-marks it dirty on completion)."""
        from menu.models import TableLink

        with schema_context(SCHEMA):
            TableLink.objects.create(label="T1", slug="t1", status=TableLink.Status.DIRTY)
        order = self._make_order("ORD-R10G-D1", "25.00", table_slug="t1")
        self.assertEqual(self._confirm_order(order).status_code, 200)
        self.assertEqual(self._table_status("t1"), "occupied")

    def test_pickup_confirm_does_not_touch_tables(self):
        """A pickup order has no table — Confirm must not flip any row."""
        self._make_table("t1")
        order = self._make_order(
            "ORD-R10G-P1", "25.00", fulfillment="pickup", table_slug="")
        self.assertEqual(self._confirm_order(order).status_code, 200)
        self.assertEqual(self._table_status("t1"), "open")

    def test_confirm_then_complete_dirties_table(self):
        """Full floor state machine: OPEN -> OCCUPIED (Confirm) -> DIRTY
        (settle/complete, R7-21/R8-13). Zero-total so the K-2 payment guard
        does not block completion."""

        self._make_table("t1")
        order = self._make_order("ORD-R10G-F1", "0.00", table_slug="t1")
        self.assertEqual(self._confirm_order(order).status_code, 200)
        self.assertEqual(self._table_status("t1"), "occupied")
        self._advance_order(order, "preparing", "ready", "completed")
        self.assertEqual(self._table_status("t1"), "dirty")

    # ── U6: the tables list exposes the stored status ─────────────────────

    def test_tables_list_exposes_status_and_tracks_the_state_machine(self):
        """U6: rows carry status (the R10-04 source of truth) plus the
        open_orders derivation — the Tables page renders the stored status,
        so a dirty table is visible with zero live orders."""
        self._make_table("t1", "Table 1")
        rows = self._list_tables()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "open")
        self.assertEqual(rows[0]["open_orders"], 0)

        order = self._make_order("ORD-R10G-U1", "25.00", table_slug="t1")
        self.assertEqual(self._confirm_order(order).status_code, 200)
        rows = self._list_tables()
        self.assertEqual(rows[0]["status"], "occupied")
        self.assertEqual(rows[0]["open_orders"], 1)

        from menu.views import OwnerOrderStatusUpdateView

        # Zero-total order so completion is not blocked by the K-2 guard.
        order2 = self._make_order("ORD-R10G-U2", "0.00", table_slug="t1")
        self.assertEqual(self._confirm_order(order2).status_code, 200)
        self._advance_order(order2, "preparing", "ready", "completed")
        # order (ORD-R10G-U1) is still live, so the table stays occupied.
        rows = self._list_tables()
        self.assertEqual(rows[0]["status"], "occupied")
        self.assertEqual(rows[0]["open_orders"], 1)

        resp = self._call(
            OwnerOrderStatusUpdateView, "patch",
            f"/api/owner/orders/{order.id}/status/",
            {"status": "cancelled"}, self.owner, order_id=order.id)
        self.assertEqual(resp.status_code, 200)
        # No live orders remain and the table was OCCUPIED: the cancel
        # release (R10-04 inverse) flips it back to OPEN. The completed
        # order2 settled while order was still live, so the auto-dirty guard
        # (no other live orders) never fired — the table re-opens, not dirty.
        rows = self._list_tables()
        self.assertEqual(rows[0]["status"], "open")
        self.assertEqual(rows[0]["open_orders"], 0)
