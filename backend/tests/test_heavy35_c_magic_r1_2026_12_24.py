"""Heavy35 C Magic Stic R1 pilot walk (24 Dec 2026).

End-to-end R1 check on heavy34 9a4be06c as a Magic-type shop
(business_type=other, hygiene_b2b DEMO catalogue, placeholder data
only -- no Zouhir catalogue/prices invented): signup type ->
template -> storefront price visibility -> cart/WhatsApp handoff ->
owner-confirmation stock. Blockers proven red first:
- WhatsApp handoff accepted below-pack / off-step quantities (the
  DEMO hygiene rows are pack 12/10/8/20, on-request) although direct
  checkout refuses them via validate_pack_qty.
- WhatsApp handoff quoted variant stock it does not have (dish stock
  was checked, option/variant stock was not).
- A shop tenant could send a table context to the WhatsApp handoff
  (table_label/table_slug) although tables/dine-in capabilities are
  off and PlaceOrder refuses it -- table leakage + fulfillment bypass.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.core.cache import cache
from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory

from menu.views import OrderHandoffView

SHOP_CAPS = {"tables": False, "dine_in": False, "waiter": False,
             "kitchen": False, "reservations": False}


def _dish(slug, name, **kw):
    base = dict(
        slug=slug, name=name, price=Decimal("0"), currency="MAD",
        category_id=1, selling_mode="piece", price_visibility="public",
        pack_min_qty=None, pack_step_qty=None, stock_qty=None,
        stock_on_confirmation=False, is_demo=False, attributes={},
        combo_components=SimpleNamespace(all=lambda: []),
        option_groups=SimpleNamespace(all=lambda: []),
    )
    base.update(kw)
    return SimpleNamespace(**base)


class _WalkView(OrderHandoffView):
    test_profile = None
    test_dishes = {}
    test_options = {}

    def _profile_for_tenant(self, tenant):
        return self.__class__.test_profile

    def _fetch_dishes(self, slugs, can_preview):
        return {s: d for s, d in self.__class__.test_dishes.items()
                if s in slugs}

    def _fetch_options(self, option_ids, can_preview):
        return {i: o for i, o in self.__class__.test_options.items()
                if i in option_ids}

    def _can_preview_unpublished(self, tenant):
        return False


class MagicR1WalkTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.factory = APIRequestFactory()
        self.tenant = SimpleNamespace(
            id=1, name="DEMO Hygiene Shop",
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
            business_type="other", capabilities=dict(SHOP_CAPS),
        )
        _WalkView.test_profile = self.profile
        _WalkView.test_dishes = {
            # DEMO hygiene row shape: on-request, pack 12, deferred stock.
            "demo-cleaner": _dish(
                "demo-cleaner", "DEMO All-purpose cleaner 1L",
                price_visibility="on_request", pack_min_qty=12,
                pack_step_qty=12, stock_on_confirmation=True,
                is_demo=True, attributes={"unit": "carton x12"}),
            # Owner-priced public pack product (placeholder price).
            "demo-soap": _dish(
                "demo-soap", "DEMO Dish soap 750ml",
                price=Decimal("10.00"), pack_min_qty=12,
                pack_step_qty=12, stock_qty=48,
                stock_on_confirmation=True, is_demo=True),
            # Variant-stocked product.
            "demo-gloves": _dish(
                "demo-gloves", "DEMO Disposable gloves (100 pcs)",
                price=Decimal("20.00"), is_demo=True),
        }
        _WalkView.test_options = {
            7: SimpleNamespace(
                id=7, name="Size M", price_delta=Decimal("0"),
                price_absolute=None, sku="", barcode="", brand="",
                unit_label="", stock_qty=2, is_available=True,
                dish=_WalkView.test_dishes["demo-gloves"]),
        }

    def _post(self, payload):
        request = self.factory.post("/api/order-handoff/", payload,
                                    format="json")
        request.tenant = self.tenant
        with patch("menu.views._is_restaurant_currently_open",
                   return_value=True):
            return _WalkView.as_view()(request)

    def _pickup(self, items, **kw):
        payload = {"items": items, "fulfillment_type": "pickup",
                   "customer_name": "Sara"}
        payload.update(kw)
        return self._post(payload)

    # -- walk steps that already hold ---------------------------------
    def test_shop_capabilities_have_no_table_kitchen_reservation(self):
        from tenancy.models import Profile
        profile = Profile(business_type="other", menu_only_mode=False)
        self.assertEqual(profile.capabilities, SHOP_CAPS)

    def test_hygiene_template_is_demo_on_request_pack_deferred(self):
        from menu.menu_templates import TEMPLATES
        tpl = TEMPLATES["hygiene_b2b"]
        self.assertEqual(tpl["business_type"], "other")
        for cat in tpl["categories"]:
            for d in cat["dishes"]:
                self.assertTrue(d["name"].startswith("DEMO"))
                self.assertEqual(d["price_visibility"], "on_request")
                self.assertTrue(d["stock_on_confirmation"])
                self.assertGreaterEqual(d["pack_min_qty"], 8)

    def test_on_request_pack_quote_line_hides_price(self):
        res = self._pickup([{"slug": "demo-cleaner", "qty": 12}])
        self.assertEqual(res.status_code, 200, res.data)
        self.assertIn("12 x DEMO All-purpose cleaner 1L (quote request)",
                      res.data["message"])
        self.assertNotIn("Total", res.data["message"])
        self.assertIsNone(res.data["total"])
        self.assertTrue(res.data["quote_request_only"])

    def test_public_pack_line_priced_in_whatsapp_total(self):
        res = self._pickup([{"slug": "demo-soap", "qty": 24}])
        self.assertEqual(res.status_code, 200, res.data)
        self.assertIn("24 x DEMO Dish soap 750ml (10.00 MAD)",
                      res.data["message"])
        self.assertEqual(res.data["total"], "240.00")

    # -- blockers (red first) ------------------------------------------
    def test_handoff_refuses_below_pack_quote_qty(self):
        res = self._pickup([{"slug": "demo-cleaner", "qty": 1}])
        self.assertEqual(res.status_code, 400, res.data)
        self.assertEqual(res.data["code"], "invalid_pack_qty")

    def test_handoff_refuses_off_step_priced_qty(self):
        res = self._pickup([{"slug": "demo-soap", "qty": 13}])
        self.assertEqual(res.status_code, 400, res.data)
        self.assertEqual(res.data["code"], "invalid_pack_qty")

    def test_handoff_refuses_variant_stock_shortage(self):
        res = self._pickup([{"slug": "demo-gloves", "qty": 5,
                             "option_ids": [7]}])
        self.assertEqual(res.status_code, 400, res.data)
        self.assertEqual(res.data["code"], "items_unavailable")
        self.assertIn("demo-gloves", res.data["unavailable_slugs"])

    def test_shop_handoff_refuses_table_context(self):
        res = self._post({
            "items": [{"slug": "demo-soap", "qty": 12}],
            "table_label": "Table 4", "customer_name": "Sara"})
        self.assertEqual(res.status_code, 403, res.data)
        self.assertEqual(res.data["code"], "dine_in_unavailable")
