"""Kepoli next82 Track A: HappyHour start/end plain-time belt.

Fresh (next81 A residual): days/percent_off/category_ids/is_active
refuse respelled values in this serializer, but start_time/end_time
went through DRF TimeField parsing -- "16:00:30" / "16:00:00.500"
landed as a discount window shifted by seconds never typed in the
HH:MM form, and "6:00" respelled the hour. Plain HH:MM only now
(the canonical HH:MM:00 round-trip form, zero seconds/fraction,
still passes; a real time with zero seconds still passes), refused
before DRF parses. Wallet OFF.
"""
from datetime import time

from django.test import SimpleTestCase

from menu.serializers import HappyHourSerializer

BASE = {"name": "Happy Hour", "days": [0, 1], "start_time": "16:00",
        "end_time": "19:00", "percent_off": 20, "is_active": True,
        "category_ids": []}

BAD = ("16:00:30", "16:00:01", "16:00:59", "16:00:00.500",
       "16:00:00.000001", "6:00", "16:0", " 16:00 ", "16:00 ",
       time(16, 0, 30), time(16, 0, 0, 500))


class Next82ATests(SimpleTestCase):
    def test_shifted_or_respelled_start_refused(self):
        for value in BAD:
            with self.subTest(start_time=repr(value)):
                s = HappyHourSerializer(
                    data={**BASE, "start_time": value})
                self.assertFalse(s.is_valid())
                self.assertIn("start_time", s.errors)

    def test_shifted_or_respelled_end_refused(self):
        for value in BAD:
            with self.subTest(end_time=repr(value)):
                s = HappyHourSerializer(
                    data={**BASE, "end_time": value})
                self.assertFalse(s.is_valid())
                self.assertIn("end_time", s.errors)

    def test_plain_times_still_pass(self):
        for start, end in (("16:00", "19:00"), ("16:00:00", "19:00:00"),
                           ("16:00:00.000", "19:00"),
                           ("00:00", "23:59"),
                           (time(16, 0), time(19, 0))):
            with self.subTest(start=start, end=end):
                s = HappyHourSerializer(data={
                    **BASE, "start_time": start, "end_time": end})
                self.assertTrue(s.is_valid(), s.errors)
                self.assertEqual(s.validated_data["start_time"].second, 0)
                self.assertEqual(
                    s.validated_data["start_time"].microsecond, 0)

    def test_absent_times_unchanged(self):
        data = {k: v for k, v in BASE.items()
                if k not in ("start_time", "end_time")}
        s = HappyHourSerializer(data=data, partial=True)
        self.assertTrue(s.is_valid(), s.errors)
        self.assertNotIn("start_time", s.validated_data)
        self.assertNotIn("end_time", s.validated_data)
