"""Heavy46 C store (25 Dec 2026): fresh store gaps off heavy45-integrate.

Proven gaps on 4e850fd0:
- Medicine guard still never judged customer-visible category /
  super-category descriptions (+i18n), dish attributes sku/unit,
  selected-variant sku/unit_label, or dish/category/section slugs:
  a medicine named only there displayed and transacted online
  (law 17-04 lane, same class heavy45 closed for description/tags).
- Public catalogue shipped category kitchen internals (station,
  course, tva_rate) and the section disabled_note; owner preview
  is the only reader that needs them.
- WhatsApp handoff: a medicine/expired/age line was information-only
  only on the happy path -- pack minimum, finite stock or a sold-out
  variant on that line 400'd the whole cart instead.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.core.cache import cache
from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory


def _dish(**kw):
    base = dict(
        name="Boite 30", slug="boite-30", name_i18n={},
        description="", description_i18n={}, tags=[], attributes={},
        category=None, combo_components=[],
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _cat(**kw):
    base = dict(
        name="Douleur", slug="douleur", name_i18n={},
        description="", description_i18n={}, super_category=None,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _sc(**kw):
    base = dict(name="Sante", slug="sante", name_i18n={},
                description="", description_i18n={})
    base.update(kw)
    return SimpleNamespace(**base)


class MedicineLaneTests(SimpleTestCase):
    def test_category_description_medicine_blocks(self):
        from menu.pharmacy_guard import medicine_block_reason
        self.assertEqual(
            medicine_block_reason(_dish(category=_cat(
                description="Doliprane et paracetamol en stock"))),
            "medicine_not_sold_online")
        self.assertEqual(
            medicine_block_reason(_dish(category=_cat(
                description_i18n={"fr": "Antibiotique sur ordonnance"}))),
            "medicine_not_sold_online")

    def test_super_category_description_medicine_blocks(self):
        from menu.pharmacy_guard import medicine_block_reason
        self.assertEqual(
            medicine_block_reason(_dish(category=_cat(
                super_category=_sc(
                    description="Medicaments et parapharmacie")))),
            "medicine_not_sold_online")
        self.assertEqual(
            medicine_block_reason(_dish(category=_cat(
                super_category=_sc(
                    description_i18n={"en": "Prescription medicines"})))),
            "medicine_not_sold_online")

    def test_attributes_sku_unit_medicine_blocks(self):
        from menu.pharmacy_guard import medicine_block_reason
        self.assertEqual(
            medicine_block_reason(_dish(
                attributes={"sku": "DOLIPRANE-1000"})),
            "medicine_not_sold_online")
        self.assertEqual(
            medicine_block_reason(_dish(
                attributes={"unit": "boite paracetamol"})),
            "medicine_not_sold_online")

    def test_slug_medicine_blocks(self):
        from menu.pharmacy_guard import medicine_block_reason
        self.assertEqual(
            medicine_block_reason(_dish(slug="doliprane-1000")),
            "medicine_not_sold_online")
        self.assertEqual(
            medicine_block_reason(_dish(category=_cat(
                slug="medicaments"))),
            "medicine_not_sold_online")
        self.assertEqual(
            medicine_block_reason(_dish(category=_cat(
                super_category=_sc(slug="ordonnance")))),
            "medicine_not_sold_online")

    def test_selected_option_sku_unit_label_blocks(self):
        from menu.pharmacy_guard import selected_options_block_reason
        opt = SimpleNamespace(
            name="Boite 30", name_i18n={}, brand="",
            sku="PARACETAMOL500", unit_label="",
            group=SimpleNamespace(name="Format", name_i18n={}))
        self.assertEqual(selected_options_block_reason([opt]),
                         "medicine_not_sold_online")
        snap = {"name": "Boite 30", "brand": "", "sku": "",
                "unit_label": "doliprane"}
        self.assertEqual(selected_options_block_reason([snap]),
                         "medicine_not_sold_online")

    def test_parapharmacy_still_passes(self):
        from menu.pharmacy_guard import (
            medicine_block_reason, selected_options_block_reason)
        dish = _dish(
            name="Creme hydratante", slug="creme-hydratante",
            attributes={"sku": "MS-1000", "unit": "tube 200ml"},
            category=_cat(
                name="Soins", slug="soins",
                description="Hygiene et beaute, vitamine C",
                super_category=_sc(
                    name="Hygiene", slug="hygiene",
                    description="Parapharmacie et cosmetique")))
        self.assertIsNone(medicine_block_reason(dish))
        opt = SimpleNamespace(
            name="Tube 200ml", name_i18n={}, brand="La Roche",
            sku="LR-200", unit_label="200ml",
            group=SimpleNamespace(name="Format", name_i18n={}))
        self.assertIsNone(selected_options_block_reason([opt]))


def _model_category():
    from menu.models import Category, SuperCategory
    sc = SuperCategory(
        id=1, name="Care", slug="care",
        disabled_note="OWNER-ONLY-NOTE")
    cat = Category(
        id=2, name="Hygiene", slug="hygiene", super_category=sc,
        station="grill-2", course=3, tva_rate=Decimal("20.00"))
    cat._prefetched_objects_cache = {"dishes": []}
    return sc, cat


class PublicFieldLeakTests(SimpleTestCase):
    def test_public_category_hides_kitchen_internals(self):
        from menu.serializers import CategorySerializer
        _sc_row, cat = _model_category()
        data = CategorySerializer(cat, context={}).data
        self.assertFalse(data["station"])
        self.assertFalse(data["course"])
        self.assertIsNone(data["tva_rate"])
        self.assertEqual(data["name"], "Hygiene")

    def test_owner_preview_keeps_category_internals(self):
        from menu.serializers import CategorySerializer
        _sc_row, cat = _model_category()
        data = CategorySerializer(
            cat, context={"can_preview": True}).data
        self.assertEqual(data["station"], "grill-2")
        self.assertEqual(data["course"], 3)
        self.assertEqual(str(data["tva_rate"]), "20.00")

    def test_public_section_hides_disabled_note(self):
        from menu.serializers import SuperCategorySerializer
        sc, _cat_row = _model_category()
        sc.category_count = 1
        data = SuperCategorySerializer(sc, context={}).data
        self.assertFalse(data["disabled_note"])
        preview = SuperCategorySerializer(
            sc, context={"can_preview": True}).data
        self.assertEqual(preview["disabled_note"], "OWNER-ONLY-NOTE")


def _handoff_dish(slug, name, **kw):
    base = dict(
        slug=slug, name=name, name_i18n={}, description="",
        description_i18n={}, tags=[], attributes={},
        category=None, combo_components=[],
        price=Decimal("40.00"), currency="MAD",
        selling_mode="piece", price_visibility="public",
        pack_min_qty=None, pack_step_qty=None, stock_qty=None,
        option_groups=SimpleNamespace(all=lambda: []),
    )
    base.update(kw)
    return SimpleNamespace(**base)


class HandoffMedicineInfoOnlyTests(SimpleTestCase):
    def setUp(self):
        from menu.views import OrderHandoffView

        class Dummy(OrderHandoffView):
            test_profile = None
            test_dishes = {}
            test_options = {}

            def _profile_for_tenant(self, tenant):
                return self.__class__.test_profile

            def _fetch_dishes(self, slugs, can_preview):
                return self.__class__.test_dishes

            def _fetch_options(self, option_ids, can_preview):
                return {i: self.__class__.test_options[i]
                        for i in option_ids
                        if i in self.__class__.test_options}

            def _fetch_active_table_by_slug(self, slug):
                return None

            def _can_preview_unpublished(self, tenant):
                return False

        self.Dummy = Dummy
        cache.clear()
        self.factory = APIRequestFactory()
        self.tenant = SimpleNamespace(
            id=1, name="Magic Demo",
            plan=SimpleNamespace(can_whatsapp_order=True))
        Dummy.test_profile = SimpleNamespace(
            is_menu_temporarily_disabled=False, menu_disabled_note="",
            is_menu_published=True, is_open=True,
            whatsapp="+212600000000", phone="",
            capabilities={"dine_in": False, "tables": False,
                          "waiter": False, "kitchen": False,
                          "reservations": False},
            delivery_enabled=False, language="en", timezone="UTC",
            menu_only_mode=True)
        hh = patch("menu.pricing.HappyHour")
        self.mock_hh = hh.start()
        self.addCleanup(hh.stop)
        self.mock_hh.objects.filter.return_value \
            .prefetch_related.return_value = []
        Dummy.test_options = {}

    def _request(self, items):
        req = self.factory.post(
            "/api/order-handoff/",
            {"fulfillment_type": "pickup",
             "customer_name": "Test",
             "customer_phone": "+212600000000",
             "items": items},
            format="json")
        req.tenant = self.tenant
        return self.Dummy.as_view()(req)

    def test_medicine_pack_stock_variant_still_info_only(self):
        # Pack minimum 12 + stock 1 + sold-out variant on the
        # medicine line: information-only, never a cart 400, and
        # the parapharmacy line still prices.
        med = _handoff_dish(
            "boite-30", "Doliprane 1000", pack_min_qty=12,
            pack_step_qty=12, stock_qty=1)
        para = _handoff_dish("creme", "Creme hydratante")
        self.Dummy.test_dishes = {"boite-30": med, "creme": para}
        self.Dummy.test_options = {5: SimpleNamespace(
            id=5, name="Boite 30", name_i18n={}, brand="",
            sku="", barcode="", unit_label="", stock_qty=0,
            is_available=True, price_delta=Decimal("0"),
            price_absolute=None,
            dish=SimpleNamespace(slug="boite-30"),
            group=SimpleNamespace(name="Format", name_i18n={}))}
        resp = self._request([
            {"slug": "boite-30", "qty": 5, "option_ids": [5]},
            {"slug": "creme", "qty": 1},
        ])
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["total"], "40.00")
        from urllib.parse import unquote_plus as unquote
        text = unquote(resp.data["url"])
        self.assertIn("Doliprane 1000", text)
        self.assertIn("information only", text)
        self.assertNotIn("5 x Doliprane", text)

    def test_expired_line_below_pack_still_info_only(self):
        expired = _handoff_dish(
            "lait", "Lait 1L", pack_min_qty=12, pack_step_qty=12,
            attributes={"expiry_date": "2020-01-01"})
        self.Dummy.test_dishes = {"lait": expired}
        resp = self._request([{"slug": "lait", "qty": 1}])
        self.assertEqual(resp.status_code, 200, resp.data)
        from urllib.parse import unquote_plus as unquote
        self.assertIn("not available to order online",
                      unquote(resp.data["url"]))
