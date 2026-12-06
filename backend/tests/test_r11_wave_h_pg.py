"""W11-H (with-PG): staff authorisation gaps on reads and actions (R11-09, R11-14, R11-15),
against a real Postgres tenant schema.

Companion to the no-PG mocked tests in test_r11_wave_h.py (which prove the
decision logic). This file proves the real chain end-to-end on real SQL:
branches/sections/shifts are real rows, the section predicate is the real
Q filter, and the customer-scoped rule reads real Order rows.

- R11-09: clocked-out staff 409s on wallet-resolve; clocked-in staff and
  the owner resolve a real token to the customer.
- R11-14: the owner detail 403s section_denied for a same-branch
  other-section read (the round-10 documented 200, flipped); the owner
  list hides other-section table orders from staff.
- R11-15: delivery-job action 403s cross_branch; wallet charge 403s for a
  customer with no order at the staff branch (wallet untouched) and debits
  for a same-branch customer; customer rating 403s / 200s the same way
  (including the customer-scoped pin: the rated order itself may sit at a
  foreign branch when the customer has an order at the staff branch);
  bulk-status skips cross-branch ids per order.

Real-DB TransactionTestCase (skips without Postgres, like
test_r11_wave_e_pg.py): a tenant schema is created in setUpClass and
dropped in tearDownClass; _fixture_teardown is overridden because the
stock TRUNCATE cannot run while the tenant schema exists.

Public-schema rows (Customer, CustomerRating, WalletTransaction, User) are
NEVER deleted in this suite: deleting them triggers Django's collector
across the tenant/public boundary. They cannot leak between tests —
customers use per-test-unique phones, orders per-test-unique numbers,
users per-run-unique usernames — and the test DB is discarded after the run.

Phone base 600970010 — reserved for this file (600960010 belongs to
test_r10_pos_leftovers_pg.py; see its header note for the other bases).
"""
import itertools
import uuid
from decimal import Decimal

import pytest
from django.core import signing
from django.core.cache import cache
from django.test import TransactionTestCase
from django.utils import timezone
from django_tenants.utils import schema_context
from rest_framework.test import APIRequestFactory, force_authenticate

import _dbprobe

from accounts.models import User
from accounts.views import _WALLET_PAY_SALT

_DB_AVAILABLE = _dbprobe.db_available()

SCHEMA = "r11_wave_h"

_phone_seq = itertools.count(600970010)


def _uphone():
    return "+212" + str(next(_phone_seq))


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class WaveHPgTests(TransactionTestCase):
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
        cls._plan = Plan.objects.create(name="R11 wave H plan", code="r11-wave-h")
        tenant = Tenant(
            schema_name=SCHEMA,
            name="R11 Wave H Tenant",
            slug="r11-wave-h",
            plan=cls._plan,
        )
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant

        _suffix = uuid.uuid4().hex[:8]
        cls.owner = User.objects.create_user(
            username=f"r11-h-owner-{_suffix}", password="<redacted>",
            role=User.Roles.TENANT_OWNER, tenant=tenant,
        )
        # staffA: serves section A (branch A). staffB: no sections at all
        # (unscoped for branch, but still section-gated on table orders).
        # staffC: no sections and NO shift (clocked-out resolve probe).
        cls.staff_a = User.objects.create_user(
            username=f"r11-h-staff-a-{_suffix}", password="<redacted>",
            role=User.Roles.TENANT_STAFF, tenant=tenant,
            perm_manage_orders=True,
        )
        cls.staff_b = User.objects.create_user(
            username=f"r11-h-staff-b-{_suffix}", password="<redacted>",
            role=User.Roles.TENANT_STAFF, tenant=tenant,
            perm_manage_orders=True,
        )
        cls.staff_c = User.objects.create_user(
            username=f"r11-h-staff-c-{_suffix}", password="<redacted>",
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
            Plan.objects.filter(code="r11-wave-h").delete()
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
                name="R11 Wave H A", slug="branch-a",
                is_default=True, is_active=True,
            )
            self._branch_b = Branch.objects.create(
                name="R11 Wave H B", slug="branch-b",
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
            SectionServer.objects.create(section=self._section_a, user_id=self.staff_a.id)
            for user in (self.staff_a, self.staff_b):
                Shift.objects.create(
                    user_id=user.id, user_name=user.username,
                    clock_in=timezone.now(), clock_out=None,
                )
            _sc, _cat, self._dish = self._make_menu()
        from tenancy.models import Profile

        Profile.objects.update_or_create(
            tenant=self.tenant_row,
            defaults={"is_menu_published": True, "published_at": timezone.now()},
        )

    # -- helpers -----------------------------------------------------------

    def _call(self, view, method, url, body, user, **kwargs):
        req = getattr(self.factory, method)(url, body or {}, format="json")
        if user is not None:
            force_authenticate(req, user=user)
        req.tenant = self.tenant_row
        with schema_context(SCHEMA):
            return view.as_view()(req, **kwargs)

    def _make_menu(self, section_slug="lunch"):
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
                    table_slug="", branch=None, customer=None, handled_by=None):
        from menu.models import Order

        with schema_context(SCHEMA):
            return Order.objects.create(
                order_number=number,
                source=Order.Source.MARKETPLACE,
                status=status,
                payment_status=Order.PaymentStatus.UNPAID,
                customer_name="R11 Wave H Tester",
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
                handled_by_user_id=handled_by,
            )

    def _make_customer(self, balance="100.00"):
        from accounts.models import Customer

        return Customer.objects.create(
            name="R11 Wave H", wallet_balance=Decimal(balance),
            phone=_uphone(), phone_verified=True,
        )

    def _pay_token(self, customer):
        return signing.dumps({"cid": customer.id}, salt=_WALLET_PAY_SALT)

    def _orders_fixture(self):
        """Orders covering every branch/fulfilment combination, plus the two
        customers the charge/rating tests scope on.

        cust_a orders at branch A only (a_pickup); cust_b orders at branch B
        only (b_pickup). b_cust_a is cust_a's second order, at branch B and
        handled by staff_a — the customer-scoped pin (the rated order sits
        at a foreign branch, but the customer has a branch-A order too).
        """
        cust_a = self._make_customer("100.00")
        cust_b = self._make_customer("100.00")
        o = {}
        o["a_table"] = self._make_order(
            "R11H-A-TABLE", "45.00", fulfillment="table", table_slug="t1",
            branch=self._branch_a)
        o["b_pickup"] = self._make_order(
            "R11H-B-PICKUP", "30.00", fulfillment="pickup",
            branch=self._branch_b, customer=cust_b,
            handled_by=self.staff_a.id)
        o["a_pickup"] = self._make_order(
            "R11H-A-PICKUP", "30.00", fulfillment="pickup",
            branch=self._branch_a, customer=cust_a,
            handled_by=self.staff_a.id)
        o["b_table"] = self._make_order(
            "R11H-B-TABLE", "45.00", fulfillment="table", table_slug="t2",
            branch=self._branch_b)
        o["null_pickup"] = self._make_order(
            "R11H-NULL-PICKUP", "30.00", fulfillment="pickup", branch=None)
        o["a_table_b_branch"] = self._make_order(
            "R11H-AT-BB", "45.00", fulfillment="table", table_slug="t1",
            branch=self._branch_b)
        o["b_cust_a"] = self._make_order(
            "R11H-B-CUSTA", "30.00", fulfillment="pickup",
            branch=self._branch_b, customer=cust_a,
            handled_by=self.staff_a.id)
        o["cust_a"] = cust_a
        o["cust_b"] = cust_b
        return o

    def _owner_list_ids(self, user):
        from menu.views import OwnerOrderListView

        resp = self._call(
            OwnerOrderListView, "get", "/api/owner/orders/", None, user)
        self.assertEqual(resp.status_code, 200, resp.data)
        return {row["id"] for row in resp.data["results"]}

    def _refetch_order(self, order_id):
        from menu.models import Order

        with schema_context(SCHEMA):
            return Order.objects.get(pk=order_id)

    def _refetch_customer(self, customer_id):
        from accounts.models import Customer

        return Customer.objects.get(pk=customer_id)

    # -- R11-09: wallet-resolve is clock-gated --------------------------------

    def test_resolve_clocked_out_staff_409s(self):
        from menu.views import OwnerWalletResolveTokenView

        o = self._orders_fixture()
        resp = self._call(
            OwnerWalletResolveTokenView, "post",
            "/api/owner/wallet/resolve-token/",
            {"token": self._pay_token(o["cust_a"])}, self.staff_c)
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "not_clocked_in")

    def test_resolve_clocked_in_staff_200(self):
        from menu.views import OwnerWalletResolveTokenView

        o = self._orders_fixture()
        resp = self._call(
            OwnerWalletResolveTokenView, "post",
            "/api/owner/wallet/resolve-token/",
            {"token": self._pay_token(o["cust_a"])}, self.staff_a)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["customer_id"], o["cust_a"].id)
        self.assertEqual(resp.data["wallet_balance"], "100.00")

    def test_resolve_owner_200_without_shift(self):
        from menu.views import OwnerWalletResolveTokenView

        o = self._orders_fixture()
        resp = self._call(
            OwnerWalletResolveTokenView, "post",
            "/api/owner/wallet/resolve-token/",
            {"token": self._pay_token(o["cust_b"])}, self.owner)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["customer_id"], o["cust_b"].id)

    # -- R11-14: section gate on owner order reads ------------------------------

    def test_detail_cross_branch_beats_section_denied(self):
        """a_table_b_branch is on staff_a's section (t1) but branch B — the
        detail view reports cross_branch (branch first), not section_denied."""
        from menu.views import OwnerOrderDetailView

        o = self._orders_fixture()
        resp = self._call(
            OwnerOrderDetailView, "get",
            f"/api/owner/orders/{o['a_table_b_branch'].id}/", None, self.staff_a,
            order_id=o["a_table_b_branch"].id)
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.data["code"], "cross_branch")

    def test_detail_same_branch_other_section_is_section_denied(self):
        """R11-14: staff_b (no sections) reading the claimed t1 order gets
        403 section_denied — the round-10 documented 200, flipped."""
        from menu.views import OwnerOrderDetailView

        o = self._orders_fixture()
        resp = self._call(
            OwnerOrderDetailView, "get",
            f"/api/owner/orders/{o['a_table'].id}/", None, self.staff_b,
            order_id=o["a_table"].id)
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.data["code"], "section_denied")

    def test_owner_list_section_filter(self):
        """R11-14: the owner list hides other-section table orders from staff
        (same predicate as the staff list). t2 is an orphan table (section B
        has no server), so it stays visible inside the actor's branch scope."""
        o = self._orders_fixture()
        # staff_a (branch A, section A): the BRANCH filter dominates —
        # every branch-B order is hidden before the section filter runs,
        # so b_table (orphan t2, but branch B) is NOT visible to staff_a.
        # The section filter's orphan-sharing only matters inside the
        # actor's own branch scope (staff_b below proves it).
        ids_a = self._owner_list_ids(self.staff_a)
        self.assertIn(o["a_table"].id, ids_a)
        self.assertIn(o["a_pickup"].id, ids_a)
        self.assertIn(o["null_pickup"].id, ids_a)
        self.assertNotIn(o["b_table"].id, ids_a)
        self.assertNotIn(o["b_pickup"].id, ids_a)
        self.assertNotIn(o["a_table_b_branch"].id, ids_a)
        self.assertNotIn(o["b_cust_a"].id, ids_a)
        # staff_b (no sections, unscoped for branch): only the section
        # filter applies — the claimed t1 orders hide, the orphan t2
        # order and every pickup stay visible.
        ids_b = self._owner_list_ids(self.staff_b)
        self.assertNotIn(o["a_table"].id, ids_b)
        self.assertNotIn(o["a_table_b_branch"].id, ids_b)
        self.assertIn(o["b_table"].id, ids_b)
        self.assertIn(o["a_pickup"].id, ids_b)
        self.assertIn(o["b_pickup"].id, ids_b)
        self.assertIn(o["null_pickup"].id, ids_b)
        self.assertIn(o["b_cust_a"].id, ids_b)
        ids_owner = self._owner_list_ids(self.owner)
        for key in ("a_table", "b_pickup", "a_pickup", "b_table",
                    "null_pickup", "a_table_b_branch", "b_cust_a"):
            self.assertIn(o[key].id, ids_owner)

    # -- R11-15: branch scoping on owner actions --------------------------------

    def test_delivery_action_cross_branch_403s(self):
        """R11-15: staff_a redispatching a branch-B order 403s before any
        job lookup; the same-branch control reaches the empty lookup."""
        from menu.views import OwnerDeliveryJobActionView

        o = self._orders_fixture()
        resp = self._call(
            OwnerDeliveryJobActionView, "post",
            f"/api/owner/orders/{o['b_pickup'].id}/delivery-action/",
            {"action": "redispatch"}, self.staff_a,
            order_id=o["b_pickup"].id)
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.data["code"], "cross_branch")
        resp = self._call(
            OwnerDeliveryJobActionView, "post",
            f"/api/owner/orders/{o['a_pickup'].id}/delivery-action/",
            {"action": "redispatch"}, self.staff_a,
            order_id=o["a_pickup"].id)
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(resp.data["code"], "no_job")

    def test_wallet_charge_cross_branch_403s_without_debit(self):
        """R11-15: cust_b has no order at branch A — staff_a's charge 403s
        and the wallet is untouched."""
        from menu.views import OwnerWalletChargeView

        o = self._orders_fixture()
        resp = self._call(
            OwnerWalletChargeView, "post", "/api/owner/wallet/charge/",
            {"token": self._pay_token(o["cust_b"]), "amount": "10.00"},
            self.staff_a)
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.data["code"], "cross_branch")
        self.assertEqual(
            self._refetch_customer(o["cust_b"].id).wallet_balance,
            Decimal("100.00"))

    def test_wallet_charge_same_branch_200(self):
        from menu.views import OwnerWalletChargeView

        o = self._orders_fixture()
        resp = self._call(
            OwnerWalletChargeView, "post", "/api/owner/wallet/charge/",
            {"token": self._pay_token(o["cust_a"]), "amount": "10.00"},
            self.staff_a)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(
            self._refetch_customer(o["cust_a"].id).wallet_balance,
            Decimal("90.00"))

    def test_wallet_charge_owner_unaffected(self):
        """Owner is unscoped: charging cust_b (branch-B only) works."""
        from menu.views import OwnerWalletChargeView

        o = self._orders_fixture()
        resp = self._call(
            OwnerWalletChargeView, "post", "/api/owner/wallet/charge/",
            {"token": self._pay_token(o["cust_b"]), "amount": "10.00"},
            self.owner)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(
            self._refetch_customer(o["cust_b"].id).wallet_balance,
            Decimal("90.00"))

    def test_rating_cross_branch_403s_without_row(self):
        """R11-15: cust_b has no order at branch A — staff_a rating them
        403s and writes no CustomerRating row."""
        from accounts.models import CustomerRating
        from menu.views import OwnerCustomerRatingView

        o = self._orders_fixture()
        resp = self._call(
            OwnerCustomerRatingView, "post",
            f"/api/owner/orders/{o['b_pickup'].id}/customer-rating/",
            {"score": 4}, self.staff_a, order_id=o["b_pickup"].id)
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.data["code"], "cross_branch")
        self.assertEqual(
            CustomerRating.objects.filter(
                customer_id=o["cust_b"].id,
                tenant_id=self.tenant_row.id).count(), 0)

    def test_rating_same_branch_200(self):
        from accounts.models import CustomerRating
        from menu.views import OwnerCustomerRatingView

        o = self._orders_fixture()
        resp = self._call(
            OwnerCustomerRatingView, "post",
            f"/api/owner/orders/{o['a_pickup'].id}/customer-rating/",
            {"score": 4}, self.staff_a, order_id=o["a_pickup"].id)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["score"], 4)
        self.assertEqual(
            CustomerRating.objects.filter(
                customer_id=o["cust_a"].id,
                tenant_id=self.tenant_row.id).count(), 1)

    def test_rating_customer_scoped_pin(self):
        """Decision pin (R11-15): the rated order (b_cust_a) sits at branch
        B, but cust_a HAS an order at branch A — rating is allowed."""
        from menu.views import OwnerCustomerRatingView

        o = self._orders_fixture()
        resp = self._call(
            OwnerCustomerRatingView, "post",
            f"/api/owner/orders/{o['b_cust_a'].id}/customer-rating/",
            {"score": 5}, self.staff_a, order_id=o["b_cust_a"].id)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["score"], 5)

    def test_bulk_cross_branch_ids_skipped(self):
        """R11-15: one foreign id no longer blocks the caller's own orders —
        staff_a confirms the branch-A order, the branch-B order is skipped
        (counted in `skipped`) and stays pending."""
        from menu.views import OwnerOrderBulkStatusView

        o = self._orders_fixture()
        resp = self._call(
            OwnerOrderBulkStatusView, "post", "/api/owner/orders/bulk-status/",
            {"order_ids": [o["a_table"].id, o["b_table"].id],
             "status": "confirmed"}, self.staff_a)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["updated"], 1)
        self.assertEqual(resp.data["skipped"], 1)
        self.assertEqual(
            self._refetch_order(o["a_table"].id).status, "confirmed")
        self.assertEqual(
            self._refetch_order(o["b_table"].id).status, "pending")

    def test_bulk_owner_confirms_all(self):
        from menu.views import OwnerOrderBulkStatusView

        o = self._orders_fixture()
        resp = self._call(
            OwnerOrderBulkStatusView, "post", "/api/owner/orders/bulk-status/",
            {"order_ids": [o["a_table"].id, o["b_table"].id],
             "status": "confirmed"}, self.owner)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["updated"], 2)
        self.assertEqual(resp.data["skipped"], 0)
        self.assertEqual(
            self._refetch_order(o["a_table"].id).status, "confirmed")
        self.assertEqual(
            self._refetch_order(o["b_table"].id).status, "confirmed")
