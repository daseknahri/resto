"""Store-A clothing/retail variants proof tests (24 Dec 2026).

Gap: the WhatsApp handoff priced/weight lines named the chosen
variant but dropped its SKU (the quote line already carries it), so
the owner picking from the shelf could not tell TEE-M-RED from
TEE-M-BLUE by code. Priced + weight lines must name variant + SKU.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.core.cache import cache
from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory

from menu.views import OrderHandoffView


def _dish(slug, name, price, **over):
    dish = SimpleNamespace(
        slug=slug, name=name, price=Decimal(price), currency="MAD",
        category_id=10, option_groups=SimpleNamespace(all=lambda: []),
        selling_mode="piece", price_visibility="public",
        stock_qty=None, is_available=True, is_published=True,
        pack_min_qty=None, pack_step_qty=None,
        unit_step=None, min_qty=None, weight_tolerance_pct=None,
        attributes={},
    )
    for key, value in over.items():
        setattr(dish, key, value)
    return dish


class _View(OrderHandoffView):
    test_profile = None
    test_dishes = {}
    test_options = {}

    def _profile_for_tenant(self, tenant):
        return self.__class__.test_profile

    def _fetch_dishes(self, slugs, can_preview):
        return self.__class__.test_dishes

    def _fetch_options(self, option_ids, can_preview):
        return {i: self.__class__.test_options[i]
                for i in option_ids if i in self.__class__.test_options}

    def _fetch_active_table_by_slug(self, slug):
        return None

    def _can_preview_unpublished(self, tenant):
        return False


class WhatsAppVariantSkuTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.factory = APIRequestFactory()
        self.tenant = SimpleNamespace(
            id=1, name="Clothing Shop",
            plan=SimpleNamespace(can_whatsapp_order=True))
        _View.test_profile = SimpleNamespace(
            is_menu_temporarily_disabled=False, menu_disabled_note="",
            is_menu_published=True, is_open=True,
            whatsapp="+212600000000", phone="",
            business_type="retail")
        hh = patch("menu.pricing.HappyHour")
        mock_hh = hh.start()
        self.addCleanup(hh.stop)
        mock_hh.objects.filter.return_value.prefetch_related.return_value = []

    def _request(self, items):
        req = self.factory.post("/api/order-handoff/", {
            "fulfillment_type": "pickup",
            "customer_name": "Sara",
            "customer_phone": "+212600000000",
            "items": items,
        }, format="json")
        req.tenant = self.tenant
        return _View.as_view()(req)

    def test_priced_line_names_variant_and_sku(self):
        _View.test_dishes = {"tee": _dish("tee", "T-shirt", "199.00")}
        _View.test_options = {7: SimpleNamespace(
            id=7, name="M / Red", price_delta=Decimal("0"),
            price_absolute=Decimal("199.00"), sku="TEE-M-RED",
            barcode="", brand="", unit_label="", stock_qty=3,
            is_available=True, dish=SimpleNamespace(slug="tee"))}
        resp = self._request(
            [{"slug": "tee", "qty": 1, "option_ids": [7]}])
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertIn("M / Red", resp.data["message"])
        self.assertIn("SKU: TEE-M-RED", resp.data["message"])

    def test_weight_line_names_variant_and_sku(self):
        _View.test_dishes = {"fabric": _dish(
            "fabric", "Fabric", "80.00", selling_mode="weight",
            unit_step=Decimal("0.5"), min_qty=Decimal("0.5"))}
        _View.test_options = {8: SimpleNamespace(
            id=8, name="Red", price_delta=Decimal("0"),
            price_absolute=None, sku="FAB-RED",
            barcode="", brand="", unit_label="", stock_qty=None,
            is_available=True, dish=SimpleNamespace(slug="fabric"))}
        resp = self._request(
            [{"slug": "fabric", "qty": 1, "qty_decimal": "1.5",
              "option_ids": [8]}])
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertIn("Red", resp.data["message"])
        self.assertIn("SKU: FAB-RED", resp.data["message"])
