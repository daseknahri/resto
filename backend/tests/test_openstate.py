"""
Unit tests for the shared open-state helper tenancy.openstate — the SINGLE source of
truth for the "is the restaurant open right now?" schedule-window rule.

Covers:
  - schedule_open_now: window True / False / None semantics (half-open [open, close)).
  - tenant_local_now: timezone fallback chain
        (profile.timezone → settings.TIME_ZONE → UTC) incl. blank tz and invalid tz.
  - A PARITY test proving the WINDOW verdict is identical across the three callers
    (menu.views._schedule_open / accounts.views._compute_is_open_now /
    tenancy.serializers.ProfileSerializer.get_is_open_now) for the same profile +
    schedule + instant, modulo each caller's documented extra guards.

Unit-level (SimpleTestCase — pure functions + mocks, no DB).
"""
import datetime as dt_module
from datetime import timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, override_settings

from tenancy.openstate import is_closure_date, schedule_open_now, tenant_local_now, tenant_timezone


_KEYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def _sched_for(dt, *, open_="09:00", close_="18:00", enabled=True):
    """One-day schedule keyed to the given datetime's weekday."""
    return {_KEYS[dt.weekday()]: {"enabled": enabled, "open": open_, "close": close_}}


# ══════════════════════════════════════════════════════════════════════════════
# schedule_open_now — the window rule
# ══════════════════════════════════════════════════════════════════════════════

class ScheduleOpenNowTests(SimpleTestCase):

    # 2024-06-03 is a Monday.
    _MON_12H = dt_module.datetime(2024, 6, 3, 12, 0, tzinfo=timezone.utc)

    # ── None: unconfigured ───────────────────────────────────────────────────
    def test_none_schedule_returns_none(self):
        self.assertIsNone(schedule_open_now(None, self._MON_12H))

    def test_empty_dict_returns_none(self):
        self.assertIsNone(schedule_open_now({}, self._MON_12H))

    def test_non_dict_returns_none(self):
        self.assertIsNone(schedule_open_now("09:00-22:00", self._MON_12H))

    def test_no_enabled_day_returns_none(self):
        self.assertIsNone(schedule_open_now({"mon": {"enabled": False}}, self._MON_12H))

    # ── True / False: open window ─────────────────────────────────────────────
    def test_within_window_returns_true(self):
        self.assertTrue(schedule_open_now(_sched_for(self._MON_12H, open_="09:00", close_="18:00"), self._MON_12H))

    def test_before_open_returns_false(self):
        early = self._MON_12H.replace(hour=8)
        self.assertFalse(schedule_open_now(_sched_for(early, open_="09:00", close_="18:00"), early))

    def test_at_close_is_exclusive_returns_false(self):
        at_close = self._MON_12H.replace(hour=18, minute=0)
        self.assertFalse(schedule_open_now(_sched_for(at_close, open_="09:00", close_="18:00"), at_close))

    def test_just_before_close_returns_true(self):
        almost = self._MON_12H.replace(hour=17, minute=59)
        self.assertTrue(schedule_open_now(_sched_for(almost, open_="09:00", close_="18:00"), almost))

    def test_today_missing_from_schedule_returns_false(self):
        # Schedule only has Tuesday enabled; "now" is Monday → False (not None).
        tue = self._MON_12H.replace(day=4)  # 2024-06-04 is Tuesday
        sched = _sched_for(tue, open_="09:00", close_="18:00")
        self.assertFalse(schedule_open_now(sched, self._MON_12H))

    def test_today_disabled_returns_false(self):
        sched = {"mon": {"enabled": False, "open": "09:00", "close": "18:00"},
                 "tue": {"enabled": True, "open": "09:00", "close": "18:00"}}
        self.assertFalse(schedule_open_now(sched, self._MON_12H))

    def test_blank_open_returns_false(self):
        sched = {"mon": {"enabled": True, "open": "", "close": "18:00"}}
        self.assertFalse(schedule_open_now(sched, self._MON_12H))

    def test_blank_close_returns_false(self):
        sched = {"mon": {"enabled": True, "open": "09:00", "close": ""}}
        self.assertFalse(schedule_open_now(sched, self._MON_12H))


# ══════════════════════════════════════════════════════════════════════════════
# schedule_open_now — OVERNIGHT (wraparound) windows: close earlier than open
# ══════════════════════════════════════════════════════════════════════════════

class ScheduleOpenNowOvernightTests(SimpleTestCase):
    """A late-night venue open 18:00–02:00 spans midnight: open from `open` to
    end-of-day AND from start-of-day up to (but not incl.) `close` — but under
    R9-12 the start-of-day leg belongs to YESTERDAY's entry, not today's.
    Regression guard for the old non-wraparound `open <= current < close` rule,
    which reported such a window as closed all evening (because '18:00' <=
    '20:00' < '02:00' is false)."""

    # 2024-06-03 is a Monday. Most instants stay on Monday (only the hour
    # changes) so they hit the same Monday overnight entry; the after-midnight
    # test uses Tuesday 01:00 — under R9-12 the tail belongs to YESTERDAY's
    # entry, so Monday 01:00 (no Sunday entry) is closed and Tuesday 01:00
    # (Monday's tail) is open.
    _OPEN = "18:00"
    _CLOSE = "02:00"

    def _sched(self):
        return {"mon": {"enabled": True, "open": self._OPEN, "close": self._CLOSE}}

    def _at(self, hour, minute=0, day=3):
        return dt_module.datetime(2024, 6, day, hour, minute, tzinfo=timezone.utc)

    def test_evening_before_midnight_is_open(self):
        # 20:00 is inside the evening leg [18:00, 24:00).
        self.assertTrue(schedule_open_now(self._sched(), self._at(20)))

    def test_after_midnight_before_close_is_open(self):
        # R9-12: Tuesday 01:00 is inside the tail of MONDAY's 18:00-02:00
        # window (the after-midnight leg belongs to yesterday's entry).
        self.assertTrue(schedule_open_now(self._sched(), self._at(1, day=4)))

    def test_after_midnight_without_yesterday_entry_is_closed(self):
        # R9-12: Monday 01:00 is NOT Monday's window (it starts at 18:00) —
        # it would be Sunday's tail, and Sunday has no entry here.
        self.assertFalse(schedule_open_now(self._sched(), self._at(1)))

    def test_just_after_close_is_closed(self):
        # 03:00 is past the 02:00 close and before the 18:00 re-open → closed.
        self.assertFalse(schedule_open_now(self._sched(), self._at(3)))

    def test_midday_gap_is_closed(self):
        # 12:00 is in the daytime gap between close (02:00) and open (18:00) → closed.
        self.assertFalse(schedule_open_now(self._sched(), self._at(12)))

    def test_at_close_boundary_is_exclusive(self):
        # 02:00 exactly is the close → excluded, matching same-day [open, close).
        self.assertFalse(schedule_open_now(self._sched(), self._at(2)))

    def test_at_open_boundary_is_inclusive(self):
        # 18:00 exactly is the open → included, matching same-day [open, close).
        self.assertTrue(schedule_open_now(self._sched(), self._at(18)))

    def test_normal_same_day_window_still_open(self):
        # Sanity: the same-day branch is untouched — 12:00 inside 09:00–18:00 is open.
        sched = {"mon": {"enabled": True, "open": "09:00", "close": "18:00"}}
        self.assertTrue(schedule_open_now(sched, self._at(12)))

    def test_normal_same_day_window_still_closed_after_close(self):
        sched = {"mon": {"enabled": True, "open": "09:00", "close": "18:00"}}
        self.assertFalse(schedule_open_now(sched, self._at(20)))

    def test_equal_open_and_close_is_closed(self):
        # Zero-length / ambiguous window. The editor rejects saving this; if it is
        # ever persisted anyway, treat it as closed rather than silently "always open".
        sched = {"mon": {"enabled": True, "open": "09:00", "close": "09:00"}}
        self.assertFalse(schedule_open_now(sched, self._at(9)))
        self.assertFalse(schedule_open_now(sched, self._at(12)))


# ══════════════════════════════════════════════════════════════════════════════
# schedule_open_now — OVERNIGHT windows ACROSS days (R9-12): the tail belongs
# to yesterday
# ══════════════════════════════════════════════════════════════════════════════

class ScheduleOpenNowOvernightCrossDayTests(SimpleTestCase):
    """The after-midnight leg of an overnight window belongs to YESTERDAY's
    entry — the existing single-day overnight tests never cross midnight into a
    differently-configured day, so a late-night venue was reported open when
    closed (or closed when open) between midnight and close."""

    # 2024-06-07 is a Friday; 2024-06-08 is the Saturday after it.
    _SAT_01H = dt_module.datetime(2024, 6, 8, 1, 0, tzinfo=timezone.utc)

    def test_friday_window_still_open_saturday_early(self):
        # Friday 18:00-02:00, Saturday closed: Saturday 01:00 is still Friday's
        # window (the tail), so the venue is open.
        sched = {
            "fri": {"enabled": True, "open": "18:00", "close": "02:00"},
            "sat": {"enabled": False, "open": "18:00", "close": "02:00"},
        }
        self.assertTrue(schedule_open_now(sched, self._SAT_01H))

    def test_saturday_window_not_yet_open_saturday_early(self):
        # Friday closed, Saturday 18:00-02:00: Saturday 01:00 is NOT Saturday's
        # window (it does not start until 18:00), so the venue is closed — the
        # old code read today's entry and returned True here.
        sched = {
            "fri": {"enabled": False, "open": "18:00", "close": "02:00"},
            "sat": {"enabled": True, "open": "18:00", "close": "02:00"},
        }
        self.assertFalse(schedule_open_now(sched, self._SAT_01H))

    def _gate_and_serializer(self, sched, instant, closure_dates=frozenset()):
        """(order-gate verdict, menu-serializer verdict) for one instant."""
        from menu.views import _is_restaurant_currently_open
        from tenancy.serializers import ProfileSerializer

        prof = SimpleNamespace(
            is_open=True,
            is_menu_temporarily_disabled=False,
            business_hours_schedule=sched,
            timezone="UTC",
        )
        cls = _closure_cls_matching(closure_dates)
        with patch("menu.models.ClosureDate", cls):
            with patch("datetime.datetime", _tz_aware_mock_dt(instant)):
                a = _is_restaurant_currently_open(prof)
                b = ProfileSerializer.__new__(ProfileSerializer).get_is_open_now(prof)
        return bool(a), bool(b)

    def test_cross_day_pair_through_gate_and_serializer(self):
        # Same pair as the unit tests, through the two closure-checking callers.
        fri_open = {
            "fri": {"enabled": True, "open": "18:00", "close": "02:00"},
            "sat": {"enabled": False, "open": "18:00", "close": "02:00"},
        }
        sat_open = {
            "fri": {"enabled": False, "open": "18:00", "close": "02:00"},
            "sat": {"enabled": True, "open": "18:00", "close": "02:00"},
        }
        self.assertEqual(self._gate_and_serializer(fri_open, self._SAT_01H), (True, True))
        self.assertEqual(self._gate_and_serializer(sat_open, self._SAT_01H), (False, False))

    def test_closure_date_today_does_not_cut_in_flight_tail(self):
        # R9-12 closure decision: Saturday is a closure date, but the window
        # started Friday — the tail is NOT cut at midnight; the venue stays open
        # at Saturday 01:00 (stranding a live overnight service otherwise).
        sched = {
            "fri": {"enabled": True, "open": "18:00", "close": "02:00"},
            "sat": {"enabled": False, "open": "18:00", "close": "02:00"},
        }
        sat = dt_module.date(2024, 6, 8)
        self.assertEqual(self._gate_and_serializer(sched, self._SAT_01H, {sat}), (True, True))

    def test_closure_date_on_window_start_day_closes_tail(self):
        # The same tail, but FRIDAY is the closure date — the window started on
        # the closure date, so the venue is closed at Saturday 01:00.
        sched = {
            "fri": {"enabled": True, "open": "18:00", "close": "02:00"},
            "sat": {"enabled": False, "open": "18:00", "close": "02:00"},
        }
        fri = dt_module.date(2024, 6, 7)
        self.assertEqual(self._gate_and_serializer(sched, self._SAT_01H, {fri}), (False, False))


# ══════════════════════════════════════════════════════════════════════════════
# tenant_local_now — timezone resolution / fallback chain
# ══════════════════════════════════════════════════════════════════════════════

class TenantLocalNowTests(SimpleTestCase):

    def test_uses_profile_timezone(self):
        now = tenant_local_now(SimpleNamespace(timezone="America/New_York"))
        self.assertIsNotNone(now.tzinfo)
        self.assertEqual(str(now.tzinfo), "America/New_York")

    @override_settings(TIME_ZONE="Africa/Casablanca")
    def test_blank_timezone_falls_back_to_settings_time_zone(self):
        now = tenant_local_now(SimpleNamespace(timezone=""))
        self.assertEqual(str(now.tzinfo), "Africa/Casablanca")

    @override_settings(TIME_ZONE="Africa/Casablanca")
    def test_missing_timezone_attr_falls_back_to_settings(self):
        now = tenant_local_now(SimpleNamespace())  # no .timezone attribute
        self.assertEqual(str(now.tzinfo), "Africa/Casablanca")

    def test_invalid_timezone_falls_back_to_utc(self):
        now = tenant_local_now(SimpleNamespace(timezone="Not/AZone"))
        self.assertIsNotNone(now.tzinfo)
        self.assertEqual(now.utcoffset().total_seconds(), 0)  # UTC

    @override_settings(TIME_ZONE="")
    def test_blank_settings_and_blank_profile_falls_back_to_utc(self):
        now = tenant_local_now(SimpleNamespace(timezone=""))
        self.assertEqual(now.utcoffset().total_seconds(), 0)  # UTC


# ══════════════════════════════════════════════════════════════════════════════
# tenant_timezone — the SHARED resolver so the reservation slot GRID
# (menu.views.SlotAvailabilityView) and the capacity FLOORING
# (sales.views._slot_would_oversell) can't drift (they did: grid was UTC, check
# used the tenant tz — a non-UTC tenant's grid disagreed with accept/reject).
# ══════════════════════════════════════════════════════════════════════════════

class TenantTimezoneTests(SimpleTestCase):

    def test_returns_tzinfo_for_profile_timezone(self):
        tz = tenant_timezone(SimpleNamespace(timezone="Africa/Casablanca"))
        self.assertEqual(str(tz), "Africa/Casablanca")

    @override_settings(TIME_ZONE="Africa/Casablanca")
    def test_blank_profile_falls_back_to_settings(self):
        self.assertEqual(str(tenant_timezone(SimpleNamespace(timezone=""))), "Africa/Casablanca")

    def test_invalid_timezone_falls_back_to_utc(self):
        import datetime as _d
        tz = tenant_timezone(SimpleNamespace(timezone="Not/AZone"))
        self.assertEqual(_d.datetime(2024, 6, 3, tzinfo=tz).utcoffset().total_seconds(), 0)

    def test_slot_grid_and_capacity_flooring_use_the_same_tz(self):
        # The whole point: both callers resolve the tenant tz through THIS function, so
        # for the same profile they agree on the slot boundary. Verify the grid builder
        # and the flooring math land on the identical slot start for a non-UTC tenant.
        import datetime as _d
        from menu.views import _build_day_slots
        profile = SimpleNamespace(timezone="Africa/Casablanca")
        tz = tenant_timezone(profile)
        # 19:30 local booking → floors to the 19:00 slot with 60-min slots.
        booked_local = _d.datetime(2024, 6, 3, 19, 30, tzinfo=tz)
        slots = _build_day_slots(_d.date(2024, 6, 3), 60, tz)
        floored = booked_local.replace(minute=0, second=0, microsecond=0)
        self.assertIn(floored, slots)


# ══════════════════════════════════════════════════════════════════════════════
# is_closure_date — the SHARED holiday/closure lookup (serializer is_open_now, the
# cached /api/meta/ recompute, the direct order-acceptance gate, advance scheduling)
# ══════════════════════════════════════════════════════════════════════════════

def _closure_cls_matching(dates):
    """Mock menu.models.ClosureDate whose .objects.filter(date=D).exists() is True
    iff D is in `dates` — lets a test declare exactly which calendar days are
    closure dates."""
    cls = MagicMock()

    def _filter(**kwargs):
        q = MagicMock()
        q.exists.return_value = kwargs.get("date") in dates
        return q

    cls.objects.filter.side_effect = _filter
    return cls

def _closure_cls(*, exists=False, error=None):
    """Mock menu.models.ClosureDate whose .objects.filter(...).exists() is controlled."""
    qs = MagicMock()
    if error is not None:
        qs.exists.side_effect = error
    else:
        qs.exists.return_value = exists
    cls = MagicMock()
    cls.objects.filter.return_value = qs
    return cls


class IsClosureDateTests(SimpleTestCase):

    def test_true_when_a_closure_row_exists_for_the_date(self):
        cls = _closure_cls(exists=True)
        with patch("menu.models.ClosureDate", cls):
            self.assertTrue(is_closure_date(dt_module.date(2025, 12, 25)))
        cls.objects.filter.assert_called_once_with(date=dt_module.date(2025, 12, 25))

    def test_false_when_no_closure_row(self):
        with patch("menu.models.ClosureDate", _closure_cls(exists=False)):
            self.assertFalse(is_closure_date(dt_module.date(2025, 12, 25)))

    def test_lookup_failure_fails_open(self):
        # A closure-table hiccup must never wedge ordering shut.
        with patch("menu.models.ClosureDate", _closure_cls(error=Exception("DB offline"))):
            self.assertFalse(is_closure_date(dt_module.date(2025, 12, 25)))


# ══════════════════════════════════════════════════════════════════════════════
# PARITY: the WINDOW verdict is identical across all three callers
# ══════════════════════════════════════════════════════════════════════════════

def _tz_aware_mock_dt(fixed_utc: dt_module.datetime):
    """datetime stand-in whose .now(tz) projects a FIXED UTC instant into the asked tz
    (and utcnow() returns it naive). Lets the same instant drive all three callers."""
    class _M(dt_module.datetime):
        @classmethod
        def utcnow(cls):
            return fixed_utc.replace(tzinfo=None)

        @classmethod
        def now(cls, tz=None):
            if tz is None:
                return fixed_utc.replace(tzinfo=None)
            return fixed_utc.astimezone(tz)
    return _M


def _no_closure():
    mock_qset = MagicMock()
    mock_qset.exists.return_value = False
    mock_cls = MagicMock()
    mock_cls.objects.filter.return_value = mock_qset
    return mock_cls


class WindowParityTests(SimpleTestCase):
    """For the same profile + business_hours_schedule + instant, the WINDOW verdict
    must be identical across _schedule_open, _compute_is_open_now, and get_is_open_now —
    the whole point of consolidating to one shared rule. Each caller layers its own
    extra guards (temp-disable, ClosureDate) which we hold neutral here so only the
    window rule is exercised."""

    _SCHEDULE = {
        "mon": {"enabled": True, "open": "09:00", "close": "22:00"},
        "tue": {"enabled": True, "open": "09:00", "close": "22:00"},
    }

    def _verdicts(self, instant, tz):
        """Return (schedule_open, compute_is_open_now, get_is_open_now) for an instant."""
        from menu.views import _schedule_open
        from accounts.views import _compute_is_open_now
        from tenancy.serializers import ProfileSerializer

        prof = SimpleNamespace(
            is_open=True,
            is_menu_temporarily_disabled=False,
            business_hours_schedule=self._SCHEDULE,
            timezone=tz,
        )
        with patch(_CLOSURE_PATH := "menu.models.ClosureDate", _no_closure()):
            with patch("datetime.datetime", _tz_aware_mock_dt(instant)):
                a = _schedule_open(prof)                 # tri-state True/False/None
                b = _compute_is_open_now(prof)           # bool (is_open + temp-disable guards neutral)
                c = ProfileSerializer.__new__(ProfileSerializer).get_is_open_now(prof)
        # _schedule_open returns the tri-state; for a configured schedule it is bool.
        return bool(a), b, c

    def test_open_instant_all_three_agree_open(self):
        # Monday 14:00 UTC, UTC tenant → inside 09:00–22:00 → open everywhere.
        instant = dt_module.datetime(2024, 6, 3, 14, 0, tzinfo=timezone.utc)
        a, b, c = self._verdicts(instant, tz="UTC")
        self.assertTrue(a and b and c, f"expected all-open, got {(a, b, c)}")

    def test_closed_instant_all_three_agree_closed(self):
        # Monday 23:00 UTC, UTC tenant → after 22:00 → closed everywhere.
        instant = dt_module.datetime(2024, 6, 3, 23, 0, tzinfo=timezone.utc)
        a, b, c = self._verdicts(instant, tz="UTC")
        self.assertFalse(a or b or c, f"expected all-closed, got {(a, b, c)}")

    def test_tenant_local_instant_all_three_agree(self):
        # 23:30 UTC Monday. NY (UTC-4) = 19:30 Monday local → inside window → all open.
        # Proves get_is_open_now is now on the tenant clock (was UTC) and matches the
        # other two callers that were already tenant-local.
        instant = dt_module.datetime(2024, 6, 3, 23, 30, tzinfo=timezone.utc)
        a, b, c = self._verdicts(instant, tz="America/New_York")
        self.assertTrue(a and b and c, f"expected all-open (tenant-local), got {(a, b, c)}")
