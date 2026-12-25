"""Kepoli next58 Track A: winback/cutover + fiscal text strictness.

Fresh: ProfileSerializer.validate_winback_inactive_weeks /
validate_service_day_cutover_hour int()-coerced at the service
boundary (1.9/True read as 1, an Arabic-Indic digit string mapped,
a huge digit string crashed int()) -- DRF gates most API shapes
but the validator itself is the settings-import/service door.
Fiscal text (_validate_bounded_text / validate_ice) str()-coerced
(123 stored as a legal name, a 15-digit int stored as ICE).
Real ints / ASCII digit strings and real strings only; None
keeps its default/blank. Wallet OFF.
"""
from django.test import TransactionTestCase
from rest_framework import serializers


class Next58ATests(TransactionTestCase):
    def _s(self):
        from tenancy.serializers import ProfileSerializer

        return ProfileSerializer()

    def test_winback_cutover_strict_int(self):
        s = self._s()
        for bad in (1.9, 4.0, True, False, "٤", " 4x", [4], {"v": 4},
                    "9" * 5000, 0, 53, -1):
            with self.subTest(winback=str(bad)[:30]):
                with self.assertRaises(serializers.ValidationError):
                    s.validate_winback_inactive_weeks(bad)
        for bad in (1.9, 3.0, True, "٣", [3], "9" * 5000, -1, 12):
            with self.subTest(cutover=str(bad)[:30]):
                with self.assertRaises(serializers.ValidationError):
                    s.validate_service_day_cutover_hour(bad)
        self.assertEqual(s.validate_winback_inactive_weeks(4), 4)
        self.assertEqual(s.validate_winback_inactive_weeks("52"), 52)
        self.assertEqual(s.validate_winback_inactive_weeks(None), 4)
        self.assertEqual(s.validate_service_day_cutover_hour(0), 0)
        self.assertEqual(s.validate_service_day_cutover_hour("11"), 11)
        self.assertEqual(s.validate_service_day_cutover_hour(None), 0)

    def test_fiscal_text_must_be_real_string(self):
        s = self._s()
        for bad in (123, True, ["STE X"], {"x": 1}):
            with self.subTest(value=str(bad)[:30]):
                with self.assertRaises(serializers.ValidationError):
                    s.validate_legal_name(bad)
                with self.assertRaises(serializers.ValidationError):
                    s.validate_rc_number(bad)
        with self.assertRaises(serializers.ValidationError):
            s.validate_ice(123456789012345)
        with self.assertRaises(serializers.ValidationError):
            s.validate_ice(["123456789012345"])
        self.assertEqual(s.validate_legal_name(" STE X "), "STE X")
        self.assertEqual(s.validate_legal_name(None), "")
        self.assertEqual(s.validate_legal_name(""), "")
        self.assertEqual(
            s.validate_ice("123456789012345"), "123456789012345")
        self.assertEqual(s.validate_ice(""), "")
        self.assertEqual(s.validate_ice(None), "")
