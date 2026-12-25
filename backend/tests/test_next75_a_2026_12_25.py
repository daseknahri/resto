"""Kepoli next75 Track A: business-hours time ASCII-digit strictness.

Fresh: ProfileSerializer._TIME_RE used \\d, which matches every
Unicode decimal digit, so a business-hours open/close like
"0<arabic-9>:00" or "09:0<arabic-0>" passed the HH:MM door and
was stored as-is -- while tenancy.openstate compares the stored
strings lexicographically against ASCII "%H:%M", so the
respelled window never opens (or wraps wrongly) and the
restaurant reads closed all day. ASCII digits only; hard
ValidationError, never coerce. Plain HH:MM unchanged. Wallet OFF.
"""
from django.test import SimpleTestCase
from rest_framework import serializers

RESPELLED = (
    "0\u0669:00",   # 09 with Arabic-Indic 9
    "1\u0662:00",   # 12 with Arabic-Indic 2
    "09:0\u0660",   # minute Arabic-Indic 0
    "09:3\uff10",   # minute fullwidth 0
    "0\uff19:30",   # hour fullwidth 9
    "1\u0968:00",   # hour Devanagari 2
)


class Next75ATests(SimpleTestCase):
    def _s(self):
        from tenancy.serializers import ProfileSerializer

        return ProfileSerializer()

    def test_non_ascii_digit_business_hours_refused(self):
        s = self._s()
        for raw in RESPELLED:
            with self.subTest(raw=raw):
                with self.assertRaises(serializers.ValidationError):
                    s.validate_business_hours_schedule(
                        {"mon": {"enabled": True, "open": raw,
                                 "close": "22:00"}})
                with self.assertRaises(serializers.ValidationError):
                    s.validate_business_hours_schedule(
                        {"mon": {"enabled": True, "open": "09:00",
                                 "close": raw}})

    def test_plain_business_hours_still_pass(self):
        s = self._s()
        self.assertEqual(
            s.validate_business_hours_schedule(
                {"mon": {"enabled": True, "open": "09:00",
                         "close": "22:00"}}),
            {"mon": {"enabled": True, "open": "09:00",
                     "close": "22:00"}})
        self.assertEqual(
            s.validate_business_hours_schedule(
                {"fri": {"enabled": True, "open": "00:00",
                         "close": "23:59"}}),
            {"fri": {"enabled": True, "open": "00:00",
                     "close": "23:59"}})
        # Existing pins unchanged.
        for raw in ("24:00", "9:00", "09:60", "09-00", "ab:cd"):
            with self.subTest(raw=raw):
                with self.assertRaises(serializers.ValidationError):
                    s.validate_business_hours_schedule(
                        {"mon": {"enabled": True, "open": raw,
                                 "close": "22:00"}})
