"""Kepoli next55 Track A: own-rider phone serializer strictness.

Carried (next54 A residual): own_rider_phone had no serializer
validator. The delivery-activation check only runs on a carrier
transition with provider=own, so with delivery off / platform
provider an Arabic-digit, bare-national (no trunk/country code)
or alphabetic rider phone stored as a dead contact and was later
snapshotted onto orders. Blank stays allowed; a supplied number
must resolve like whatsapp (ASCII, whatsapp_digits). Wallet OFF.
"""
from django.test import TransactionTestCase
from rest_framework import serializers

AR = "\u0660\u0666\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668"


class Next55ATests(TransactionTestCase):
    def _s(self):
        from tenancy.serializers import ProfileSerializer

        return ProfileSerializer()

    def test_own_rider_phone_must_resolve(self):
        s = self._s()
        for bad in (AR, "+21261234567\u0668", "612345678",
                    "call-me-now", "06123", "0" + "6" * 20,
                    "\u00b2" * 10):
            with self.subTest(phone=bad):
                with self.assertRaises(serializers.ValidationError):
                    s.validate_own_rider_phone(bad)
        self.assertEqual(s.validate_own_rider_phone(""), "")
        self.assertEqual(s.validate_own_rider_phone("0612345678"),
                         "0612345678")
        self.assertEqual(s.validate_own_rider_phone("+212612345678"),
                         "+212612345678")
