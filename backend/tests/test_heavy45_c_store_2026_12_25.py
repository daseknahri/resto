"""Heavy45 C store (25 Dec 2026): fresh store gaps off heavy44-integrate.

Proven gaps on d1fa11ce:
- Medicine guard judged name/i18n/brand/category only: a medicine named
  only in the customer-visible description (+i18n), in public tags, in
  the super-category (section) name, or as the selected variant's
  option-group name transacted/displayed online (law 17-04 lane).
- Public catalogue shipped owner-internal attributes (lot_number,
  regulated_medicine, prescription_only) and low_stock_threshold;
  marketplace payload shipped the same internal attributes.
"""
from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase


def _dish(**kw):
    base = dict(
        name="Boite 30", name_i18n={}, description="", description_i18n={},
        tags=[], attributes={}, category=None, combo_components=[],
    )
    base.update(kw)
    return SimpleNamespace(**base)


class MedicineLaneTests(SimpleTestCase):
    def test_description_medicine_blocks(self):
        from menu.pharmacy_guard import medicine_block_reason
        self.assertEqual(
            medicine_block_reason(_dish(
                description="Doliprane 1000mg, paracetamol")),
            "medicine_not_sold_online")
        self.assertEqual(
            medicine_block_reason(_dish(
                description_i18n={"fr": "Antibiotique a large spectre"})),
            "medicine_not_sold_online")

    def test_tags_medicine_blocks(self):
        from menu.pharmacy_guard import medicine_block_reason
        self.assertEqual(
            medicine_block_reason(_dish(tags=["promo", "doliprane"])),
            "medicine_not_sold_online")
        self.assertEqual(
            medicine_block_reason(_dish(tags="paracetamol")),
            "medicine_not_sold_online")

    def test_super_category_medicine_blocks(self):
        from menu.pharmacy_guard import medicine_block_reason
        sc = SimpleNamespace(name="Medicaments", name_i18n={})
        cat = SimpleNamespace(name="Douleur", name_i18n={},
                              super_category=sc)
        self.assertEqual(
            medicine_block_reason(_dish(category=cat)),
            "medicine_not_sold_online")
        sc2 = SimpleNamespace(name="Sante", name_i18n={"fr": "Ordonnance"})
        cat2 = SimpleNamespace(name="Douleur", name_i18n={},
                               super_category=sc2)
        self.assertEqual(
            medicine_block_reason(_dish(category=cat2)),
            "medicine_not_sold_online")

    def test_selected_option_group_name_blocks(self):
        from menu.pharmacy_guard import selected_options_block_reason
        opt = SimpleNamespace(
            name="Boite 30", name_i18n={}, brand="",
            group=SimpleNamespace(name="Doliprane", name_i18n={}))
        self.assertEqual(selected_options_block_reason([opt]),
                         "medicine_not_sold_online")
        snap = {"name": "Boite 30", "brand": "",
                "group_name": "Paracetamol"}
        self.assertEqual(selected_options_block_reason([snap]),
                         "medicine_not_sold_online")

    def test_parapharmacy_still_passes(self):
        from menu.pharmacy_guard import (
            medicine_block_reason, selected_options_block_reason)
        sc = SimpleNamespace(name="Hygiene", name_i18n={})
        cat = SimpleNamespace(name="Soins", name_i18n={},
                              super_category=sc)
        dish = _dish(
            name="Creme hydratante", category=cat,
            description="Vitamin C 1000mg, tube 200ml, parfum leger",
            tags=["promo", "nouveau"])
        self.assertIsNone(medicine_block_reason(dish))
        opt = SimpleNamespace(
            name="Tube 200ml", name_i18n={}, brand="",
            group=SimpleNamespace(name="Format", name_i18n={}))
        self.assertIsNone(selected_options_block_reason([opt]))


def _model_dish():
    from menu.models import Category, Dish, SuperCategory
    sc = SuperCategory(id=1, name="Care", slug="care")
    cat = Category(id=2, name="Hygiene", slug="hygiene",
                   super_category=sc)
    dish = Dish(
        id=3, category=cat, name="Cleaner 1L", slug="cleaner-1l",
        price=Decimal("40.00"), low_stock_threshold=7,
        attributes={
            "sku": "MS-1", "brand": "Sahara", "unit": "1L",
            "expiry_date": "2027-01-01", "min_age": "0",
            "lot_number": "LOT-SECRET-9",
            "regulated_medicine": "true",
            "prescription_only": "true",
        })
    dish._prefetched_objects_cache = {
        "options": [], "option_groups": [], "combo_components": []}
    return dish


class PublicFieldLeakTests(SimpleTestCase):
    def test_public_hides_internal_attributes_and_threshold(self):
        from menu.serializers import DishSerializer
        data = DishSerializer(_model_dish(), context={}).data
        for key in ("lot_number", "regulated_medicine",
                    "prescription_only"):
            self.assertNotIn(key, data["attributes"])
        self.assertEqual(data["attributes"]["sku"], "MS-1")
        self.assertEqual(data["attributes"]["expiry_date"], "2027-01-01")
        self.assertIsNone(data["low_stock_threshold"])

    def test_owner_preview_keeps_internal_fields(self):
        from menu.serializers import DishSerializer
        data = DishSerializer(
            _model_dish(), context={"can_preview": True}).data
        self.assertEqual(data["attributes"]["lot_number"], "LOT-SECRET-9")
        self.assertEqual(data["low_stock_threshold"], 7)
