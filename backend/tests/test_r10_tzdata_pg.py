"""W10-H (T1, T2, with-PG): tzdata smalls end-to-end against real Postgres.

T1: _campaign_day_window against a real tenant Profile (Europe/Paris) +
the OwnerCampaignView's exact count filter ([start, end)) over Campaign
rows at the DST edge instants: the spring-forward 00:00–01:00 hour and the
fall-back 23:00–00:00 hour are each counted exactly once.

T2: driver_earnings_summary buckets earned_today/deliveries_today by the
JOB'S tenant-local day. The pack case: an earning delivered at 00:30 UTC
for an Africa/Casablanca driver, seen when local time is already the next
day (2026-04-15 23:30 UTC = 2026-04-16 00:30 local, tzdata +1 in April),
lands in the PREVIOUS local day's bucket — the old server-UTC-midnight
code counted it in "today". A multi-tenant test proves the per-job rule:
with payouts chosen so per-job (30.00 / 2), Casablanca-only (10.00 / 1)
and Paris-only (37.00 / 3) bucketing all disagree, only per-job matches.

Companion to test_r10_tzdata.py (no-PG function units). Pattern copied
from test_r10_table_floor_pg.py: real-DB TransactionTestCase, tenant
schema created in setUpClass and dropped in tearDownClass,
_fixture_teardown overridden because the stock TRUNCATE cannot run while
the tenant schema exists.

Phone base 600950010 — reserved for this file. The 600910010 base belongs
to test_r10_money_reads.py / test_customer_topup_status.py, 600920010 to
test_r10_owner_clock_in_gate_pg.py, 600930010 to
test_r10_money_leftovers_pg.py, and 600940010 to
test_r10_table_floor_pg.py. (Standing note from W10-F: a shared base
collides on the public-schema Customer phone unique constraint.)

NOTE on Morocco offsets (W10-H): no offset is ever hand-rolled here or
in production — Africa/Casablanca comes from tzdata via ZoneInfo (the
tenant tz contract). The laptop tzdata gives UTC+1 in April 2026 and
UTC+0 in December 2026; the tests below pin the April +1 case (the
discriminating one) and the December UTC+0 case (no behaviour change).
"""
import itertools
import uuid
from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal

import pytest
from django.test import TransactionTestCase
from django_tenants.utils import schema_context

import _dbprobe

_DB_AVAILABLE = _dbprobe.db_available()

SCHEMA = "r10_tzdata"
SCHEMA2 = "r10-tzdata-paris"

_phone_seq = itertools.count(600950010)


def _uphone():
    return "+212" + str(next(_phone_seq))


def _utc(y, mo, d, h=0, minute=0):
    return datetime(y, mo, d, h, minute, tzinfo=dt_timezone.utc)


def _paris(y, mo, d, h=12, minute=0):
    from zoneinfo import ZoneInfo

    return datetime(y, mo, d, h, minute, tzinfo=ZoneInfo("Europe/Paris"))


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class TzdataPgTests(TransactionTestCase):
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

        # Defensive: a previous crashed run may have left the schema/rows.
        with connection.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
        Tenant.objects.filter(schema_name=SCHEMA).delete()
        Tenant.objects.filter(schema_name=SCHEMA2).delete()
        Plan.objects.filter(code="r10-tzdata").delete()
        cls._plan = Plan.objects.create(name="R10 tzdata plan", code="r10-tzdata")
        tenant = Tenant(
            schema_name=SCHEMA,
            name="R10 Tzdata Tenant",
            slug="r10-tzdata",
            plan=cls._plan,
        )
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant

        # Second tenant WITHOUT a schema (jobs only reference tenant_id):
        # its Profile carries the Paris tz for the multi-tenant T2 test.
        tenant2 = Tenant(
            schema_name=SCHEMA2,
            name="R10 Tzdata Paris Tenant",
            slug="r10-tzdata-paris",
            plan=cls._plan,
        )
        tenant2.auto_create_schema = False
        tenant2.save()
        cls.tenant2_row = tenant2

    @classmethod
    def tearDownClass(cls):
        try:
            from django.db import connection
            from tenancy.models import Plan

            with connection.cursor() as cur:
                cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
            # Profile rows cascade from the Tenant delete; tenant2 never
            # had a schema, so its row delete is a plain row delete.
            cls.tenant2_row.delete()
            cls.tenant_row.delete()
            Plan.objects.filter(code="r10-tzdata").delete()
        finally:
            super().tearDownClass()

    def setUp(self):
        super().setUp()
        from django.core.cache import cache

        cache.clear()
        from tenancy.models import Profile

        Profile.objects.update_or_create(
            tenant=self.tenant_row,
            defaults={"timezone": "Africa/Casablanca"},
        )
        Profile.objects.update_or_create(
            tenant=self.tenant2_row,
            defaults={"timezone": "Europe/Paris"},
        )
        with schema_context(SCHEMA):
            from menu.models import Campaign

            Campaign.objects.all().delete()

    # -- helpers ---------------------------------------------------------

    def _driver(self):
        from accounts.models import Customer

        return Customer.objects.create(
            name="Tzdata Driver", phone=_uphone(), phone_verified=True,
            is_driver=True,
        )

    def _deliver(self, driver, payout, delivered_at, tenant_id=None):
        from accounts.models import DeliveryJob

        return DeliveryJob.objects.create(
            tenant_id=tenant_id if tenant_id is not None else self.tenant_row.id,
            order_number=f"TZ-{uuid.uuid4().hex[:8]}",
            driver=driver,
            status=DeliveryJob.Status.DELIVERED,
            driver_payout=Decimal(payout),
            delivered_at=delivered_at,
        )

    def _set_tz(self, tz_name):
        from tenancy.models import Profile

        Profile.objects.filter(tenant=self.tenant_row).update(timezone=tz_name)

    def _fresh_tenant(self):
        from tenancy.models import Tenant

        # _campaign_day_window reads tenant.profile; fetch fresh so no
        # cached reverse OneToOne from setUpClass can go stale.
        return Tenant.objects.get(pk=self.tenant_row.id)

    def _make_campaign(self, created_at):
        from menu.models import Campaign

        with schema_context(SCHEMA):
            camp = Campaign.objects.create(
                title="T", message="M", audience_count=0, sent_count=0,
            )
            # created_at is auto_now_add: override it with an UPDATE.
            Campaign.objects.filter(pk=camp.pk).update(created_at=created_at)
            return camp

    def _campaign_count(self, start, end):
        # The OwnerCampaignView's exact count filter.
        from menu.models import Campaign

        with schema_context(SCHEMA):
            return Campaign.objects.filter(
                created_at__gte=start, created_at__lt=end,
            ).count()

    # -- T1 --------------------------------------------------------------

    def test_campaign_spring_forward_counts_midnight_hour_once(self):
        from menu.views import _campaign_day_window

        self._set_tz("Europe/Paris")
        start, end = _campaign_day_window(
            self._fresh_tenant(), now_local=_paris(2026, 3, 29, 12)
        )
        self.assertEqual(end - start, timedelta(hours=23))
        self.assertEqual(start, _utc(2026, 3, 28, 23))
        self.assertEqual(end, _utc(2026, 3, 29, 22))
        # Mar 29 00:30 local (in-window) vs Mar 30 00:30 local (next day).
        self._make_campaign(_utc(2026, 3, 28, 23, 30))
        self._make_campaign(_utc(2026, 3, 29, 22, 30))
        self.assertEqual(self._campaign_count(start, end), 1)

    def test_campaign_fall_back_counts_late_hour_once(self):
        from menu.views import _campaign_day_window

        self._set_tz("Europe/Paris")
        start, end = _campaign_day_window(
            self._fresh_tenant(), now_local=_paris(2026, 10, 25, 12)
        )
        self.assertEqual(end - start, timedelta(hours=25))
        self.assertEqual(start, _utc(2026, 10, 24, 22))
        self.assertEqual(end, _utc(2026, 10, 25, 23))
        # Oct 25 23:30 local (in-window) vs Oct 26 00:30 local (next day).
        self._make_campaign(_utc(2026, 10, 25, 22, 30))
        self._make_campaign(_utc(2026, 10, 25, 23, 30))
        self.assertEqual(self._campaign_count(start, end), 1)

    # -- T2 --------------------------------------------------------------

    def test_0030_utc_earning_in_previous_local_day(self):
        from accounts.driver_service import driver_earnings_summary

        d = self._driver()
        # now: 2026-04-15 23:30 UTC = 2026-04-16 00:30 local (Casablanca
        # UTC+1 in April per tzdata), so local "today" is Apr 16.
        now = _utc(2026, 4, 15, 23, 30)
        self._deliver(d, "50", _utc(2026, 4, 15, 0, 30))  # 01:30 local Apr 15
        self._deliver(d, "30", _utc(2026, 4, 15, 23, 45))  # 00:45 local Apr 16
        s = driver_earnings_summary(d.id, now=now)
        self.assertEqual(s["earned_today"], Decimal("30.00"))
        self.assertEqual(s["deliveries_today"], 1)
        self.assertEqual(s["earned"], Decimal("80.00"))  # lifetime untouched

    def test_multi_tenant_driver_uses_each_jobs_tenant_tz(self):
        from accounts.driver_service import driver_earnings_summary

        d = self._driver()
        now = _utc(2026, 4, 15, 23, 30)
        t1 = self.tenant_row.id  # Casablanca (+1)
        t2 = self.tenant2_row.id  # Paris (+2)
        self._deliver(d, "10", _utc(2026, 4, 15, 23, 45), tenant_id=t1)
        # Casa Apr 16 00:45 -> today.
        self._deliver(d, "7", _utc(2026, 4, 15, 22, 30), tenant_id=t1)
        # Casa Apr 15 23:30 -> NOT today (Paris 00:30 would say today).
        self._deliver(d, "20", _utc(2026, 4, 15, 22, 30), tenant_id=t2)
        # Paris Apr 16 00:30 -> today (Casa 23:30 would say not today).
        self._deliver(d, "40", _utc(2026, 4, 15, 21, 30), tenant_id=t2)
        # Paris Apr 15 23:30 -> NOT today.
        s = driver_earnings_summary(d.id, now=now)
        # Per-job: 10 + 20 = 30.00 / 2. Casablanca-only would give
        # 10.00 / 1; Paris-only would give 37.00 / 3 — all three disagree,
        # so only the per-job rule matches.
        self.assertEqual(s["earned_today"], Decimal("30.00"))
        self.assertEqual(s["deliveries_today"], 2)

    def test_december_casablanca_matches_utc(self):
        from accounts.driver_service import driver_earnings_summary

        d = self._driver()
        # Casablanca is UTC+0 in December per tzdata: local == UTC, so the
        # old and new bucketing agree here (control — no behaviour change).
        now = _utc(2026, 12, 1, 23, 30)
        self._deliver(d, "50", _utc(2026, 12, 1, 0, 30))
        self._deliver(d, "25", _utc(2026, 11, 30, 23, 30))
        s = driver_earnings_summary(d.id, now=now)
        self.assertEqual(s["earned_today"], Decimal("50.00"))
        self.assertEqual(s["deliveries_today"], 1)

    def test_missing_tenant_profile_falls_back_to_utc(self):
        from accounts.driver_service import driver_earnings_summary

        d = self._driver()
        now = _utc(2026, 12, 1, 23, 30)
        # tenant_id with no Tenant/Profile row at all: UTC fallback, no crash.
        self._deliver(d, "50", _utc(2026, 12, 1, 0, 30), tenant_id=999999)
        s = driver_earnings_summary(d.id, now=now)
        self.assertEqual(s["earned_today"], Decimal("50.00"))
        self.assertEqual(s["deliveries_today"], 1)
