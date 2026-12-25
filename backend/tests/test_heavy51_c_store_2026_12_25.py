"""Heavy51 C store (25 Dec 2026): fresh store gaps off heavy50-integrate.

Proven gaps on fb8dd312:
- Owner profile copy was never judged: description (+i18n),
  menu_disabled_note, receipt_message, delivery_zone_description and
  profile tags all ship publicly (meta/directory/marketplace/receipt)
  and could advertise "Doliprane en stock, commandez en ligne" even
  though catalogue/checkout/broadcast lanes refuse medicines.
  Tenant name/tagline stay unjudged (parapharmacy naming legitimate).
- Public /api/meta/ still shipped owner ops/fiscal state:
  orders_paused_until, busy_extra_minutes/until, vat_rate/vat_label,
  directory_opt_in, published_at (heavy48 removed the sibling set).
- WhatsApp handoff fee-pending line read "to be confirmed by the
  restaurant" for shop tenants (vocab round 6).
Parapharmacy copy must keep passing everywhere.
"""
from pathlib import Path

from django.test import SimpleTestCase
from rest_framework import serializers as drf_serializers

BACKEND = Path(__file__).resolve().parent.parent


def _src(rel):
    return (BACKEND / rel).read_text(encoding="utf-8")


class ProfileCopyMedicineTests(SimpleTestCase):
    def test_public_profile_copy_scrubs_medicine(self):
        from menu.pharmacy_guard import public_profile_copy
        self.assertEqual(
            public_profile_copy(
                "Doliprane en stock, commandez en ligne"), "")
        self.assertEqual(
            public_profile_copy(
                "Parapharmacie: soins hydratants et vitamines"),
            "Parapharmacie: soins hydratants et vitamines")
        self.assertEqual(public_profile_copy(""), "")
        self.assertEqual(public_profile_copy(None), "")

    def test_public_profile_tags_drop_medicine_tags(self):
        from menu.pharmacy_guard import public_profile_tags
        self.assertEqual(
            public_profile_tags(["doliprane", "soins", "paracetamol"]),
            ["soins"])
        self.assertEqual(
            public_profile_tags(["parapharmacie", "soins"]),
            ["parapharmacie", "soins"])
        self.assertEqual(public_profile_tags(None), [])
        self.assertEqual(public_profile_tags("doliprane"), [])

    def test_profile_serializer_refuses_medicine_copy(self):
        from tenancy.serializers import ProfileSerializer
        ser = ProfileSerializer()
        cases = [
            ("validate_description",
             "Doliprane et paracetamol, commandez en ligne"),
            ("validate_description_i18n",
             {"fr": "Doliprane en ligne"}),
            ("validate_menu_disabled_note",
             "Doliprane disponible en ligne"),
            ("validate_receipt_message",
             "Merci - Doliprane -20% la prochaine fois"),
            ("validate_delivery_zone_description",
             "Livraison Doliprane sur Tanger"),
            ("validate_tags", ["doliprane", "soins"]),
        ]
        for method, value in cases:
            with self.assertRaises(
                    drf_serializers.ValidationError, msg=method):
                getattr(ser, method)(value)

    def test_profile_serializer_parapharmacy_copy_passes(self):
        from tenancy.serializers import ProfileSerializer
        ser = ProfileSerializer()
        self.assertIn("Parapharmacie", ser.validate_description(
            "Parapharmacie: soins et hygiene"))
        self.assertEqual(
            ser.validate_description_i18n(
                {"fr": "Soins hydratants"}),
            {"fr": "Soins hydratants"})
        self.assertIn("parapharmacie", ser.validate_menu_disabled_note(
            "La parapharmacie rouvre demain").lower())
        self.assertIn("Merci", ser.validate_receipt_message(
            "Merci de votre visite"))
        self.assertIn("Tanger", ser.validate_delivery_zone_description(
            "Livraison sur Tanger centre"))
        self.assertEqual(
            ser.validate_tags(["parapharmacie", "soins"]),
            ["parapharmacie", "soins"])

    def test_customer_emitters_scrub_profile_copy(self):
        # Legacy stored copy must not ship: public meta redaction,
        # directory/marketplace tags, menu-disabled note, receipt.
        self.assertIn("public_profile_copy", _src("tenancy/api.py"))
        self.assertIn("public_profile_tags", _src("accounts/views.py"))
        self.assertIn("public_profile_copy", _src("menu/views.py"))
        self.assertIn("public_profile_copy", _src("accounts/views.py"))


class PublicMetaInternalFieldTests(SimpleTestCase):
    INTERNAL = (
        "orders_paused_until", "busy_extra_minutes",
        "busy_extra_until", "vat_rate", "vat_label",
        "directory_opt_in", "published_at",
    )

    def test_internal_fields_not_public(self):
        from tenancy.api import _PUBLIC_PROFILE_FIELDS
        for field in self.INTERNAL:
            self.assertNotIn(field, _PUBLIC_PROFILE_FIELDS, field)

    def test_public_redact_drops_internal_and_scrubs_copy(self):
        from tenancy.api import _redact_meta_payload
        payload = {"profile": {
            "description": "Doliprane en ligne",
            "description_i18n": {"fr": "Doliprane en ligne",
                                  "en": "Hydrating care"},
            "menu_disabled_note": "Doliprane disponible",
            "receipt_message": "Doliprane -20%",
            "delivery_zone_description": "Livraison Doliprane",
            "tags": ["doliprane", "soins"],
            "tagline": "Parapharmacie du centre",
            "orders_paused_until": "2026-12-26T00:00:00Z",
            "busy_extra_minutes": 30,
            "busy_extra_until": "2026-12-26T00:00:00Z",
            "vat_rate": "20.00", "vat_label": "TVA",
            "directory_opt_in": True,
            "published_at": "2026-12-01T00:00:00Z",
        }}
        out = _redact_meta_payload(payload, "public")["profile"]
        for field in self.INTERNAL:
            self.assertNotIn(field, out, field)
        self.assertEqual(out["description"], "")
        self.assertEqual(out["description_i18n"],
                         {"fr": "", "en": "Hydrating care"})
        self.assertEqual(out["menu_disabled_note"], "")
        self.assertEqual(out["receipt_message"], "")
        self.assertEqual(out["delivery_zone_description"], "")
        self.assertEqual(out["tags"], ["soins"])
        # Name/tagline naming stays (parapharmacy is legitimate).
        self.assertEqual(out["tagline"], "Parapharmacie du centre")

    def test_owner_tier_keeps_full_profile(self):
        from tenancy.api import _redact_meta_payload
        payload = {"profile": {
            "description": "Doliprane en ligne",
            "busy_extra_minutes": 30, "vat_rate": "20.00"}}
        out = _redact_meta_payload(payload, "owner")["profile"]
        self.assertEqual(out["description"], "Doliprane en ligne")
        self.assertEqual(out["busy_extra_minutes"], 30)
        self.assertEqual(out["vat_rate"], "20.00")


class WhatsappShopVocabTests(SimpleTestCase):
    def test_fee_pending_shop_labels_neutral(self):
        from menu.views import _WA_LABELS
        for locale, labels in _WA_LABELS.items():
            self.assertIn("fee_pending_shop", labels, locale)
            shop = labels["fee_pending_shop"].lower()
            self.assertNotIn("restaurant", shop, locale)
            self.assertNotIn("المطعم", labels["fee_pending_shop"], locale)
        # Restaurant wording byte-identical.
        self.assertEqual(
            _WA_LABELS["en"]["fee_pending"],
            "Delivery fee: to be confirmed by the restaurant")

    def test_handoff_uses_shop_fee_pending_for_shops(self):
        src = _src("menu/views.py")
        self.assertIn("fee_pending_shop", src)
        self.assertIn('getattr(profile, "business_type"', src)
