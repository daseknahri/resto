"""Heavy39 C store: pharmacy-guard residuals (25 Dec 2026).

Proven gaps on heavy38-integrate 13c6fdd1 (accident-prevention
lexicon, law 17-04 parapharmacy-only):
- Dosage-concatenated names ("Doliprane1000", "Paracetamol500mg",
  "Amoxicilline500") tokenised past the lexicon/suffix checks.
- Zero-width / tatweel / soft-hyphen spellings split the token.
- Arabic definite-article forms (الباراسيتامول) missed the lexicon.
- Medicine named only in attributes.brand sold under a generic name.
- Legacy/import flag values 1 / 1.0 / "on" were not truthy.
- Present-but-non-string expiry_date (int/list/dict from import
  drift) was ignored instead of product_expiry_unverified.
"""
from types import SimpleNamespace

from django.test import SimpleTestCase


def _dish(name="Micellar Water 400ml", category="Hygiene & Care", **kw):
    base = dict(
        name=name, slug="x", selling_mode="piece",
        price_visibility="public", attributes={}, name_i18n={},
        category=SimpleNamespace(name=category, name_i18n={}),
    )
    base.update(kw)
    return SimpleNamespace(**base)


class MedicineSpellingTests(SimpleTestCase):
    def test_dosage_concatenated_names_blocked(self):
        from menu.pharmacy_guard import medicine_block_reason
        for name in ("Doliprane1000", "Paracetamol500mg",
                     "Amoxicilline500", "Augmentin1g",
                     "Ibuprofene400", "Ventoline100"):
            self.assertEqual(
                medicine_block_reason(_dish(name=name)),
                "medicine_not_sold_online", name)

    def test_format_char_spellings_blocked(self):
        from menu.pharmacy_guard import medicine_block_reason
        for name in ("Paraceta\u200bmol 500", "Doli\u00adprane",
                     "دو\u0640اء للسعال", "Paraceta\ufeffmol"):
            self.assertEqual(
                medicine_block_reason(_dish(name=name)),
                "medicine_not_sold_online", repr(name))

    def test_arabic_definite_article_blocked(self):
        from menu.pharmacy_guard import medicine_block_reason
        self.assertEqual(
            medicine_block_reason(_dish(name="الباراسيتامول 500")),
            "medicine_not_sold_online")
        self.assertEqual(
            medicine_block_reason(
                _dish(name="Boite 30", category="الأدوية")),
            "medicine_not_sold_online")

    def test_medicine_brand_blocked_under_generic_name(self):
        from menu.pharmacy_guard import medicine_block_reason
        self.assertEqual(
            medicine_block_reason(_dish(
                name="Boite 30", attributes={"brand": "Doliprane"})),
            "medicine_not_sold_online")

    def test_legacy_flag_spellings_blocked(self):
        from menu.pharmacy_guard import medicine_block_reason
        for attrs in ({"regulated_medicine": 1},
                      {"prescription_only": 1.0},
                      {"regulated_medicine": "on"}):
            self.assertEqual(
                medicine_block_reason(
                    _dish(name="Produit X", attributes=attrs)),
                "medicine_not_sold_online", attrs)

    def test_parapharmacy_still_passes(self):
        from menu.pharmacy_guard import medicine_block_reason
        for name, attrs in (
                ("Vitamin C 1000mg", {}),
                ("Creme hydratante 500ml", {"brand": "La Roche"}),
                ("Sirop de grenadine", {}),
                ("Eau micellaire", {"regulated_medicine": 0}),
                ("Eau micellaire", {"regulated_medicine": "off"})):
            self.assertIsNone(
                medicine_block_reason(_dish(name=name, attributes=attrs)),
                name)


class ExpiryShapeTests(SimpleTestCase):
    def test_non_string_expiry_is_unverified(self):
        from menu.pharmacy_guard import product_block_reason
        for raw in (20200101, ["2020-01-01"], {"date": "2020-01-01"},
                    True):
            self.assertEqual(
                product_block_reason(
                    _dish(attributes={"expiry_date": raw})),
                "product_expiry_unverified", repr(raw))

    def test_blank_expiry_still_passes(self):
        from menu.pharmacy_guard import product_block_reason
        for raw in (None, "", "  "):
            self.assertIsNone(
                product_block_reason(
                    _dish(attributes={"expiry_date": raw})), repr(raw))
