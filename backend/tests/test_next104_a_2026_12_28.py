"""Kepoli next104 Track A: billing/signup/settings-import.

Residuals (next103 A) verified on base: (1) the admin/public
lead-create name lane (LeadSerializer, also the provision
update serializer) trims edges only, so control characters
inside the name were stored verbatim -- an internal newline
lands in the customer-facing lead/provision name and a NUL
byte crashes Lead creation on Postgres. Signup names got
exactly this belt in next103 A; the lead name missed it.
(2) settings-import _slug/_int/_money strip-canonicalised
padded text (" mains ", " 1 ", " 45.00 ") while export-shaped
payloads are exact -- a respelled slug/int/price imported as
a value never typed in plain form. Padded refuses pre-wipe;
exact export shapes (incl. exact digit-string ints and the
name edge-trim house shape) pass. Invoice/upgrade-request
id " 5 " strip stays pinned (next59), untouched. Wallet OFF.
"""
from django.test import TransactionTestCase


class Next104ALeadNameControlTests(TransactionTestCase):
    def _serializer(self, name):
        from sales.serializers import LeadSerializer

        return LeadSerializer(data={
            "name": name, "email": "lead@example.com",
            "phone": "0612345678"})

    def test_control_chars_in_lead_name_refused(self):
        for name in ("Chez\nKarim", "Chez\tKarim", "Chez\rKarim",
                     "Chez\x00Karim", "Chez\x7fKarim",
                     "Chez\x0bKarim", "Chez\x1bKarim"):
            with self.subTest(name=repr(name)):
                serializer = self._serializer(name)
                self.assertFalse(serializer.is_valid(),
                                 serializer.errors)
                self.assertIn("name", serializer.errors)

    def test_exact_arabic_and_padded_lead_names_pass(self):
        # Edge trim is the serializer house shape, kept.
        for name in ("Chez Karim", " Chez Karim ",
                     "مطعم الأطلس"):
            with self.subTest(name=name):
                serializer = self._serializer(name)
                self.assertTrue(serializer.is_valid(),
                                serializer.errors)
                self.assertEqual(
                    serializer.validated_data["name"],
                    name.strip())


class Next104AImportStripTests(TransactionTestCase):
    def test_padded_slug_int_money_refused_pre_wipe(self):
        from sales.views import (
            _validate_settings_import_payload as validate)

        cases = [
            [{"name": "Mains", "slug": " mains "}],
            [{"name": "Mains", "slug": "mains "}],
            [{"name": "Mains", "super_category": " food"}],
            [{"name": "Mains", "dishes": [
                {"name": "Tagine", "slug": " tagine",
                 "price": "45.00"}]}],
            [{"name": "Mains", "position": " 1 "}],
            [{"name": "Mains", "dishes": [
                {"name": "Tagine", "price": "45.00",
                 "position": "2 "}]}],
            [{"name": "Mains", "dishes": [
                {"name": "Tagine", "price": " 45.00"}]}],
            [{"name": "Mains", "dishes": [
                {"name": "Tagine", "price": "45.00 ",
                 "options": [{"name": "Extra",
                              "price_delta": " 5.00",
                              "max_select": " 1"}]}]}],
        ]
        for categories in cases:
            with self.subTest(categories=categories):
                with self.assertRaises(ValueError):
                    validate(categories, None)
        with self.assertRaises(ValueError):
            validate(None, [{"label": "T1", "slug": " t1 "}])
        with self.assertRaises(ValueError):
            validate(None, [{"label": "T1", "position": " 1"}])

    def test_exact_export_shapes_pass(self):
        from sales.views import (
            _validate_settings_import_payload as validate)

        validate(
            [{"name": "Mains", "slug": "mains",
              "super_category": "food-1", "position": 1,
              "dishes": [{"name": "Tagine", "slug": "tagine-2",
                          "price": "45.00", "position": "2",
                          "options": [{"name": "Extra",
                                       "price_delta": "5.00",
                                       "max_select": 1}]}]}],
            [{"label": "T1", "slug": "t1", "position": 0}])
        validate([{"name": "Mains", "slug": ""}], None)
