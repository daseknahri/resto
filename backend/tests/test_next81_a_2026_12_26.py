"""Kepoli next81 Track A: HappyHour is_active real-bool belt.

Fresh (next80 A residual): percent_off/days/category_ids refuse
respelled values in this serializer, but is_active went through
DRF BooleanField coercion -- "false"/"true"/0/1/"0"/"1" landed as
an active flag never sent as a real bool (sibling is_active doors
in accounts.views already require a real boolean). Real bool only
now, refused before DRF coerces. Wallet OFF.
"""
from django.test import SimpleTestCase

from menu.serializers import HappyHourSerializer

BASE = {"name": "Happy Hour", "days": [0, 1], "start_time": "16:00",
        "end_time": "19:00", "percent_off": 20, "is_active": True,
        "category_ids": []}


def _serializer(is_active):
    return HappyHourSerializer(data={**BASE, "is_active": is_active})


class Next81ATests(SimpleTestCase):
    def test_coerced_is_active_refused(self):
        for value in ("false", "true", "False", "True", 0, 1,
                      "0", "1", "yes", "no", "on", "off",
                      [True], {"v": True}):
            with self.subTest(is_active=repr(value)):
                s = _serializer(value)
                self.assertFalse(s.is_valid())
                self.assertIn("is_active", s.errors)

    def test_real_bool_is_active_still_passes(self):
        for value in (True, False):
            with self.subTest(is_active=value):
                s = _serializer(value)
                self.assertTrue(s.is_valid(), s.errors)
                self.assertIs(s.validated_data["is_active"], value)

    def test_absent_is_active_unchanged(self):
        data = {k: v for k, v in BASE.items() if k != "is_active"}
        s = HappyHourSerializer(data=data, partial=True)
        self.assertTrue(s.is_valid(), s.errors)
        self.assertNotIn("is_active", s.validated_data)
