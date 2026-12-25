"""Heavy49 C store (25 Dec 2026): fresh store gaps off heavy48-integrate.

Proven gaps on 888597ba:
- Platform flash-sale name/description never judged (heavy48
  residual): a medicine-named sale ("Doliprane -20%") shipped in
  the public marketplace flash_sale payload, discounted at
  marketplace checkout, and lit the directory flash_sale_active
  badge. Parapharmacy sales must keep passing.
- Medicine promos never apply (heavy48) but still entered the
  marketplace promo denorm, so the directory showed a "% off"
  badge for a discount that can never transact.
- Marketplace combo_unavailable stamp kept the pre-heavy48
  predicate (is_available / stock<=0 only, no qty): unpublished /
  expired / age-restricted / medicine (incl. component category)
  / stock<qty / missing components read available on the
  marketplace while checkout refuses the combo.
- Direct serializer combo check detached the component category
  even when it was already loaded (no-query stance), so a
  component in a medicine category read available.
- Public dish attributes used a 3-key denylist: arbitrary
  internal keys stored via import/legacy lanes (supplier, cost,
  margin, internal notes) shipped in public payloads. The write
  serializer allowlists 9 keys; public reads must allowlist the
  6 customer-relevant ones.
"""
from contextlib import contextmanager
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase


def _category(**kw):
    base = dict(
        name="Soins", name_i18n={}, description="",
        description_i18n={}, slug="soins", image_url="",
        super_category=None,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _dish(**kw):
    base = dict(
        id=1, name="Boite 30", slug="boite-30", name_i18n={},
        description="", description_i18n={}, tags=[], allergens=[],
        attributes={}, category=None, combo_components=[],
        image_url="", gallery_urls=[], currency="MAD",
        price=Decimal("100.00"), category_id=1,
        is_available=True, is_published=True, stock_qty=None,
    )
    base.update(kw)
    return SimpleNamespace(**base)


class FlashSaleMedicineTests(SimpleTestCase):
    def test_medicine_flash_sale_name_description_block(self):
        from menu.pharmacy_guard import flash_sale_block_reason
        for sale in (
            SimpleNamespace(name="Doliprane -20%", description=""),
            SimpleNamespace(name="Promo sante",
                            description="paracetamol offert"),
            {"name": "Amoxicilline days", "description": ""},
        ):
            self.assertEqual(
                flash_sale_block_reason(sale),
                "medicine_not_sold_online", sale)

    def test_parapharmacy_flash_sale_passes(self):
        from menu.pharmacy_guard import flash_sale_block_reason
        self.assertIsNone(flash_sale_block_reason(SimpleNamespace(
            name="Parapharmacie -20%",
            description="Soins hydratants")))
        self.assertIsNone(flash_sale_block_reason(SimpleNamespace(
            name="Soldes hiver", description="")))


def _promo(name, discount="20.00", description="", code=""):
    return SimpleNamespace(
        name=name, description=description, code=code,
        promo_type="percentage", discount_value=Decimal(discount),
        days=[], time_start="", time_end="",
        active_from=None, active_until=None)


class PromoDenormMedicineTests(SimpleTestCase):
    def _recompute(self, promos):
        from menu.promos_denorm import recompute_tenant_promos

        @contextmanager
        def _ctx(_schema):
            yield

        promotion = MagicMock()
        chain = promotion.objects.filter.return_value \
            .filter.return_value.order_by.return_value
        chain.__getitem__.return_value = promos
        profile = MagicMock()
        tenant = SimpleNamespace(pk=7, schema_name="shop")
        with patch("django_tenants.utils.schema_context", _ctx), \
                patch("django_tenants.utils.get_public_schema_name",
                      return_value="public"), \
                patch("menu.models.Promotion", promotion), \
                patch("tenancy.models.Profile", profile), \
                patch("accounts.views._bust_public_list_cache"):
            recompute_tenant_promos(tenant)
        _args, kwargs = profile.objects.filter.return_value \
            .update.call_args
        return kwargs["marketplace_promos"]

    def test_medicine_promo_excluded_from_badge_denorm(self):
        denorm = self._recompute([
            _promo("Doliprane -20%", "30.00"),
            _promo("Parapharmacie -20%", "20.00"),
        ])
        self.assertEqual(len(denorm), 1)
        self.assertEqual(denorm[0]["discount_value"], "20.00")

    def test_normal_promos_kept_and_capped_at_five(self):
        denorm = self._recompute(
            [_promo(f"Promo {i}", f"{30 - i}.00") for i in range(7)])
        self.assertEqual(len(denorm), 5)


class MarketplaceComboFlagsTests(SimpleTestCase):
    def _flags(self, components, carrier):
        from accounts.views import _mkt_apply_live_dish_flags
        dish = {"_availability_schedule": None,
                "combo_unavailable": False}
        dish.update(carrier)
        body = {"super_categories": [{"categories": [
            {"dishes": [dish]}]}]}
        dish_model = MagicMock()
        dish_model.objects.filter.return_value \
            .select_related.return_value = components
        with patch("menu.models.Dish", dish_model):
            _mkt_apply_live_dish_flags(body, profile=None)
        return dish

    def test_blocked_components_read_unavailable(self):
        cases = [
            _dish(id=11, is_published=False),
            _dish(id=12, attributes={"expiry_date": "2020-01-01"}),
            _dish(id=13, attributes={"min_age": "18"}),
            _dish(id=14, category=_category(name="Medicaments")),
            _dish(id=15, stock_qty=1),
            _dish(id=16, is_available=False),
        ]
        for comp in cases:
            dish = self._flags(
                [comp],
                {"_combo_components": [{"id": comp.id, "qty": 2}]})
            self.assertTrue(dish["combo_unavailable"], comp.id)
            self.assertNotIn("_combo_components", dish)

    def test_missing_component_reads_unavailable(self):
        dish = self._flags(
            [], {"_combo_components": [{"id": 99, "qty": 1}]})
        self.assertTrue(dish["combo_unavailable"])

    def test_sufficient_fresh_component_passes(self):
        comp = _dish(id=21, stock_qty=5,
                     category=_category(name="Parapharmacie"))
        dish = self._flags(
            [comp], {"_combo_components": [{"id": 21, "qty": 2}]})
        self.assertFalse(dish["combo_unavailable"])

    def test_legacy_ids_carrier_still_judged(self):
        comp = _dish(id=31, is_published=False)
        dish = self._flags([comp], {"_combo_component_ids": [31]})
        self.assertTrue(dish["combo_unavailable"])
        self.assertNotIn("_combo_component_ids", dish)


class SerializerComboCategoryTests(SimpleTestCase):
    def _combo(self, comp):
        from menu.serializers import DishSerializer
        row = SimpleNamespace(component=comp, qty=1)
        instance = SimpleNamespace(
            combo_components=SimpleNamespace(all=lambda: [row]))
        return DishSerializer().get_combo_unavailable(instance)

    def _comp(self, category, loaded=True):
        comp = _dish(category=category)
        comp._state = SimpleNamespace(fields_cache=(
            {"category": category} if loaded else {}))
        return comp

    def test_loaded_medicine_category_reads_unavailable(self):
        comp = self._comp(_category(name="Medicaments"))
        self.assertTrue(self._combo(comp))

    def test_loaded_normal_category_passes(self):
        comp = self._comp(_category(name="Parapharmacie"))
        self.assertFalse(self._combo(comp))

    def test_loaded_medicine_section_reads_unavailable(self):
        section = _category(name="Medicaments", slug="medicaments")
        cat = _category(name="Douleur", slug="douleur",
                        super_category=section)
        cat._state = SimpleNamespace(
            fields_cache={"super_category": section})
        self.assertTrue(self._combo(self._comp(cat)))


class PublicAttributesAllowlistTests(SimpleTestCase):
    def test_internal_attribute_keys_never_ship_publicly(self):
        from menu.serializers import public_dish_attributes
        attrs = {
            "sku": "ABC-1", "barcode": "6194000000001",
            "brand": "Acme", "unit": "500ml",
            "expiry_date": "2027-01-01", "min_age": "0",
            "lot_number": "LOT-9", "regulated_medicine": "true",
            "prescription_only": "true",
            "supplier": "Secret SARL", "cost": "12.00",
            "margin_pct": "40", "internal_note": "do not show",
        }
        self.assertEqual(public_dish_attributes(attrs), {
            "sku": "ABC-1", "barcode": "6194000000001",
            "brand": "Acme", "unit": "500ml",
            "expiry_date": "2027-01-01", "min_age": "0",
        })

    def test_non_dict_attributes_degrade_to_empty(self):
        from menu.serializers import public_dish_attributes
        self.assertEqual(public_dish_attributes(None), {})
        self.assertEqual(public_dish_attributes("x"), {})
        self.assertEqual(public_dish_attributes({}), {})
