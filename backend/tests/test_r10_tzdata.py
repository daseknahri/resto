"""W10-H (T1, T2, no-PG): DST-safe day windows + tenant-local driver "today".

T1: _campaign_day_window builds both bounds from date components (like
service_day_window's date branch), so a spring-forward day is a 23 h window
and a fall-back day a 25 h window — the 00:00–01:00 hour after a
spring-forward is counted once (by the next day only) and the 23:00–00:00
hour of a fall-back day is counted once (by that day only).

FINDING (recorded — pack premise did not reproduce as a behavioural bug):
on CPython, aware-datetime +/- timedelta is WALL-CLOCK arithmetic, so the
old replace(hour=0) + timedelta(days=1) formula already yields these exact
bounds for Europe/Paris (verified by probe on the laptop venv before the
fix: old and new bounds identical on 2026-03-29, 2026-10-25, 2026-12-01).
The date-component form is the codebase convention (service_day_window)
and makes the DST-safety explicit — plus it adds the now_local test seam
this function lacked, so the bounds are pinned by tests going forward.
The red check for T1 is therefore seam-absence (TypeError on the new
kwarg), not a behavioural failure; the T2 red check is behavioural.

T2: _is_tenant_today is the pure bucketing predicate
driver_earnings_summary uses per job (job's tenant tz; see
driver_service._tenant_timezone). The DB-backed end-to-end behaviour
(Profile lookup, per-job tz, UTC fallback) is proven in
test_r10_tzdata_pg.py against real Postgres.

All tests are unit-level (SimpleTestCase, no real DB). The T2 helper is
imported lazily inside the tests (not at module top) so that a red run
against pre-fix code fails per-test with ImportError instead of erroring
the whole module at collection.
"""
from datetime import datetime, timedelta, timezone as dt_timezone
from types import SimpleNamespace

from django.test import SimpleTestCase

from menu.views import _campaign_day_window

PARIS = "Europe/Paris"
CASA = "Africa/Casablanca"


def _tenant(tz_name):
    return SimpleNamespace(profile=SimpleNamespace(timezone=tz_name))


def _paris(y, mo, d, h=12, minute=0):
    from zoneinfo import ZoneInfo

    return datetime(y, mo, d, h, minute, tzinfo=ZoneInfo(PARIS))


def _casa(y, mo, d, h=12, minute=0):
    from zoneinfo import ZoneInfo

    return datetime(y, mo, d, h, minute, tzinfo=ZoneInfo(CASA))


def _utc(y, mo, d, h=0, minute=0):
    return datetime(y, mo, d, h, minute, tzinfo=dt_timezone.utc)


def _in_window(moment, window):
    start, end = window
    return start <= moment < end


class CampaignDayWindowTests(SimpleTestCase):
    def test_spring_forward_window_is_23_hours(self):
        # Europe/Paris 2026-03-29: 02:00 -> 03:00 (CET +1 -> CEST +2).
        start, end = _campaign_day_window(
            _tenant(PARIS), now_local=_paris(2026, 3, 29, 12)
        )
        self.assertEqual(end - start, timedelta(hours=23))
        self.assertEqual(start, _utc(2026, 3, 28, 23))  # Mar 29 00:00 CET
        self.assertEqual(end, _utc(2026, 3, 29, 22))  # Mar 30 00:00 CEST

    def test_spring_forward_midnight_hour_counted_once(self):
        w29 = _campaign_day_window(_tenant(PARIS), now_local=_paris(2026, 3, 29, 12))
        w30 = _campaign_day_window(_tenant(PARIS), now_local=_paris(2026, 3, 30, 12))
        # Mar 30 00:30 local (Mar 29 22:30 UTC) belongs to Mar 30 ONLY.
        self.assertFalse(_in_window(_utc(2026, 3, 29, 22, 30), w29))
        self.assertTrue(_in_window(_utc(2026, 3, 29, 22, 30), w30))
        # Mar 29 00:30 local (Mar 28 23:30 UTC) belongs to Mar 29.
        self.assertTrue(_in_window(_utc(2026, 3, 28, 23, 30), w29))

    def test_fall_back_window_is_25_hours(self):
        # Europe/Paris 2026-10-25: 03:00 -> 02:00 (CEST +2 -> CET +1).
        start, end = _campaign_day_window(
            _tenant(PARIS), now_local=_paris(2026, 10, 25, 12)
        )
        self.assertEqual(end - start, timedelta(hours=25))
        self.assertEqual(start, _utc(2026, 10, 24, 22))  # Oct 25 00:00 CEST
        self.assertEqual(end, _utc(2026, 10, 25, 23))  # Oct 26 00:00 CET

    def test_fall_back_late_hour_counted_once(self):
        w25 = _campaign_day_window(_tenant(PARIS), now_local=_paris(2026, 10, 25, 12))
        w26 = _campaign_day_window(_tenant(PARIS), now_local=_paris(2026, 10, 26, 12))
        # Oct 25 23:30 local (Oct 25 22:30 UTC) belongs to Oct 25.
        self.assertTrue(_in_window(_utc(2026, 10, 25, 22, 30), w25))
        # Oct 26 00:30 local (Oct 25 23:30 UTC) belongs to Oct 26 ONLY.
        self.assertFalse(_in_window(_utc(2026, 10, 25, 23, 30), w25))
        self.assertTrue(_in_window(_utc(2026, 10, 25, 23, 30), w26))

    def test_normal_day_is_24_hours(self):
        start, end = _campaign_day_window(
            _tenant(PARIS), now_local=_paris(2026, 12, 1, 12)
        )
        self.assertEqual(end - start, timedelta(hours=24))
        self.assertEqual(start, _utc(2026, 11, 30, 23))  # Dec 1 00:00 CET
        self.assertEqual(end, _utc(2026, 12, 1, 23))  # Dec 2 00:00 CET

    def test_casablanca_december_is_utc_midnight(self):
        # Laptop tzdata: Africa/Casablanca is UTC+0 in December 2026, so
        # the window is exactly the UTC calendar day. No offset is ever
        # hand-rolled — this pins the tzdata behaviour, nothing else.
        start, end = _campaign_day_window(
            _tenant(CASA), now_local=_casa(2026, 12, 1, 12)
        )
        self.assertEqual(end - start, timedelta(hours=24))
        self.assertEqual(start, _utc(2026, 12, 1, 0))
        self.assertEqual(end, _utc(2026, 12, 2, 0))

    def test_invalid_tz_falls_back_to_utc(self):
        start, end = _campaign_day_window(
            _tenant("Not/AZone"), now_local=_utc(2026, 12, 1, 12)
        )
        self.assertEqual(start, _utc(2026, 12, 1, 0))
        self.assertEqual(end, _utc(2026, 12, 2, 0))

    def test_default_now_contains_now(self):
        start, end = _campaign_day_window(_tenant(CASA))
        now_utc = datetime.now(dt_timezone.utc)
        self.assertLessEqual(start, now_utc)
        self.assertLess(now_utc, end)
        self.assertIn(end - start, [timedelta(hours=h) for h in (23, 24, 25)])


class IsTenantTodayTests(SimpleTestCase):
    def _helper(self):
        # Lazy import (deliberate): pre-fix this name does not exist, so
        # the red run fails these tests with ImportError instead of
        # erroring the whole module at collection.
        from accounts.driver_service import _is_tenant_today

        return _is_tenant_today

    def test_casablanca_0030_utc_is_previous_local_day(self):
        # The pack case: now is 2026-04-15 23:30 UTC = 2026-04-16 00:30
        # local (Casablanca UTC+1 in April per tzdata), so "today" is
        # Apr 16 locally. An earning at 00:30 UTC Apr 15 (01:30 local)
        # belongs to the PREVIOUS local day; 23:45 UTC (00:45 local Apr 16)
        # belongs to today.
        is_today = self._helper()
        now = _utc(2026, 4, 15, 23, 30)
        self.assertFalse(is_today(_utc(2026, 4, 15, 0, 30), CASA, now))
        self.assertTrue(is_today(_utc(2026, 4, 15, 23, 45), CASA, now))

    def test_paris_midnight_boundary(self):
        is_today = self._helper()
        now = _utc(2026, 12, 2, 0, 30)  # Dec 2 01:30 local (Paris +1)
        self.assertTrue(is_today(_utc(2026, 12, 1, 23, 30), PARIS, now))
        self.assertFalse(is_today(_utc(2026, 12, 1, 22, 30), PARIS, now))

    def test_casablanca_december_matches_utc(self):
        is_today = self._helper()
        now = _utc(2026, 12, 1, 23, 30)  # Dec 1 23:30 local (UTC+0)
        self.assertTrue(is_today(_utc(2026, 12, 1, 0, 30), CASA, now))
        self.assertFalse(is_today(_utc(2026, 11, 30, 23, 30), CASA, now))

    def test_unknown_tz_falls_back_to_utc(self):
        is_today = self._helper()
        now = _utc(2026, 12, 1, 23, 30)
        self.assertTrue(is_today(_utc(2026, 12, 1, 0, 30), "Not/AZone", now))
