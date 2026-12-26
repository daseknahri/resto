"""Kepoli next78 Track A: HappyHour days read/write belt.

Fresh (next77 A residual): HappyHour start/end are TimeFields, but
``days`` is a JSON list read raw in menu.pricing: a stored bool
(True == 1) or float (1.0 == 1) matched Tuesday, a dict matched by
key, and a non-list (int/str) crashed ``weekday in days`` on the
menu/order pricing path. The serializer write door also accepted
bool days (isinstance(True, int)). Only real int days 0-6 count;
garbage reads inactive, never crashes, never coerces. Wallet OFF.
"""
from datetime import datetime, time, timedelta, timezone as _tz
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from menu.pricing import get_active_happy_hours
from menu.serializers import HappyHourSerializer


def _rule(days):
    rule = MagicMock()
    rule.id = 1
    rule.name = "Happy Hour"
    rule.days = days
    rule.start_time = time(16, 0)
    rule.end_time = time(19, 0)
    rule.percent_off = 20
    rule.is_active = True
    rule.categories.all.return_value = []
    return rule


def _now(weekday, hour=17):
    # 2026-06-08 is a Monday (weekday 0).
    return datetime(2026, 6, 8, hour, 0, tzinfo=_tz.utc) + timedelta(
        days=weekday)


def _active(days, weekday=1):
    rule = _rule(days)
    with patch("menu.pricing.HappyHour") as mock_hh:
        mock_hh.objects.filter.return_value.prefetch_related \
            .return_value = [rule]
        return get_active_happy_hours(_now(weekday))


class Next78ATests(SimpleTestCase):
    def test_garbage_days_never_match_or_crash(self):
        # Tuesday (weekday 1) 17:00, inside 16:00-19:00.
        for days in ([True], [1.0], {1: True}, 1, "1", [7], [-1],
                     ["1"], [None], []):
            with self.subTest(days=repr(days)):
                self.assertEqual(_active(days), [])

    def test_real_days_still_match(self):
        self.assertEqual(len(_active([1])), 1)
        self.assertEqual(len(_active([0, 1, 2])), 1)
        # Garbage beside a real day: the real day still counts.
        self.assertEqual(len(_active([1, "x", True, 9])), 1)
        self.assertEqual(_active([0]), [])  # Monday rule, Tuesday now
        self.assertEqual(_active([0], weekday=0).__len__(), 1)

    def test_serializer_refuses_bool_days(self):
        base = {"name": "Happy Hour", "start_time": "16:00",
                "end_time": "19:00", "percent_off": 20,
                "is_active": True}
        for days in ([True], [0, True], [False]):
            with self.subTest(days=days):
                s = HappyHourSerializer(data={**base, "days": days})
                self.assertFalse(s.is_valid())
                self.assertIn("days", s.errors)
        s = HappyHourSerializer(data={**base, "days": [0, 1]})
        self.assertTrue(s.is_valid(), s.errors)
