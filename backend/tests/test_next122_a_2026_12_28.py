"""Kepoli next122 Track A: billing/signup/settings-import.

Fresh family verified on base (next121 residual lead): the
sales/tenancy-api text belts refuse C0/DEL/C1 + invisible
bidi/format controls, but the tenancy SERIALIZER text lanes
never had that belt -- ProfileSerializer free text (tagline,
description, address, URLs, own-rider name, city, cuisine,
fiscal legal name/RC/IF/patente, receipt/winback/disabled
notes), its i18n maps and tags, and PlanSerializer
code/name/currency/billing_period stored control/invisible
characters verbatim, spoofing the public menu / printed
facture identity while looking identical to plain text.
They now refuse like the sales belts. Multiline description/
business-hours/winback text keeps its newline/tab lane;
ZWNJ/ZWJ + LRM/RLM/ALM script marks and exact non-ASCII
stay allowed. Wallet OFF.
"""
from django.test import SimpleTestCase

BAD = ("\x00", "\x1f", "\x7f", "\x85", "\u202e", "\u2066",
       "\u200b", "\u2028", "\ufeff")


class Next122AProfileTextBeltTests(SimpleTestCase):
    def _valid(self, payload):
        from tenancy.serializers import ProfileSerializer

        ser = ProfileSerializer(data=payload, partial=True)
        return ser.is_valid(), ser.errors

    def test_bad_single_line_profile_text_refused(self):
        for field in ("tagline", "address", "own_rider_name",
                      "city", "cuisine_type", "legal_name",
                      "rc_number", "vat_label", "timezone",
                      "receipt_message", "menu_disabled_note",
                      "google_maps_url", "logo_url"):
            for bad in BAD:
                with self.subTest(field=field, bad=repr(bad)):
                    base = ("https://example.com/x" if
                            field.endswith("_url") else "Chez Karim")
                    ok, errors = self._valid(
                        {field: base[:4] + bad + base[4:]})
                    self.assertFalse(ok)
                    self.assertIn(field, errors)

    def test_bad_multiline_profile_text_refused(self):
        for field in ("description", "business_hours",
                      "winback_message"):
            for bad in ("\x00", "\x85", "\u202e", "\ufeff"):
                with self.subTest(field=field, bad=repr(bad)):
                    ok, errors = self._valid(
                        {field: "Line one" + bad + "line two"})
                    self.assertFalse(ok)
                    self.assertIn(field, errors)

    def test_sound_profile_text_still_valid(self):
        for payload in (
                {"tagline": "Chez Karim"},
                {"tagline": "مطعم الأطلس"},
                {"tagline": "Chez\u200dKarim\u200f"},
                {"description": "Line one\nLine two\tend"},
                {"business_hours": "Mon 9-22\nTue 9-22"},
                {"city": "Tanger", "cuisine_type": "Moroccan"},
                {"legal_name": "STE KARIM SARL"},
                {"google_maps_url": "https://maps.example.com/x"},
                {"tagline": "  padded  "}):
            with self.subTest(payload=repr(payload)):
                ok, errors = self._valid(payload)
                self.assertTrue(ok, errors)

    def test_bad_i18n_and_tags_refused(self):
        for payload in (
                {"tagline_i18n": {"fr": "Chez\u202eKarim"}},
                {"description_i18n": {"ar": "وصف\x00سيئ"}},
                {"address_i18n": {"en": "Rue\ufeff1"}},
                {"business_hours_i18n": {"fr": "Lun\u2066 9h"}},
                {"tags": ["pizza", "bad\u202etag"]},
                {"tags": ["bad\x1ftag"]}):
            with self.subTest(payload=repr(payload)):
                ok, _errors = self._valid(payload)
                self.assertFalse(ok)

    def test_sound_i18n_and_tags_still_valid(self):
        for payload in (
                {"tagline_i18n": {"ar": "مطعم\u200f"}},
                {"description_i18n": {"fr": "Un\nDeux"}},
                {"tags": ["pizza", "مطعم"]}):
            with self.subTest(payload=repr(payload)):
                ok, errors = self._valid(payload)
                self.assertTrue(ok, errors)


class Next122APlanTextBeltTests(SimpleTestCase):
    def _valid(self, payload):
        from tenancy.serializers import PlanSerializer

        ser = PlanSerializer(data=payload, partial=True)
        return ser.is_valid(), ser.errors

    def test_bad_plan_text_refused(self):
        for field in ("name", "currency", "billing_period"):
            for bad in BAD:
                with self.subTest(field=field, bad=repr(bad)):
                    ok, errors = self._valid(
                        {field: "Pro" + bad + "Plan"})
                    self.assertFalse(ok)
                    self.assertIn(field, errors)

    def test_sound_plan_text_still_valid(self):
        ok, errors = self._valid(
            {"name": "Pro Plan", "currency": "MAD",
             "billing_period": "monthly"})
        self.assertTrue(ok, errors)
