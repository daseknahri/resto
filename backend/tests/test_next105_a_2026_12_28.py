"""Kepoli next105 Track A: billing/signup/settings-import.

Residuals (next104 A) verified on base: OwnerReservationSerializer
is read-only on every field (no write lane -- checked, nothing to
belt), but LeadSerializer source/phone still stored control
characters verbatim (name got the belt in next104 A; an internal
newline lands in the customer-facing source/phone and a NUL
crashes Lead creation on Postgres). Settings-import _int
canonicalised leading-zero digit strings ("007" -> 7) and
_image_url strip-canonicalised a padded URL, while export
payloads are exact; padded dish currency strip-canonicalised
the same way (fresh, same lane family). _bounded_text/i18n
name strip is the house edge-trim shape, kept. Wallet OFF.
"""
from django.test import TransactionTestCase


class Next105ALeadSourcePhoneControlTests(TransactionTestCase):
    def _serializer(self, **over):
        from sales.serializers import LeadSerializer

        data = {"name": "Chez Karim",
                "email": "lead@example.com",
                "phone": "0612345678", "source": "website"}
        data.update(over)
        return LeadSerializer(data=data)

    def test_control_chars_in_source_and_phone_refused(self):
        for field, value in (
                ("source", "web\nsite"), ("source", "web\x00site"),
                ("source", "web\x7fsite"), ("phone", "0612\n345678"),
                ("phone", "0612\x00345678"),
                ("phone", "0612\t345678")):
            with self.subTest(field=field, value=repr(value)):
                serializer = self._serializer(**{field: value})
                self.assertFalse(serializer.is_valid(),
                                 serializer.errors)
                self.assertIn(field, serializer.errors)

    def test_exact_source_and_phone_pass(self):
        for over in ({"source": "google-ads", "phone": "+212 612-345678"},
                     {"source": "", "phone": "0612345678"},
                     {"source": "موقع", "phone": "(06) 12 34 56 78"}):
            with self.subTest(over=over):
                serializer = self._serializer(**over)
                self.assertTrue(serializer.is_valid(),
                                serializer.errors)


class Next105AImportExactnessTests(TransactionTestCase):
    def _validate(self, categories=None, tables=None):
        from sales.views import (
            _validate_settings_import_payload as validate)

        return validate(categories, tables)

    def test_leading_zero_int_refused_pre_wipe(self):
        for value in ("007", "00", "-0", "-007", "01"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    self._validate(
                        [{"name": "Mains", "position": value}])
        with self.assertRaises(ValueError):
            self._validate(None, [{"label": "T1",
                                   "position": "007"}])

    def test_padded_image_url_and_currency_refused_pre_wipe(self):
        cases = [
            [{"name": "Mains",
              "image_url": " https://example.com/a.jpg"}],
            [{"name": "Mains",
              "image_url": "https://example.com/a.jpg "}],
            [{"name": "Mains", "image_url": " "}],
            [{"name": "Mains", "dishes": [
                {"name": "Tagine", "price": "45.00",
                 "image_url": " /media/tagine.jpg"}]}],
            [{"name": "Mains", "dishes": [
                {"name": "Tagine", "price": "45.00",
                 "currency": " MAD"}]}],
            [{"name": "Mains", "dishes": [
                {"name": "Tagine", "price": "45.00",
                 "currency": "MAD "}]}],
            [{"name": "Mains", "dishes": [
                {"name": "Tagine", "price": "45.00",
                 "currency": " "}]}],
        ]
        for categories in cases:
            with self.subTest(categories=categories):
                with self.assertRaises(ValueError):
                    self._validate(categories)

    def test_exact_export_shapes_pass(self):
        self._validate(
            [{"name": "Mains", "slug": "mains", "position": "0",
              "image_url": "https://example.com/a.jpg",
              "dishes": [{"name": "Tagine", "price": "45.00",
                          "position": "7", "currency": "MAD",
                          "image_url": "/media/tagine.jpg",
                          "options": [{"name": "Extra",
                                       "price_delta": "5.00",
                                       "max_select": 1}]}]}],
            [{"label": "T1", "slug": "t1", "position": 0}])
        # Blank image_url / currency keep today's default lane;
        # lowercase currency respelling is house shape, kept.
        self._validate([{"name": "Mains", "image_url": "",
                         "dishes": [{"name": "Tagine",
                                     "price": "45.00",
                                     "currency": "mad"}]}])
