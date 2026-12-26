"""Kepoli next80 Track A: HappyHour percent_off plain-int belt.

Fresh: validate_days (next78) and category_ids (next79) refuse
bool/float/respelled values in this serializer, but percent_off
went through DRF's IntegerField int() coercion -- 20.0, "+20",
"020", "2_0" and Arabic-Indic/fullwidth digits all landed as a
20% discount never typed in plain form. Only a real int or plain
ASCII digit text (the form lane) is accepted now; bounds 1-90
unchanged. Wallet OFF.
"""
from django.test import SimpleTestCase

from menu.serializers import HappyHourSerializer

BASE = {"name": "Happy Hour", "days": [0, 1], "start_time": "16:00",
        "end_time": "19:00", "percent_off": 20, "is_active": True,
        "category_ids": []}


def _serializer(percent_off):
    return HappyHourSerializer(
        data={**BASE, "percent_off": percent_off})


class Next80ATests(SimpleTestCase):
    def test_respelled_percent_off_refused(self):
        for value in (20.0, "+20", "020", "2_0", "٢٠", "２０",
                      "20.0", "2e1", True, [20], {"v": 20}):
            with self.subTest(percent_off=repr(value)):
                s = _serializer(value)
                self.assertFalse(s.is_valid())
                self.assertIn("percent_off", s.errors)

    def test_plain_percent_off_still_passes(self):
        for value, expected in ((20, 20), ("20", 20), (" 20 ", 20),
                                (1, 1), (90, 90), ("90", 90)):
            with self.subTest(percent_off=repr(value)):
                s = _serializer(value)
                self.assertTrue(s.is_valid(), s.errors)
                self.assertEqual(
                    s.validated_data["percent_off"], expected)

    def test_bounds_still_refused(self):
        for value in (0, 91, "0", "91", -5):
            with self.subTest(percent_off=repr(value)):
                s = _serializer(value)
                self.assertFalse(s.is_valid())
                self.assertIn("percent_off", s.errors)
