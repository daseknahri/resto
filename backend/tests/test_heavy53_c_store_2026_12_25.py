"""Heavy53 C store (25 Dec 2026): fresh store gaps off heavy52-integrate.

Proven gaps on 6d642dd9:
- Owner winback_message is broadcast copy (push + email to past
  customers) refused nowhere at write; heavy50 only scrubbed it at
  send time, so a medicine winback stored silently and the owner
  never learned it would not ship as written (profile-copy parity).
- Marketplace menu payload still ships the owner cod_enabled
  toggle to anonymous callers although heavy52 removed it from
  public meta for the same reason; no FE surface reads it
  (cod_eligible / guest_cod_enabled are authoritative).
- Combo pack truth: a pack-min/step component (B2B pack 12) inside
  a combo at qty 1 transacted a single unit at the combo price,
  bypassing the pack rule the component itself enforces.
- WhatsApp weight truth: a weight line's ESTIMATED total fed an
  exact grand "Total" (and response total) although final weight
  re-prices it inside the tolerance band.
Parapharmacy copy, normal combos and priced carts keep passing.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.test import SimpleTestCase
from rest_framework import serializers as drf_serializers
from rest_framework.test import APIRequestFactory

from menu.views import OrderHandoffView


class WinbackMedicineTests(SimpleTestCase):
    def test_serializer_refuses_medicine_winback(self):
        from tenancy.serializers import ProfileSerializer
        ser = ProfileSerializer()
        with self.assertRaises(drf_serializers.ValidationError):
            ser.validate_winback_message(
                "Doliprane -20% today, order online")

    def test_serializer_parapharmacy_winback_passes(self):
        from tenancy.serializers import ProfileSerializer
        ser = ProfileSerializer()
        self.assertEqual(
            ser.validate_winback_message(
                "Parapharmacie: -20% on hydrating care"),
            "Parapharmacie: -20% on hydrating care")
        self.assertEqual(ser.validate_winback_message(""), "")


class MarketplaceCodEnabledLeakTests(SimpleTestCase):
    def test_marketplace_payload_has_no_cod_enabled(self):
        # Source pin: the anonymous cached body must not carry the
        # owner toggle (heavy52 meta parity); cod_eligible stays.
        import inspect

        from accounts import views as accounts_views
        src = inspect.getsource(accounts_views.MarketplaceMenuView)
        self.assertNotIn('"cod_enabled": cod_enabled', src)
        self.assertIn('"cod_eligible"', src)


def _comp(**kw):
    base = dict(
        id=1, name="Boite 30", slug="boite-30", name_i18n={},
        description="", description_i18n={}, tags=[], allergens=[],
        attributes={}, category=None, combo_components=[],
        image_url="", gallery_urls=[], currency="MAD",
        price=Decimal("100.00"), category_id=1,
        is_available=True, is_published=True, stock_qty=None,
        selling_mode="piece", price_visibility="public",
        availability_schedule=None, pack_min_qty=None,
        pack_step_qty=None,
    )
    base.update(kw)
    return SimpleNamespace(**base)


class ComboPackTruthTests(SimpleTestCase):
    def _serializer_combo(self, comp, qty):
        from menu.serializers import DishSerializer
        row = SimpleNamespace(component=comp, qty=qty)
        instance = SimpleNamespace(
            combo_components=SimpleNamespace(all=lambda: [row]))
        return DishSerializer().get_combo_unavailable(instance)

    def _marketplace_combo(self, comp, qty):
        from accounts.views import _mkt_apply_live_dish_flags
        dish = {"_availability_schedule": None,
                "combo_unavailable": False,
                "_combo_components": [{"id": comp.id, "qty": qty}]}
        body = {"super_categories": [{"categories": [
            {"dishes": [dish]}]}]}
        dish_model = MagicMock()
        dish_model.objects.filter.return_value \
            .select_related.return_value = [comp]
        with patch("menu.models.Dish", dish_model):
            _mkt_apply_live_dish_flags(body, profile=None)
        return dish["combo_unavailable"]

    def _order_combo(self, comp, qty):
        from menu.order_service import _combo_component_unavailable
        row = SimpleNamespace(component=comp, qty=qty)
        dish = SimpleNamespace(
            combo_components=SimpleNamespace(all=lambda: [row]))
        from datetime import datetime, timezone as _tz
        return _combo_component_unavailable(
            dish, now_local=datetime.now(_tz.utc))

    def test_below_pack_component_unavailable_everywhere(self):
        comp = _comp(id=31, pack_min_qty=12, pack_step_qty=12)
        self.assertTrue(self._serializer_combo(comp, 1))
        self.assertTrue(self._marketplace_combo(comp, 1))
        self.assertTrue(self._order_combo(comp, 1))
        # Off-step above the minimum is the same bypass.
        self.assertTrue(self._order_combo(comp, 13))

    def test_pack_satisfying_component_passes_everywhere(self):
        comp = _comp(id=32, pack_min_qty=12, pack_step_qty=12)
        self.assertFalse(self._serializer_combo(comp, 12))
        self.assertFalse(self._marketplace_combo(comp, 24))
        self.assertFalse(self._order_combo(comp, 12))
        plain = _comp(id=33)
        self.assertFalse(self._order_combo(plain, 1))


def _wa_dish(slug, name, **kw):
    base = dict(
        slug=slug, name=name, price=Decimal("10.00"), currency="MAD",
        category_id=1, selling_mode="piece", price_visibility="public",
        pack_min_qty=None, pack_step_qty=None, stock_qty=None,
        stock_on_confirmation=False, is_demo=False, attributes={},
        combo_components=SimpleNamespace(all=lambda: []),
        option_groups=SimpleNamespace(all=lambda: []),
        unit_step=None, min_qty=None, weight_tolerance_pct=None,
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


class WhatsappWeightEstimateTruthTests(SimpleTestCase):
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
            business_type="grocery",
            capabilities={"tables": False, "dine_in": False,
                          "waiter": False, "kitchen": False,
                          "reservations": False},
        )
        _WaView.test_profile = self.profile
        _WaView.test_dishes = {
            "soap": _wa_dish("soap", "Soap"),
            "dates": _wa_dish(
                "dates", "Dates", price=Decimal("80.00"),
                selling_mode="weight",
                unit_step=Decimal("0.250"),
                min_qty=Decimal("0.250"),
                weight_tolerance_pct=Decimal("10")),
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

    def test_weight_cart_total_marked_estimated(self):
        res = self._pickup([{"slug": "dates", "qty": 1,
                             "qty_decimal": "0.500"}])
        self.assertEqual(res.status_code, 200, res.data)
        self.assertIn("Total: ~40.00 MAD", res.data["message"])
        self.assertTrue(res.data["total_estimated"])

    def test_mixed_weight_priced_subtotal_estimated(self):
        self.profile.delivery_fee = Decimal("15.00")
        request = self.factory.post(
            "/api/order-handoff/",
            {"items": [{"slug": "dates", "qty": 1,
                        "qty_decimal": "0.500"},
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
        self.assertIn("Subtotal: ~50.00 MAD", res.data["message"])
        self.assertIn("Total: ~65.00 MAD", res.data["message"])
        self.assertTrue(res.data["total_estimated"])

    def test_priced_only_cart_total_exact_unchanged(self):
        res = self._pickup([{"slug": "soap", "qty": 2}])
        self.assertEqual(res.status_code, 200, res.data)
        self.assertIn("Total: 20.00 MAD", res.data["message"])
        self.assertNotIn("~", res.data["message"].split("Total:")[1])
        self.assertFalse(res.data["total_estimated"])
