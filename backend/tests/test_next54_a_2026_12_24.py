"""Kepoli next54 Track A: profile phone/whatsapp/ICE ASCII strictness.

Fresh (next53 A residual sweep into settings): ProfileSerializer
validate_phone / validate_whatsapp / validate_ice used bare
str.isdigit(), which accepts Arabic-Indic and superscript digits.
An Arabic-digit profile phone passed validation, was stored, then
normalize_e164 (next53 A) refused it so the signup-phone claim
silently never landed; an Arabic-digit ICE passed as a valid
15-digit fiscal identifier for printed factures. validate_phone
also had no maximum, so a >15-digit number (past E.164) stored
as a dead contact. ASCII digits only; phone 6-15 digits.
Wallet OFF.
"""
from django.test import TransactionTestCase
from rest_framework import serializers

AR = "\u0660\u0666\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668"
AR15 = "\u0661" * 15


class Next54ATests(TransactionTestCase):
    def _s(self):
        from tenancy.serializers import ProfileSerializer

        return ProfileSerializer()

    def test_phone_ascii_and_bounded(self):
        s = self._s()
        for bad in (AR, "+21261234567\u0668", "\u00b2" * 8,
                    "+" + "2" * 16, "0" + "6" * 20):
            with self.subTest(phone=bad):
                with self.assertRaises(serializers.ValidationError):
                    s.validate_phone(bad)
        self.assertEqual(s.validate_phone("+33 6 00 00 00 01"),
                         "+33 6 00 00 00 01")
        self.assertEqual(s.validate_phone("+1 (800) 555-1234"),
                         "+1 (800) 555-1234")
        self.assertEqual(s.validate_phone(""), "")

    def test_whatsapp_and_ice_ascii_only(self):
        s = self._s()
        for bad in (AR, "+21261234567\u0668"):
            with self.subTest(whatsapp=bad):
                with self.assertRaises(serializers.ValidationError):
                    s.validate_whatsapp(bad)
        self.assertEqual(s.validate_whatsapp("0612345678"), "0612345678")
        for bad in (AR15, "12345678901234\u0665", "\u00b2" * 15):
            with self.subTest(ice=bad):
                with self.assertRaises(serializers.ValidationError):
                    s.validate_ice(bad)
        self.assertEqual(s.validate_ice("123456789012345"),
                         "123456789012345")
        self.assertEqual(s.validate_ice(""), "")
