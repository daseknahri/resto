"""Kepoli next76 Track A: stored business-hours read belt.

Fresh (next75 A residual): the write door now refuses
non-ASCII-digit HH:MM, but tenancy.openstate compared STORED
schedule strings lexicographically with no shape check, so a
pre-fix/imported row could open wrongly: close "17:00" with
Arabic-Indic digits sorts after every ASCII time (open at
23:00), "09:60" opens at noon, "9:00" wraps overnight, a
truthy enabled="false"/1 opened a closed day, and a
non-string open crashed .strip(). Stored entry is usable
only with enabled is True and plain ASCII HH:MM open/close
(the write-door shape); anything else is closed/unconfigured,
never coerced. Plain schedules unchanged. Wallet OFF.
"""
import datetime as dt
from datetime import timezone

from django.test import SimpleTestCase

from tenancy.openstate import schedule_open_now

MON = dt.datetime(2024, 6, 3, 12, 0, tzinfo=timezone.utc)  # Monday


def _sched(open_="09:00", close_="18:00", enabled=True, day="mon"):
    return {day: {"enabled": enabled, "open": open_, "close": close_}}


class Next76ATests(SimpleTestCase):
    def test_stored_garbage_schedule_never_opens(self):
        late = MON.replace(hour=23)
        cases = [
            # Respelled close sorts after ASCII: was open at 23:00.
            (_sched(close_="\u0661\u0667:00"), late),
            (_sched(close_="17:\uff10\uff10"), late),
            # Impossible / non-padded plain times.
            (_sched(open_="09:60"), MON),
            (_sched(open_="9:00"), late),
            (_sched(open_="24:00", close_="23:59"), late),
            # Non-string times crashed .strip() pre-fix.
            (_sched(open_=9), MON),
            (_sched(close_=18), MON),
            (_sched(open_=True), MON),
        ]
        for sched, now in cases:
            with self.subTest(sched=sched, now=now):
                self.assertFalse(schedule_open_now(sched, now))
        # Truthy-but-not-True enabled: no enabled day at all
        # reads unconfigured (manual fallback), not open.
        for enabled in ("false", "true", 1, [True]):
            with self.subTest(enabled=enabled):
                self.assertIsNone(schedule_open_now(
                    _sched(enabled=enabled), MON))
        # Garbage-enabled today beside a properly enabled
        # tomorrow: configured, closed today.
        sched = _sched(enabled="false")
        sched["tue"] = {"enabled": True, "open": "09:00",
                        "close": "18:00"}
        self.assertFalse(schedule_open_now(sched, MON))
        # Overnight tail with impossible close: Fri 18:00 ->
        # "02:60" was still open Sat 02:30.
        sat = dt.datetime(2024, 6, 8, 2, 30, tzinfo=timezone.utc)
        self.assertFalse(schedule_open_now(
            _sched(open_="18:00", close_="02:60", day="fri"), sat))

    def test_plain_schedule_still_passes(self):
        self.assertTrue(schedule_open_now(_sched(), MON))
        self.assertFalse(schedule_open_now(
            _sched(), MON.replace(hour=8)))
        self.assertFalse(schedule_open_now(
            _sched(), MON.replace(hour=18)))
        # Overnight plain window + tail unchanged.
        fri = dt.datetime(2024, 6, 7, 20, 0, tzinfo=timezone.utc)
        sat = dt.datetime(2024, 6, 8, 1, 0, tzinfo=timezone.utc)
        sched = _sched(open_="18:00", close_="02:00", day="fri")
        self.assertTrue(schedule_open_now(sched, fri))
        self.assertTrue(schedule_open_now(sched, sat))
        self.assertFalse(schedule_open_now(
            sched, sat.replace(hour=3)))
        # Existing pins unchanged.
        self.assertIsNone(schedule_open_now(None, MON))
        self.assertIsNone(schedule_open_now(
            {"mon": {"enabled": False}}, MON))
        self.assertFalse(schedule_open_now(
            _sched(open_="09:00", close_="09:00"), MON))
