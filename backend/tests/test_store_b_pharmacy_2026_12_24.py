"""Store track B: pharmacy/parapharmacy guardrails (24 Dec 2026).

Morocco law 17-04 (per brief): no online medicine sale/delivery;
parapharmacy/cosmetics OK. Proven gaps on heavy34 9a4be06c:
- A pharmacy (or any) tenant could add "Doliprane 500mg" and sell it
  via P1 WhatsApp handoff (priced line + delivery fee), P2 direct
  checkout, marketplace checkout and staff append. No medicine /
  prescription / expiry / lot / age field existed (attributes
  allowlist dropped them).
- Hub copy advertised "Medicines and essentials, to your door" and
  the onboarding hint promised over-the-counter sales.
- Pharmacy/herbalist templates carried health claims.
"""
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from django.test import SimpleTestCase

BACKEND = Path(__file__).resolve().parents[1]
FRONTEND = BACKEND.parent / "frontend" / "src"


def _dish(name="Micellar Water 400ml", category="Hygiene & Care", **kw):
    base = dict(
        name=name, slug="x", selling_mode="piece", price_visibility="public",
        attributes={}, name_i18n={},
        category=SimpleNamespace(name=category, name_i18n={}),
    )
    base.update(kw)
    return SimpleNamespace(**base)


class MedicineDetectionTests(SimpleTestCase):
    def test_medicine_names_blocked(self):
        from menu.pharmacy_guard import medicine_block_reason
        for name in (
            "Doliprane 500mg (16 comprimes)",
            "Paracetamol 1g",
            "Paracétamol 500 mg",
            "Amoxicilline 500mg",
            "Augmentin 1g",
            "Ibuprofene 400mg",
            "Ventoline inhalateur",
            "Insuline glargine",
            "Medicament sur ordonnance",
            "Antibiotique large spectre",
            "Omeprazole 20mg",
            "Atorvastatine 20mg",
            "باراسيتامول 500",
            "دواء للسعال",
        ):
            self.assertEqual(
                medicine_block_reason(_dish(name=name)),
                "medicine_not_sold_online", name)

    def test_medicine_category_blocked_even_with_brandless_name(self):
        from menu.pharmacy_guard import medicine_block_reason
        for cat in ("Medicaments", "Médicaments", "Ordonnance",
                    "Antibiotiques", "Prescription only"):
            self.assertEqual(
                medicine_block_reason(_dish(name="Boite 30", category=cat)),
                "medicine_not_sold_online", cat)

    def test_explicit_flags_blocked_any_name(self):
        from menu.pharmacy_guard import medicine_block_reason
        for attrs in ({"regulated_medicine": "true"},
                      {"prescription_only": "true"},
                      {"regulated_medicine": True}):
            self.assertEqual(
                medicine_block_reason(_dish(name="Produit X", attributes=attrs)),
                "medicine_not_sold_online", attrs)

    def test_parapharmacy_template_products_not_blocked(self):
        from menu.pharmacy_guard import medicine_block_reason
        from menu.menu_templates import TEMPLATES
        for key in ("pharmacy", "parapharmacie", "herbalist"):
            for cat in TEMPLATES[key]["categories"]:
                for d in cat["dishes"]:
                    self.assertIsNone(
                        medicine_block_reason(
                            _dish(name=d["name"], category=cat["name"])),
                        f"{key}: {d['name']}")

    def test_restaurant_false_positives_not_blocked(self):
        from menu.pharmacy_guard import medicine_block_reason
        for name in ("Sirop de grenadine", "Avenir burger",
                     "Vitamin salad bowl", "Menthol tea"):
            self.assertIsNone(
                medicine_block_reason(_dish(name=name, category="Boissons")),
                name)


class ProductBlockTests(SimpleTestCase):
    def test_expired_and_age_restricted_blocked(self):
        from menu.pharmacy_guard import product_block_reason
        self.assertEqual(
            product_block_reason(_dish(attributes={"expiry_date": "2020-01-01"})),
            "product_expired")
        self.assertEqual(
            product_block_reason(_dish(attributes={"expiry_date": "not-a-date"})),
            "product_expiry_unverified")
        self.assertEqual(
            product_block_reason(_dish(attributes={"min_age": "18"})),
            "age_restricted_online")
        self.assertIsNone(
            product_block_reason(_dish(attributes={
                "expiry_date": "2999-01-01", "lot_number": "L123",
                "min_age": "0"})))

    def test_price_shop_line_refuses_medicine_expired_age(self):
        from menu.shop_pricing import ShopLineError, price_shop_line
        cases = (
            (_dish(name="Doliprane 500mg"), "medicine_not_sold_online"),
            (_dish(attributes={"expiry_date": "2020-01-01"}), "product_expired"),
            (_dish(attributes={"min_age": "21"}), "age_restricted_online"),
        )
        for dish, code in cases:
            with self.assertRaises(ShopLineError) as ctx:
                price_shop_line(dish, Decimal("20.00"), qty=1,
                                qty_decimal_raw=None)
            self.assertEqual(ctx.exception.code, code)
        out = price_shop_line(_dish(), Decimal("85.00"), qty=2,
                              qty_decimal_raw=None)
        self.assertEqual(out["subtotal"], Decimal("170.00"))

    def test_reorder_never_resolves_medicine(self):
        from menu.shop_pricing import reorder_resolved_price
        self.assertIsNone(reorder_resolved_price(
            _dish(name="Doliprane 500mg"), [], Decimal("20.00")))
        self.assertIsNotNone(reorder_resolved_price(
            _dish(), [], Decimal("85.00")))


class SerializerAttributeTests(SimpleTestCase):
    def _validate(self, attrs):
        from menu.serializers import DishSerializer
        return DishSerializer().validate_attributes(attrs)

    def test_guardrail_attributes_kept_and_normalised(self):
        out = self._validate({
            "regulated_medicine": "true", "prescription_only": "false",
            "expiry_date": "2027-06-30", "lot_number": " LOT-9 ",
            "min_age": "18", "sku": "ABC",
        })
        self.assertEqual(out["regulated_medicine"], "true")
        self.assertNotIn("prescription_only", out)
        self.assertEqual(out["expiry_date"], "2027-06-30")
        self.assertEqual(out["lot_number"], "LOT-9")
        self.assertEqual(out["min_age"], "18")
        self.assertEqual(out["sku"], "ABC")

    def test_bad_expiry_and_age_refused(self):
        from rest_framework import serializers
        for attrs in ({"expiry_date": "30/06/2027"},
                      {"expiry_date": "2027-13-01"},
                      {"min_age": "abc"}, {"min_age": "150"},
                      {"min_age": "-1"}):
            with self.assertRaises(serializers.ValidationError, msg=str(attrs)):
                self._validate(attrs)


class WiringTests(SimpleTestCase):
    def test_all_order_paths_consult_guard(self):
        order_service = (BACKEND / "menu" / "order_service.py").read_text(
            encoding="utf-8")
        views = (BACKEND / "menu" / "views.py").read_text(encoding="utf-8")
        self.assertIn("product_block_reason", order_service)
        # WhatsApp handoff: info-only line, never a priced medicine line.
        self.assertIn("medicine_info", views)
        self.assertIn("product_block_reason", views)

    def test_no_medicine_delivery_marketing_copy(self):
        for lang in ("en", "fr", "ar"):
            text = (FRONTEND / "i18n" / f"messages-{lang}.js").read_text(
                encoding="utf-8")
            self.assertNotIn("Medicines and essentials, to your door", text)
            self.assertNotIn("Medicaments et essentiels, livres chez vous", text)
            self.assertNotIn("over-the-counter and wellness", text)
            self.assertNotIn("produits en vente libre et bien-etre", text)

    def test_template_health_claims_removed(self):
        from menu.menu_templates import TEMPLATES
        blob = str({k: TEMPLATES[k] for k in
                    ("pharmacy", "parapharmacie", "herbalist")}).lower()
        for claim in ("immune support", "reduce fatigue",
                      "pregnancy preparation", "anti-inflammatory",
                      "stimulates growth", "cardiovascular wellness",
                      "bone health"):
            self.assertNotIn(claim, blob)
