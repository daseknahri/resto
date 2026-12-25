"""Heavy48 C store (25 Dec 2026): fresh store gaps off heavy47-integrate.

Proven gaps on a15a2929:
- Medicine guard never judged allergens (free text via CSV import /
  legacy rows, displayed publicly) or currency (free text, public),
  and never judged promotion / happy-hour names: a medicine named
  only in the promo ("Doliprane -20%", code DOLIPRANE20) or the
  happy-hour rule displayed publicly and discounted a generic
  product at checkout / in the cart preview.
- Public /api/meta/ profile allowlist shipped owner ops state
  (auto_accept_orders, pending_sla_minutes, default_prep_minutes,
  auto_reset_availability); only owner surfaces read them.
- combo_unavailable read available when a component's finite stock
  was below the per-combo qty, the component was unpublished, or
  the component was expired/age-restricted (checkout refuses, the
  storefront offered it).
"""
from datetime import time
from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase


def _dish(**kw):
    base = dict(
        name="Boite 30", slug="boite-30", name_i18n={},
        description="", description_i18n={}, tags=[], allergens=[],
        attributes={}, category=None, combo_components=[],
        image_url="", gallery_urls=[], currency="MAD",
        price=Decimal("100.00"), category_id=1,
    )
    base.update(kw)
    return SimpleNamespace(**base)


class AllergenCurrencyMedicineTests(SimpleTestCase):
    def test_medicine_in_allergens_blocks(self):
        from menu.pharmacy_guard import medicine_block_reason
        self.assertEqual(
            medicine_block_reason(_dish(allergens=["doliprane"])),
            "medicine_not_sold_online")

    def test_medicine_in_allergens_string_blocks(self):
        from menu.pharmacy_guard import medicine_block_reason
        self.assertEqual(
            medicine_block_reason(_dish(allergens="paracetamol")),
            "medicine_not_sold_online")

    def test_medicine_currency_blocks(self):
        from menu.pharmacy_guard import medicine_block_reason
        self.assertEqual(
            medicine_block_reason(_dish(currency="DOLIPRANE")),
            "medicine_not_sold_online")

    def test_normal_allergens_and_currency_pass(self):
        from menu.pharmacy_guard import medicine_block_reason
        self.assertIsNone(medicine_block_reason(
            _dish(allergens=["gluten", "milk"], currency="MAD")))


class PromoMedicineTests(SimpleTestCase):
    def test_medicine_promo_name_description_code_block(self):
        from menu.pharmacy_guard import promo_block_reason
        for promo in (
            SimpleNamespace(name="Doliprane -20%", description="",
                            code=""),
            SimpleNamespace(name="Promo sante",
                            description="paracetamol offert", code=""),
            SimpleNamespace(name="Promo", description="",
                            code="DOLIPRANE20"),
            {"name": "Amoxicilline days", "description": "",
             "code": ""},
        ):
            self.assertEqual(
                promo_block_reason(promo), "medicine_not_sold_online",
                promo)

    def test_parapharmacy_promo_passes(self):
        from menu.pharmacy_guard import promo_block_reason
        self.assertIsNone(promo_block_reason(SimpleNamespace(
            name="Parapharmacie -20%",
            description="Soins hydratants", code="SOINS20")))

    def test_live_auto_promos_skip_medicine_promo(self):
        # _live_auto_promos reads Promotion rows; judge via the
        # shared helper contract instead of DB rows here (the
        # checkout loops use the same helper -- neighbours cover
        # the DB paths).
        from menu.pharmacy_guard import promo_block_reason
        self.assertEqual(
            promo_block_reason({"name": "Doliprane", "description": "",
                                "code": ""}),
            "medicine_not_sold_online")


class HappyHourMedicineTests(SimpleTestCase):
    def _rule(self, name):
        return SimpleNamespace(
            name=name, percent_off=20,
            start_time=time(14, 0), end_time=time(16, 0),
            categories=SimpleNamespace(all=lambda: []))

    def test_medicine_happy_hour_does_not_discount(self):
        from menu.pricing import effective_unit_price
        price, rule = effective_unit_price(
            _dish(), [self._rule("Doliprane happy hour")])
        self.assertEqual(price, Decimal("100.00"))
        self.assertIsNone(rule)

    def test_medicine_happy_hour_payload_hidden(self):
        from menu.pricing import happy_hour_payload
        self.assertIsNone(
            happy_hour_payload(self._rule("Paracetamol -20%")))

    def test_normal_happy_hour_still_discounts(self):
        from menu.pricing import effective_unit_price, happy_hour_payload
        rule = self._rule("Soins happy hour")
        price, winner = effective_unit_price(_dish(), [rule])
        self.assertEqual(price, Decimal("80.00"))
        self.assertIs(winner, rule)
        self.assertEqual(happy_hour_payload(rule)["name"],
                         "Soins happy hour")


class PublicProfileLeakTests(SimpleTestCase):
    def test_owner_ops_fields_not_public(self):
        from tenancy.api import _PUBLIC_PROFILE_FIELDS, _redact_meta_payload
        for field in ("auto_accept_orders", "pending_sla_minutes",
                      "default_prep_minutes", "auto_reset_availability"):
            self.assertNotIn(field, _PUBLIC_PROFILE_FIELDS, field)
        payload = {"profile": {
            "business_type": "retail", "auto_accept_orders": True,
            "pending_sla_minutes": 5, "default_prep_minutes": 15,
            "auto_reset_availability": True, "prep_eta_min": 10,
        }, "billing": {"status": "active"}}
        out = _redact_meta_payload(payload, "public")
        self.assertEqual(
            set(out["profile"]),
            {"business_type", "prep_eta_min"})

    def test_staff_keeps_profile(self):
        from tenancy.api import _redact_meta_payload
        payload = {"profile": {"auto_accept_orders": True},
                   "billing": {"status": "active", "amount_due": "1"}}
        out = _redact_meta_payload(payload, "staff")
        self.assertTrue(out["profile"]["auto_accept_orders"])


class ComboUnavailableTruthTests(SimpleTestCase):
    def _serializer(self):
        from menu.serializers import DishSerializer
        return DishSerializer()

    def _combo(self, comp, qty=1):
        rows = [SimpleNamespace(component=comp, qty=qty)]
        return SimpleNamespace(
            combo_components=SimpleNamespace(all=lambda: rows))

    def _comp(self, **kw):
        base = dict(name="Creme", slug="creme", name_i18n={},
                    description="", description_i18n={}, tags=[],
                    allergens=[], attributes={}, category=None,
                    combo_components=[], image_url="", gallery_urls=[],
                    currency="MAD", is_available=True,
                    is_published=True, stock_qty=None)
        base.update(kw)
        return SimpleNamespace(**base)

    def test_component_stock_below_combo_qty_unavailable(self):
        self.assertTrue(self._serializer().get_combo_unavailable(
            self._combo(self._comp(stock_qty=1), qty=2)))

    def test_unpublished_component_unavailable(self):
        self.assertTrue(self._serializer().get_combo_unavailable(
            self._combo(self._comp(is_published=False))))

    def test_expired_component_unavailable(self):
        self.assertTrue(self._serializer().get_combo_unavailable(
            self._combo(self._comp(
                attributes={"expiry_date": "2020-01-01"}))))

    def test_age_restricted_component_unavailable(self):
        self.assertTrue(self._serializer().get_combo_unavailable(
            self._combo(self._comp(attributes={"min_age": "18"}))))

    def test_sufficient_fresh_component_available(self):
        self.assertFalse(self._serializer().get_combo_unavailable(
            self._combo(self._comp(stock_qty=5), qty=2)))
        self.assertFalse(self._serializer().get_combo_unavailable(
            self._combo(self._comp(stock_qty=None), qty=2)))
