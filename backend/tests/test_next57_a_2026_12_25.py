"""Kepoli next57 Track A: profile i18n map / business-hours schedule.

Fresh: ProfileSerializer._validate_i18n_map str()-coerced every
translation (123 -> "123", True -> "True", ["x"] -> "['x']") and
normalised locale keys overwrote each other ({"EN": a, "en": b}
silently lost a) -- the settings-import lane refused both shapes
(next40/next47), the profile lane did not. The business-hours
schedule bool()-coerced `enabled` ("false" opened a closed day),
duplicate normalised days overwrote, unknown entry keys were
ignored and non-string open/close coerced. Real strings / real
bools only; duplicates and unknown keys refuse. Wallet OFF.
"""
from django.test import TransactionTestCase
from rest_framework import serializers


class Next57ATests(TransactionTestCase):
    def _s(self):
        from tenancy.serializers import ProfileSerializer

        return ProfileSerializer()

    def test_i18n_map_values_must_be_strings_no_dupe_locale(self):
        s = self._s()
        for bad in ({"en": 123}, {"en": True}, {"en": ["x"]},
                    {"en": {"x": 1}}, {"EN": "a", "en": "b"},
                    {"en_US": "a", "en-us": "b"},
                    {"fr": "ok", "en": 5}):
            with self.subTest(value=str(bad)[:40]):
                with self.assertRaises(serializers.ValidationError):
                    s.validate_tagline_i18n(bad)
        self.assertEqual(s.validate_tagline_i18n({"en": " Hi "}),
                         {"en": "Hi"})
        self.assertEqual(s.validate_tagline_i18n({"en": "", "fr": "x"}),
                         {"fr": "x"})
        self.assertEqual(s.validate_tagline_i18n(None), {})
        # Empty side dropped first: no duplicate clash.
        self.assertEqual(
            s.validate_tagline_i18n({"EN": "", "en": "b"}), {"en": "b"})

    def test_business_hours_schedule_strict_entry(self):
        s = self._s()
        bads = [
            {"mon": {"enabled": "false", "open": "09:00",
                     "close": "22:00"}},
            {"mon": {"enabled": 1, "open": "09:00", "close": "22:00"}},
            {"mon": {"enabled": "true", "open": "09:00",
                     "close": "22:00"}},
            {"MON": {"enabled": True, "open": "09:00", "close": "22:00"},
             "mon": {"enabled": False}},
            {"mon": {"enabled": True, "opne": "09:00",
                     "close": "22:00"}},
            {"mon": {"enabled": False, "open": 900}},
            {"mon": {"enabled": True, "open": ["09:00"],
                     "close": "22:00"}},
        ]
        for bad in bads:
            with self.subTest(value=str(bad)[:50]):
                with self.assertRaises(serializers.ValidationError):
                    s.validate_business_hours_schedule(bad)
        self.assertEqual(
            s.validate_business_hours_schedule(
                {"mon": {"enabled": True, "open": "09:00",
                         "close": "22:00"}}),
            {"mon": {"enabled": True, "open": "09:00",
                     "close": "22:00"}})
        self.assertEqual(
            s.validate_business_hours_schedule({"mon": {"enabled": False}}),
            {"mon": {"enabled": False, "open": "", "close": ""}})
        self.assertEqual(s.validate_business_hours_schedule(None), {})
