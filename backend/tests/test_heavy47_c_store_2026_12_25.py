"""Heavy47 C store (25 Dec 2026): fresh store gaps off heavy46-integrate.

Proven gaps on 5900de2a:
- A combo containing an expired / expiry-unverified / age-restricted
  component transacted online: medicine_block_reason recursed into
  components, product_block_reason judged only the combo's own
  attributes.
- Medicine guard never judged barcode text (dish attributes.barcode
  and variant barcode, both free text shipped publicly and in order
  snapshots) or image/gallery URLs (a medicine named only in the
  photo filename displayed publicly under a generic product name).
- Public catalogue shipped stock_on_confirmation (owner stock-timing
  ops state); owner preview is the only reader that needs it.
"""
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase


def _dish(**kw):
    base = dict(
        name="Boite 30", slug="boite-30", name_i18n={},
        description="", description_i18n={}, tags=[], attributes={},
        category=None, combo_components=[], image_url="",
        gallery_urls=[],
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _cat(**kw):
    base = dict(
        name="Douleur", slug="douleur", name_i18n={},
        description="", description_i18n={}, super_category=None,
        image_url="",
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _sc(**kw):
    base = dict(name="Sante", slug="sante", name_i18n={},
                description="", description_i18n={}, image_url="")
    base.update(kw)
    return SimpleNamespace(**base)


def _combo(component):
    return _dish(
        name="Pack hygiene", slug="pack-hygiene",
        combo_components=[SimpleNamespace(component=component, qty=1)])


class ComboComponentBlockTests(SimpleTestCase):
    def test_expired_component_blocks_combo(self):
        from menu.pharmacy_guard import product_block_reason
        comp = _dish(name="Creme", slug="creme",
                     attributes={"expiry_date": "2020-01-01"})
        self.assertEqual(
            product_block_reason(_combo(comp), today=date(2026, 12, 25)),
            "product_expired")

    def test_unverified_expiry_component_blocks_combo(self):
        from menu.pharmacy_guard import product_block_reason
        comp = _dish(name="Creme", slug="creme",
                     attributes={"expiry_date": "soon"})
        self.assertEqual(
            product_block_reason(_combo(comp), today=date(2026, 12, 25)),
            "product_expiry_unverified")

    def test_age_restricted_component_blocks_combo(self):
        from menu.pharmacy_guard import product_block_reason
        comp = _dish(name="Boisson", slug="boisson",
                     attributes={"min_age": "18"})
        self.assertEqual(
            product_block_reason(_combo(comp), today=date(2026, 12, 25)),
            "age_restricted_online")

    def test_fresh_component_combo_passes(self):
        from menu.pharmacy_guard import product_block_reason
        comp = _dish(name="Creme hydratante", slug="creme-hydratante",
                     attributes={"expiry_date": "2027-06-01",
                                 "barcode": "6111234567890"})
        self.assertIsNone(
            product_block_reason(_combo(comp), today=date(2026, 12, 25)))


class BarcodeMedicineTests(SimpleTestCase):
    def test_attributes_barcode_medicine_blocks(self):
        from menu.pharmacy_guard import medicine_block_reason
        self.assertEqual(
            medicine_block_reason(_dish(
                attributes={"barcode": "DOLIPRANE-1000"})),
            "medicine_not_sold_online")

    def test_variant_barcode_medicine_blocks(self):
        from menu.pharmacy_guard import selected_options_block_reason
        opt = SimpleNamespace(
            name="Boite 30", name_i18n={}, brand="", sku="",
            barcode="PARACETAMOL500", unit_label="", image_url="",
            group=SimpleNamespace(name="Format", name_i18n={}))
        self.assertEqual(selected_options_block_reason([opt]),
                         "medicine_not_sold_online")
        snap = {"name": "Boite 30", "brand": "", "sku": "",
                "barcode": "doliprane", "unit_label": ""}
        self.assertEqual(selected_options_block_reason([snap]),
                         "medicine_not_sold_online")

    def test_numeric_barcode_passes(self):
        from menu.pharmacy_guard import (
            medicine_block_reason, selected_options_block_reason)
        self.assertIsNone(medicine_block_reason(_dish(
            name="Creme hydratante", slug="creme-hydratante",
            attributes={"barcode": "6111234567890"})))
        opt = SimpleNamespace(
            name="Tube 200ml", name_i18n={}, brand="", sku="LR-200",
            barcode="3337872412001", unit_label="200ml", image_url="",
            group=SimpleNamespace(name="Format", name_i18n={}))
        self.assertIsNone(selected_options_block_reason([opt]))


class ImageUrlMedicineTests(SimpleTestCase):
    def test_dish_image_and_gallery_medicine_blocks(self):
        from menu.pharmacy_guard import medicine_block_reason
        self.assertEqual(
            medicine_block_reason(_dish(
                image_url="https://cdn.example.com/doliprane-1000.jpg")),
            "medicine_not_sold_online")
        self.assertEqual(
            medicine_block_reason(_dish(
                gallery_urls=[
                    "https://cdn.example.com/creme.jpg",
                    "/media/paracetamol-500.png"])),
            "medicine_not_sold_online")

    def test_category_section_image_medicine_blocks(self):
        from menu.pharmacy_guard import medicine_block_reason
        self.assertEqual(
            medicine_block_reason(_dish(category=_cat(
                image_url="https://cdn.example.com/medicaments.jpg"))),
            "medicine_not_sold_online")
        self.assertEqual(
            medicine_block_reason(_dish(category=_cat(
                super_category=_sc(
                    image_url="/media/ordonnance-cover.jpg")))),
            "medicine_not_sold_online")

    def test_variant_image_medicine_blocks(self):
        from menu.pharmacy_guard import selected_options_block_reason
        opt = SimpleNamespace(
            name="Boite 30", name_i18n={}, brand="", sku="",
            barcode="", unit_label="",
            image_url="https://cdn.example.com/doliprane.jpg",
            group=SimpleNamespace(name="Format", name_i18n={}))
        self.assertEqual(selected_options_block_reason([opt]),
                         "medicine_not_sold_online")
        snap = {"name": "Boite 30", "brand": "", "sku": "",
                "unit_label": "",
                "image_url": "/media/paracetamol.png"}
        self.assertEqual(selected_options_block_reason([snap]),
                         "medicine_not_sold_online")

    def test_parapharmacy_images_pass(self):
        from menu.pharmacy_guard import medicine_block_reason
        dish = _dish(
            name="Creme hydratante", slug="creme-hydratante",
            image_url="https://cdn.example.com/creme-hydratante-200ml.jpg",
            gallery_urls=["/media/hygiene-tube.jpg"],
            category=_cat(
                name="Soins", slug="soins",
                image_url="/media/parapharmacie-soins.jpg",
                super_category=_sc(
                    name="Hygiene", slug="hygiene",
                    image_url="/media/hygiene-cover.jpg")))
        self.assertIsNone(medicine_block_reason(dish))


class PublicStockTimingLeakTests(SimpleTestCase):
    def _model_dish(self):
        from menu.models import Category, Dish, SuperCategory
        sc = SuperCategory(id=1, name="Care", slug="care")
        cat = Category(id=2, name="Hygiene", slug="hygiene",
                       super_category=sc)
        dish = Dish(
            id=3, category=cat, name="Creme", slug="creme",
            price=Decimal("40.00"), stock_on_confirmation=True)
        dish._prefetched_objects_cache = {
            "options": [], "option_groups": [], "combo_components": []}
        return dish

    def test_public_dish_hides_stock_on_confirmation(self):
        from menu.serializers import DishSerializer
        data = DishSerializer(self._model_dish(), context={}).data
        self.assertFalse(data["stock_on_confirmation"])
        self.assertEqual(data["name"], "Creme")

    def test_owner_preview_keeps_stock_on_confirmation(self):
        from menu.serializers import DishSerializer
        data = DishSerializer(
            self._model_dish(), context={"can_preview": True}).data
        self.assertTrue(data["stock_on_confirmation"])
