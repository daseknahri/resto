"""Kepoli next77 Track A: dish/promo schedule-window read belt.

Fresh (next76 A residual): tenancy.openstate now refuses stored
garbage business-hours, but menu.schedule_window
day_time_window_open (dish availability + promos) still compared
stored HH:MM strings lexicographically with only a non-string
guard, so a pre-fix/imported respelled or impossible time could
open wrongly: an Arabic-Indic close sorts after every ASCII
time (open at 23:00), "09:60" opens at noon, "9:00" wraps
overnight (open at 08:00 via yesterday's tail), "24:00" opens
late evening. A non-blank stored time is now usable only as
plain ASCII HH:MM (the next76 write-door shape); garbage reads
closed, never coerced and never all-day. Blank/partial-plain
all-day semantics and the non-string degrade pin are unchanged.
Wallet OFF.
"""
import datetime as dt
from datetime import timezone

from django.test import SimpleTestCase

from menu.schedule_window import day_time_window_open

MON = dt.datetime(2024, 6, 3, 12, 0, tzinfo=timezone.utc)  # Monday


class Next77ATests(SimpleTestCase):
    def test_stored_garbage_window_never_opens(self):
        late = MON.replace(hour=23)
        cases = [
            # Respelled close sorts after ASCII: was open at 23:00.
            (("09:00", "\u0661\u0667:00"), late),
            (("09:00", "17:\uff10\uff10"), late),
            (("\uff10\uff19:00", "17:00"), MON),
            # Impossible / non-padded plain times.
            (("09:60", "17:00"), MON),
            (("09:00", "17:60"), MON.replace(hour=17, minute=30)),
            (("9:00", "17:00"), MON.replace(hour=8)),
            (("24:00", "23:59"), MON.replace(hour=23, minute=30)),
            (("09:00", "5:00"), MON.replace(hour=4)),
            (("09:00:00", "17:00"), MON),
            # Garbage beside a blank is not all-day.
            (("garbage", ""), MON),
            (("", "17:60"), MON),
        ]
        for (ts, te), now in cases:
            with self.subTest(ts=ts, te=te, now=now):
                self.assertFalse(day_time_window_open(
                    [], ts, te, now_local=now))

    def test_plain_window_unchanged(self):
        self.assertTrue(day_time_window_open(
            [], "09:00", "17:00", now_local=MON))
        self.assertFalse(day_time_window_open(
            [], "09:00", "17:00", now_local=MON.replace(hour=8)))
        self.assertTrue(day_time_window_open(
            [], "22:00", "02:00", now_local=MON.replace(hour=23)))
        self.assertTrue(day_time_window_open(
            ["sun"], "22:00", "02:00", now_local=MON.replace(hour=1)))
        self.assertFalse(day_time_window_open(
            [], "14:00", "14:00", now_local=MON))
        # Blank / partial-plain = all-day; non-string degrades
        # to blank (next16 pin); day allow-list still applies.
        self.assertTrue(day_time_window_open(
            [], "", "", now_local=MON))
        self.assertTrue(day_time_window_open(
            [], "09:00", "", now_local=MON.replace(hour=8)))
        self.assertTrue(day_time_window_open(
            "mon", 9, 11, now_local=MON))
        self.assertFalse(day_time_window_open(
            ["tue"], "09:00", "17:00", now_local=MON))
