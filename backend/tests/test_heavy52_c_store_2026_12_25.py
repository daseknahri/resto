"""Heavy52 C store (25 Dec 2026): fresh store gaps off heavy51-integrate.

Proven gaps on 342a8d2e:
- Owner business_hours (+i18n) is free-text profile copy shipped in
  public meta and displayed on the lead page, but was never judged:
  "Ouvert 9h-20h - Doliprane en stock" advertised a medicine online
  (heavy51 judged description/note/receipt/zone/tags, not hours).
- Public /api/meta/ still shipped owner ops state no public surface
  reads: delivery_provider, platform_delivery_enabled,
  account_required_pickup_delivery, cod_enabled,
  slot_duration_minutes, is_menu_published (heavy48/51 removed the
  sibling sets; owner/staff tiers keep the full profile, referral
  points stay public for CustomerAccount).
- Combo truth: a component in a paused/unpublished category or
  section, a schedule-closed component, or a quote/service/
  on-request (request-only) component read available on the direct
  serializer + marketplace stamp and transacted at the combo's
  fixed price at checkout/WhatsApp, although the component itself
  is not orderable online at that moment / at a fixed price.
- WhatsApp handoff pricing truth: a cart mixing priced lines with
  quote/on-request lines printed a grand "Total" (and response
  total) covering only the priced lines; a quote/medicine line in
  another currency also poisoned the priced lines' currency check.
Parapharmacy copy and normal combos/carts must keep passing.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.test import SimpleTestCase
from rest_framework import serializers as drf_serializers
from rest_framework.test import APIRequestFactory

from menu.views import OrderHandoffView


class BusinessHoursMedicineTests(SimpleTestCase):
    def test_serializer_refuses_medicine_business_hours(self):
        from tenancy.serializers import ProfileSerializer
        ser = ProfileSerializer()
        with self.assertRaises(drf_serializers.ValidationError):
            ser.validate_business_hours(
                "Ouvert 9h-20h - Doliprane en stock")
        with self.assertRaises(drf_serializers.ValidationError):
            ser.validate_business_hours_i18n(
                {"fr": "Ouvert - paracetamol disponible"})

    def test_serializer_parapharmacy_hours_pass(self):
        from tenancy.serializers import ProfileSerializer
        ser = ProfileSerializer()
        self.assertIn("Parapharmacie", ser.validate_business_hours(
            "Parapharmacie ouverte 9h-20h"))
        self.assertEqual(
            ser.validate_business_hours_i18n(
                {"fr": "Soins: ouvert 9h-20h"}),
            {"fr": "Soins: ouvert 9h-20h"})

    def test_public_meta_scrubs_legacy_business_hours(self):
        from tenancy.api import _redact_meta_payload
        payload = {"profile": {
            "business_hours": "Ouvert - Doliprane en stock",
            "business_hours_i18n": {
                "fr": "Doliprane disponible",
                "en": "Open 9-20, hydrating care"},
            "tagline": "Parapharmacie du centre",
        }}
        out = _redact_meta_payload(payload, "public")["profile"]
        self.assertEqual(out["business_hours"], "")
        self.assertEqual(out["business_hours_i18n"],
                         {"fr": "", "en": "Open 9-20, hydrating care"})
        self.assertEqual(out["tagline"], "Parapharmacie du centre")


class PublicMetaInternalFieldTests(SimpleTestCase):
    INTERNAL = (
        "delivery_provider", "platform_delivery_enabled",
        "account_required_pickup_delivery", "cod_enabled",
        "slot_duration_minutes", "is_menu_published",
    )

    def test_internal_fields_not_public(self):
        from tenancy.api import _PUBLIC_PROFILE_FIELDS
        for field in self.INTERNAL:
            self.assertNotIn(field, _PUBLIC_PROFILE_FIELDS, field)
        # CustomerAccount referral + cart guest-COD stay public.
        for field in ("referral_enabled", "referral_reward_points",
                      "guest_cod_enabled", "delivery_enabled"):
            self.assertIn(field, _PUBLIC_PROFILE_FIELDS, field)

    def test_public_redact_drops_internal_owner_keeps(self):
        from tenancy.api import _redact_meta_payload
        profile = {field: "x" for field in self.INTERNAL}
        profile["referral_reward_points"] = 100
        out = _redact_meta_payload(
            {"profile": dict(profile)}, "public")["profile"]
        for field in self.INTERNAL:
            self.assertNotIn(field, out, field)
        self.assertEqual(out["referral_reward_points"], 100)
        owner = _redact_meta_payload(
            {"profile": dict(profile)}, "owner")["profile"]
        for field in self.INTERNAL:
            self.assertIn(field, owner, field)


def _category(**kw):
    base = dict(
        name="Soins", name_i18n={}, description="",
        description_i18n={}, slug="soins", image_url="",
        super_category=None, is_published=True,
        is_temporarily_disabled=False,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _comp(**kw):
    base = dict(
        id=1, name="Boite 30", slug="boite-30", name_i18n={},
        description="", description_i18n={}, tags=[], allergens=[],
        attributes={}, category=None, combo_components=[],
        image_url="", gallery_urls=[], currency="MAD",
        price=Decimal("100.00"), category_id=1,
        is_available=True, is_published=True, stock_qty=None,
        selling_mode="piece", price_visibility="public",
        availability_schedule=None,
    )
    base.update(kw)
    return SimpleNamespace(**base)


# A schedule that is closed at every instant the serializer/marketplace
# stamp evaluates (no days + a one-minute window in the past of any
# run is not deterministic; use days=[] with times -> window rule
# treats empty days as any day, so instead pin via a day that is not
# today is also run-dependent). The deterministic closed shape used
# by schedule_window tests: time_start == time_end is zero-length.
_CLOSED_SCHEDULE = {"days": ["mon", "tue", "wed", "thu", "fri",
                             "sat", "sun"],
                    "time_start": "03:00", "time_end": "03:00"}


class ComboComponentTruthTests(SimpleTestCase):
    def _serializer_combo(self, comp):
        from menu.serializers import DishSerializer
        if comp.category is not None and not hasattr(comp, "_state"):
            comp._state = SimpleNamespace(
                fields_cache={"category": comp.category})
            cat = comp.category
            if getattr(cat, "super_category", None) is not None \
                    and not hasattr(cat, "_state"):
                cat._state = SimpleNamespace(fields_cache={
                    "super_category": cat.super_category})
        row = SimpleNamespace(component=comp, qty=1)
        instance = SimpleNamespace(
            combo_components=SimpleNamespace(all=lambda: [row]))
        return DishSerializer().get_combo_unavailable(instance)

    def _marketplace_combo(self, comp):
        from accounts.views import _mkt_apply_live_dish_flags
        dish = {"_availability_schedule": None,
                "combo_unavailable": False,
                "_combo_components": [{"id": comp.id, "qty": 1}]}
        body = {"super_categories": [{"categories": [
            {"dishes": [dish]}]}]}
        dish_model = MagicMock()
        dish_model.objects.filter.return_value \
            .select_related.return_value = [comp]
        with patch("menu.models.Dish", dish_model):
            _mkt_apply_live_dish_flags(body, profile=None)
        return dish["combo_unavailable"]

    def _order_combo(self, comp):
        from menu.order_service import _combo_component_unavailable
        row = SimpleNamespace(component=comp, qty=1)
        dish = SimpleNamespace(
            combo_components=SimpleNamespace(all=lambda: [row]))
        from datetime import datetime, timezone as _tz
        return _combo_component_unavailable(
            dish, now_local=datetime.now(_tz.utc))

    def test_unorderable_components_read_unavailable_everywhere(self):
        section = _category(name="Section", slug="section",
                            is_temporarily_disabled=True)
        cases = [
            _comp(id=11, category=_category(
                is_temporarily_disabled=True)),
            _comp(id=12, category=_category(is_published=False)),
            _comp(id=13, category=_category(super_category=section)),
            _comp(id=14, availability_schedule=_CLOSED_SCHEDULE),
            _comp(id=15, selling_mode="quote"),
            _comp(id=16, selling_mode="service"),
            _comp(id=17, price_visibility="on_request"),
        ]
        for comp in cases:
            self.assertTrue(
                self._serializer_combo(comp), ("serializer", comp.id))
            self.assertTrue(
                self._marketplace_combo(comp), ("marketplace", comp.id))
            self.assertTrue(
                self._order_combo(comp), ("order", comp.id))

    def test_normal_component_passes_everywhere(self):
        comp = _comp(id=21, category=_category(name="Parapharmacie"))
        self.assertFalse(self._serializer_combo(comp))
        self.assertFalse(self._marketplace_combo(comp))
        self.assertFalse(self._order_combo(comp))


def _wa_dish(slug, name, **kw):
    base = dict(
        slug=slug, name=name, price=Decimal("10.00"), currency="MAD",
        category_id=1, selling_mode="piece", price_visibility="public",
        pack_min_qty=None, pack_step_qty=None, stock_qty=None,
        stock_on_confirmation=False, is_demo=False, attributes={},
        combo_components=SimpleNamespace(all=lambda: []),
        option_groups=SimpleNamespace(all=lambda: []),
    )
    base.update(kw)
    return SimpleNamespace(**base)


class _WaView(OrderHandoffView):
    test_profile = None
    test_dishes = {}

    def _profile_for_tenant(self, tenant):
        return self.__class__.test_profile

    def _fetch_dishes(self, slugs, can_preview):
        return {s: d for s, d in self.__class__.test_dishes.items()
                if s in slugs}

    def _fetch_options(self, option_ids, can_preview):
        return {}

    def _can_preview_unpublished(self, tenant):
        return False


class WhatsappQuoteTotalTruthTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.factory = APIRequestFactory()
        self.tenant = SimpleNamespace(
            id=1, name="DEMO Shop",
            plan=SimpleNamespace(can_whatsapp_order=True,
                                 can_checkout=True))
        self.profile = SimpleNamespace(
            is_menu_temporarily_disabled=False, menu_disabled_note="",
            is_menu_published=True, is_open=True,
            whatsapp="+212600971900", phone="", menu_only_mode=True,
            delivery_enabled=True, delivery_fee=Decimal("0"),
            delivery_per_km=Decimal("0"),
            delivery_minimum_order=Decimal("0"),
            business_hours_schedule={}, timezone="Africa/Casablanca",
            business_type="other",
            capabilities={"tables": False, "dine_in": False,
                          "waiter": False, "kitchen": False,
                          "reservations": False},
        )
        _WaView.test_profile = self.profile
        _WaView.test_dishes = {
            "soap": _wa_dish("soap", "Soap"),
            "cleaner": _wa_dish(
                "cleaner", "Cleaner", price=Decimal("0"),
                price_visibility="on_request", currency="EUR"),
            "doli": _wa_dish("doli", "Doliprane", currency="EUR"),
        }

    def _pickup(self, items):
        request = self.factory.post(
            "/api/order-handoff/",
            {"items": items, "fulfillment_type": "pickup",
             "customer_name": "Sara"}, format="json")
        request.tenant = self.tenant
        with patch("menu.views._is_restaurant_currently_open",
                   return_value=True):
            return _WaView.as_view()(request)

    def test_mixed_quote_cart_prints_no_grand_total(self):
        res = self._pickup([{"slug": "cleaner", "qty": 1},
                            {"slug": "soap", "qty": 2}])
        self.assertEqual(res.status_code, 200, res.data)
        self.assertIn("Subtotal: 20.00 MAD", res.data["message"])
        self.assertNotIn("Total:", res.data["message"])
        self.assertIsNone(res.data["total"])
        self.assertEqual(res.data["subtotal"], "20.00")
        self.assertEqual(res.data["currency"], "MAD")

    def test_medicine_info_line_does_not_poison_currency(self):
        res = self._pickup([{"slug": "doli", "qty": 1},
                            {"slug": "soap", "qty": 1}])
        self.assertEqual(res.status_code, 200, res.data)
        self.assertIn("Total: 10.00 MAD", res.data["message"])
        self.assertEqual(res.data["total"], "10.00")
        self.assertEqual(res.data["currency"], "MAD")

    def test_mixed_quote_delivery_fee_pending_not_quoted(self):
        self.profile.delivery_fee = Decimal("15.00")
        self.profile.delivery_minimum_order = Decimal("50.00")
        request = self.factory.post(
            "/api/order-handoff/",
            {"items": [{"slug": "cleaner", "qty": 1},
                       {"slug": "soap", "qty": 1}],
             "fulfillment_type": "delivery",
             "customer_name": "Sara",
             "customer_phone": "+212600000000",
             "delivery_address": "Rue 1"}, format="json")
        request.tenant = self.tenant
        with patch("menu.views._is_restaurant_currently_open",
                   return_value=True):
            res = _WaView.as_view()(request)
        self.assertEqual(res.status_code, 200, res.data)
        self.assertIn("Subtotal: 10.00 MAD", res.data["message"])
        self.assertNotIn("Total:", res.data["message"])
        self.assertIsNone(res.data["total"])
        self.assertIsNone(res.data["delivery_fee"])
        self.assertTrue(res.data["delivery_fee_pending"])

    def test_priced_only_cart_total_unchanged(self):
        res = self._pickup([{"slug": "soap", "qty": 2}])
        self.assertEqual(res.status_code, 200, res.data)
        self.assertIn("Total: 20.00 MAD", res.data["message"])
        self.assertEqual(res.data["total"], "20.00")
