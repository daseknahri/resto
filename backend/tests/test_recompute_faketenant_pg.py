"""FakeTenant recompute regression on real Postgres (production seed run, 1 Dec 2026).

The no-PG companion (test_recompute_faketenant.py) pins the resolve branch
with mocks. This file proves it against a real tenant schema, end to end:

  - DIRECT CALL, public schema: both recompute functions called from the
    PUBLIC schema with a FakeTenant (the exact production-seed scenario —
    tenant arg is the FakeTenant, schema_name is a real tenant schema)
    update the public Profile row (rating_avg/rating_count,
    marketplace_promos) with NO exception and NO "Failed to recompute" log.
  - SIGNAL PATH, in-context: creating/deleting a Rating or Promotion inside
    schema_context() — where connection.tenant IS a FakeTenant — refreshes
    the denormalized Profile through the real post_save/post_delete signals
    (the path the seeder actually takes).
  - HAPPY PATH: calling both recomputes with the real Tenant row still
    works (fast path, no extra lookup).

Real-DB TransactionTestCase — skips without Postgres (same _dbprobe pattern
as test_r10_money_reads.py): its own tenant schema is created in setUpClass
and dropped in tearDownClass; _fixture_teardown is overridden because the
stock TRUNCATE cannot run while the tenant schema exists.

Phone base 600980010: reserved for this file (600910010 ... 600970010 are
taken by earlier PG suites). Schema "recompute_fix" is unique to this file.
"""
import itertools
from decimal import Decimal

import pytest
from django.db import connection
from django.test import TransactionTestCase
from django_tenants.postgresql_backend.base import FakeTenant
from django_tenants.utils import schema_context

import _dbprobe

_DB_AVAILABLE = _dbprobe.db_available()

SCHEMA = "recompute_fix"
SLUG = "recompute-fix"

_phone_seq = itertools.count(600980010)


def _uphone():
    return "+212" + str(next(_phone_seq))


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class RecomputeFakeTenantPgTests(TransactionTestCase):
    def _fixture_teardown(self):
        # See test_r10_money_reads.py: the stock TransactionTestCase teardown
        # flush (TRUNCATE) cannot run while this suite's real tenant schema
        # exists (cross-schema FKs menu_order -> accounts_customer). The
        # suite cleans up after itself deterministically instead.
        pass

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from tenancy.models import Plan, Profile, Tenant

        # Defensive: a previous crashed run may have left the schema/row.
        with connection.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
        Tenant.objects.filter(schema_name=SCHEMA).delete()
        cls._plan = Plan.objects.create(
            name="Recompute fix plan", code="recompute-fix-plan"
        )
        tenant = Tenant(
            schema_name=SCHEMA,
            name="Recompute Fix Tenant",
            slug=SLUG,
            plan=cls._plan,
        )
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant
        Profile.objects.get_or_create(tenant=tenant)

    @classmethod
    def tearDownClass(cls):
        try:
            # Delete the suite's public-schema customers (phone base
            # 600980010) INSIDE the tenant schema while it still exists:
            # deleting a Customer on the public schema makes Django's
            # collector query tenant-only tables (menu_loyaltytransaction)
            # and raises ProgrammingError — the same trap the TEST seeder's
            # _wipe_test_tenant works around. Inside schema_context the
            # collector sees the tenant tables and the delete succeeds.
            from accounts.models import Customer

            with schema_context(SCHEMA):
                Customer.objects.filter(phone__startswith="+212600980").delete()
            with connection.cursor() as cur:
                cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
            cls.tenant_row.delete()
            from tenancy.models import Plan

            Plan.objects.filter(code="recompute-fix-plan").delete()
        finally:
            super().tearDownClass()

    def setUp(self):
        super().setUp()
        from accounts.models import Customer

        with schema_context(SCHEMA):
            from menu.models import Branch, Order, Promotion, Rating

            Rating.objects.all().delete()
            Promotion.objects.all().delete()
            Order.objects.all().delete()
            Branch.objects.all().delete()
            self._branch = Branch.objects.create(
                name="Recompute Fix", slug="main",
                is_default=True, is_active=True,
            )
        # A fresh customer per test (phone base 600980010, reserved here).
        self._customer = Customer.objects.create(
            name="Recompute Tester", wallet_balance=Decimal("0"),
            phone=_uphone(), phone_verified=True,
        )
        self._reset_profile()

    # ── helpers ──────────────────────────────────────────────────────────

    def _reset_profile(self):
        """Stale denorm values out, so each test proves its own recompute."""
        from tenancy.models import Profile

        Profile.objects.filter(tenant=self.tenant_row).update(
            rating_avg=None, rating_count=0, marketplace_promos=[]
        )

    def _profile(self):
        from tenancy.models import Profile

        return Profile.objects.get(tenant=self.tenant_row)

    def _make_order(self, number):
        from menu.models import Order

        with schema_context(SCHEMA):
            return Order.objects.create(
                order_number=number,
                source=Order.Source.MARKETPLACE,
                status=Order.Status.COMPLETED,
                payment_status=Order.PaymentStatus.PAID,
                customer_name="Recompute Tester",
                customer_phone=self._customer.phone,
                total=Decimal("50.00"),
                wallet_amount_paid=Decimal("0.00"),
                delivery_fee=Decimal("0.00"),
                commission_amount=Decimal("0.00"),
                commission_rate_applied=Decimal("0.00"),
                currency="MAD",
                branch=self._branch,
            )

    def _make_rating(self, order, score):
        from menu.models import Rating

        with schema_context(SCHEMA):
            return Rating.objects.create(
                order=order, customer=self._customer,
                score=score, comment="",
            )

    def _make_promo(self, discount="20.00"):
        from menu.models import Promotion

        with schema_context(SCHEMA):
            return Promotion.objects.create(
                name="Recompute promo",
                promo_type=Promotion.Type.PERCENTAGE,
                discount_value=Decimal(discount),
                is_active=True,
                code="",
            )

    # ── ratings ──────────────────────────────────────────────────────────

    def test_rating_recompute_from_public_schema_with_faketenant(self):
        """DIRECT CALL, public schema, FakeTenant caller: Profile gets 4.0/2."""
        from menu.ratings import recompute_tenant_rating

        order1 = self._make_order("ORD-RFX-1")
        order2 = self._make_order("ORD-RFX-2")
        self._make_rating(order1, 5)
        self._make_rating(order2, 3)
        # The signal path already refreshed the Profile on create; reset so
        # this test proves the DIRECT call, not the leftover signal effect.
        self._reset_profile()
        with self.assertNoLogs("menu.ratings", level="ERROR"):
            # Exact production-seed scenario: called from the PUBLIC schema,
            # tenant arg is the FakeTenant, schema_name is the real schema.
            with schema_context("public"):
                recompute_tenant_rating(FakeTenant(schema_name=SCHEMA))
        profile = self._profile()
        self.assertEqual(profile.rating_avg, Decimal("4.0"))
        self.assertEqual(profile.rating_count, 2)

    def test_rating_signal_updates_profile_inside_schema_context(self):
        """SIGNAL PATH: Rating created inside schema_context (connection.tenant
        is a FakeTenant there) refreshes the Profile via the real signal."""
        order = self._make_order("ORD-RFX-3")
        self._reset_profile()
        with self.assertNoLogs("menu.ratings", level="ERROR"), \
                self.assertNoLogs("menu.signals", level="ERROR"):
            self._make_rating(order, 5)
        profile = self._profile()
        self.assertEqual(profile.rating_avg, Decimal("5.0"))
        self.assertEqual(profile.rating_count, 1)

    def test_rating_delete_via_faketenant_clears_empty_edge(self):
        """Deleting the last rating inside schema_context leaves avg=None/0."""
        order1 = self._make_order("ORD-RFX-4")
        order2 = self._make_order("ORD-RFX-5")
        rating1 = self._make_rating(order1, 5)
        rating2 = self._make_rating(order2, 1)
        self.assertEqual(self._profile().rating_count, 2)
        from menu.models import Rating

        with self.assertNoLogs("menu.ratings", level="ERROR"):
            with schema_context(SCHEMA):
                Rating.objects.filter(pk__in=[rating1.pk, rating2.pk]).delete()
        # .delete() on a queryset fires post_delete per row -> recompute.
        profile = self._profile()
        self.assertIsNone(profile.rating_avg)
        self.assertEqual(profile.rating_count, 0)

    # ── promos ───────────────────────────────────────────────────────────

    def test_promos_recompute_from_public_schema_with_faketenant(self):
        """DIRECT CALL, public schema, FakeTenant caller: promos denormalized."""
        from menu.promos_denorm import recompute_tenant_promos

        self._make_promo("20.00")
        self._reset_profile()
        with self.assertNoLogs("menu.promos_denorm", level="ERROR"):
            with schema_context("public"):
                recompute_tenant_promos(FakeTenant(schema_name=SCHEMA))
        promos = self._profile().marketplace_promos
        self.assertEqual(len(promos), 1)
        self.assertEqual(promos[0]["promo_type"], "percentage")
        self.assertEqual(promos[0]["discount_value"], "20.00")

    def test_promos_signal_updates_profile_inside_schema_context(self):
        """SIGNAL PATH: Promotion created inside schema_context (FakeTenant
        connection.tenant) refreshes the Profile via the real signal."""
        self._reset_profile()
        with self.assertNoLogs("menu.promos_denorm", level="ERROR"), \
                self.assertNoLogs("menu.signals", level="ERROR"):
            self._make_promo("15.00")
        promos = self._profile().marketplace_promos
        self.assertEqual(len(promos), 1)
        self.assertEqual(promos[0]["discount_value"], "15.00")

    def test_promos_delete_via_faketenant_writes_empty_list(self):
        """Deleting the last promo inside schema_context leaves an empty list."""
        promo = self._make_promo("10.00")
        self.assertEqual(len(self._profile().marketplace_promos), 1)
        from menu.models import Promotion

        with self.assertNoLogs("menu.promos_denorm", level="ERROR"):
            with schema_context(SCHEMA):
                Promotion.objects.filter(pk=promo.pk).delete()
        self.assertEqual(self._profile().marketplace_promos, [])

    # ── happy path (real tenant row) ─────────────────────────────────────

    def test_real_tenant_arg_still_works_for_both(self):
        """HAPPY PATH: both recomputes with the real Tenant row still work."""
        from menu.promos_denorm import recompute_tenant_promos
        from menu.ratings import recompute_tenant_rating
        from tenancy.models import Tenant

        order = self._make_order("ORD-RFX-6")
        self._make_rating(order, 4)
        self._make_promo("30.00")
        self._reset_profile()
        tenant = Tenant.objects.get(schema_name=SCHEMA)
        recompute_tenant_rating(tenant)
        recompute_tenant_promos(tenant)
        profile = self._profile()
        self.assertEqual(profile.rating_avg, Decimal("4.0"))
        self.assertEqual(profile.rating_count, 1)
        self.assertEqual(len(profile.marketplace_promos), 1)
        self.assertEqual(profile.marketplace_promos[0]["discount_value"], "30.00")

    def test_public_schema_faketenant_is_noop(self):
        """A FakeTenant for the public schema short-circuits (no Rating table)."""
        from menu.promos_denorm import recompute_tenant_promos
        from menu.ratings import recompute_tenant_rating

        recompute_tenant_rating(FakeTenant(schema_name="public"))
        recompute_tenant_promos(FakeTenant(schema_name="public"))
        profile = self._profile()
        self.assertIsNone(profile.rating_avg)
        self.assertEqual(profile.rating_count, 0)
        self.assertEqual(profile.marketplace_promos, [])
