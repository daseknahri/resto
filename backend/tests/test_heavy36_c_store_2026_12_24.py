"""Heavy36 C store/physical-products residuals proof (24 Dec 2026).

Base heavy35-integrate 6bccd7e4. Store-B pharmacy head 54e88d9b is
NOT in base; its residual 4 was "no owner UI for expiry/lot/age".
The owner form fields (FE) are useless while the serializer
attributes allowlist silently drops those keys, so the allowlist +
validation land here with the same stored shapes store-B's guard
reads (all strings: ISO expiry, lot, min_age digits, "true" flags)
so the integrator merge is a union, not a semantics clash.
"""
from django.test import SimpleTestCase
from rest_framework import serializers

from menu.serializers import DishSerializer


class PharmacyAttributeAllowlistTests(SimpleTestCase):
    def clean(self, attrs):
        return DishSerializer().validate_attributes(attrs)

    def test_expiry_lot_age_flags_survive(self):
        cleaned = self.clean({
            "sku": "PARA-1",
            "expiry_date": "2027-03-31",
            "lot_number": "LOT-42",
            "min_age": 18,
            "prescription_only": True,
            "regulated_medicine": "true",
        })
        self.assertEqual(cleaned["expiry_date"], "2027-03-31")
        self.assertEqual(cleaned["lot_number"], "LOT-42")
        self.assertEqual(cleaned["min_age"], "18")
        self.assertEqual(cleaned["prescription_only"], "true")
        self.assertEqual(cleaned["regulated_medicine"], "true")
        self.assertEqual(cleaned["sku"], "PARA-1")

    def test_false_flags_are_dropped_not_stored(self):
        cleaned = self.clean({
            "prescription_only": False,
            "regulated_medicine": "false",
        })
        self.assertNotIn("prescription_only", cleaned)
        self.assertNotIn("regulated_medicine", cleaned)

    def test_bad_expiry_refused(self):
        for bad in ("31/03/2027", "2027-13-01", "tomorrow"):
            with self.assertRaises(serializers.ValidationError):
                self.clean({"expiry_date": bad})

    def test_bad_min_age_refused(self):
        for bad in ("abc", "-1", "100", "18.5"):
            with self.assertRaises(serializers.ValidationError):
                self.clean({"min_age": bad})

    def test_bad_flag_refused(self):
        with self.assertRaises(serializers.ValidationError):
            self.clean({"prescription_only": "maybe"})

    def test_unknown_keys_still_dropped(self):
        cleaned = self.clean({"evil_key": "x", "lot_number": "L1"})
        self.assertNotIn("evil_key", cleaned)
        self.assertEqual(cleaned["lot_number"], "L1")
