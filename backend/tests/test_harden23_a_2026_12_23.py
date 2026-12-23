"""Kepoli harden23 Track A: P1 WhatsApp handoff availability truth.

Fresh: OrderHandoffView._fetch_dishes filtered only is_available +
customer-visible, while checkout (resolve_available_dishes +
deplete_stock) also refuses schedule-closed dishes, unmakeable
combos and qty beyond finite stock. A stale QR menu / direct POST
could get a WhatsApp quote (with total) for a dish the menu hides
as schedule-closed/sold-out or beyond remaining stock -- the P1
owner then has to refuse in chat after a priced promise.
Preview (owner/staff) stays exempt, mirroring unpublished preview.
Wallet OFF.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.core.cache import cache
from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory

from menu.views import OrderHandoffView


def _dish(slug="burger", **over):
    base = dict(
        slug=slug, name="Burger", price=Decimal("10.00"), currency="MAD",
        category_id=10, is_available=True, stock_qty=None,
        availability_schedule=None,
        option_groups=SimpleNamespace(all=lambda: []),
        combo_components=SimpleNamespace(all=lambda: []),
    )
    base.update(over)
    return SimpleNamespace(**base)


class _Dummy(OrderHandoffView):
    test_profile = None
    test_dishes = {}
    test_can_preview = False

    def _profile_for_tenant(self, tenant):
        return self.__class__.test_profile

    def _fetch_dishes(self, slugs, can_preview):
        return {s: self.__class__.test_dishes[s] for s in slugs
                if s in self.__class__.test_dishes}

    def _fetch_options(self, option_ids, can_preview):
        return {}

    def _can_preview_unpublished(self, tenant):
        return self.__class__.test_can_preview


class Harden23AHandoffTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.factory = APIRequestFactory()
        self.tenant = SimpleNamespace(
            id=1, name="Demo", plan=SimpleNamespace(can_whatsapp_order=True))
        _Dummy.test_profile = SimpleNamespace(
            is_menu_temporarily_disabled=False, menu_disabled_note="",
            is_menu_published=True, is_open=True, menu_only_mode=True,
            whatsapp="+212600000000", phone="", timezone="Africa/Casablanca",
            language="fr", delivery_enabled=False)
        _Dummy.test_dishes = {"burger": _dish()}
        _Dummy.test_can_preview = False
        hh = patch("menu.pricing.HappyHour")
        mock = hh.start()
        self.addCleanup(hh.stop)
        mock.objects.filter.return_value.prefetch_related.return_value = []

    def _post(self, items):
        req = self.factory.post(
            "/api/order-handoff/",
            {"fulfillment_type": "pickup", "customer_name": "Amine",
             "customer_phone": "+212600000000", "items": items},
            format="json")
        req.tenant = self.tenant
        return _Dummy.as_view()(req)

    def test_stock_zero_dish_refused(self):
        _Dummy.test_dishes = {"burger": _dish(stock_qty=0)}
        r = self._post([{"slug": "burger", "qty": 1}])
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.data["code"], "items_unavailable")
        self.assertEqual(r.data["unavailable_slugs"], ["burger"])

    def test_qty_beyond_stock_aggregated_across_lines(self):
        _Dummy.test_dishes = {"burger": _dish(stock_qty=3)}
        r = self._post([{"slug": "burger", "qty": 2},
                        {"slug": "burger", "qty": 2}])
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.data["code"], "items_unavailable")

    def test_schedule_closed_dish_refused(self):
        # Zero-length window is closed at any instant (schedule_window).
        _Dummy.test_dishes = {"burger": _dish(availability_schedule={
            "days": [], "time_start": "12:00", "time_end": "12:00"})}
        r = self._post([{"slug": "burger", "qty": 1}])
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.data["code"], "items_unavailable")

    def test_combo_with_unavailable_component_refused(self):
        comp = SimpleNamespace(component=SimpleNamespace(
            is_available=False, stock_qty=None))
        _Dummy.test_dishes = {"burger": _dish(
            combo_components=SimpleNamespace(all=lambda: [comp]))}
        r = self._post([{"slug": "burger", "qty": 1}])
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.data["code"], "items_unavailable")

    def test_in_stock_open_dish_still_hands_off(self):
        _Dummy.test_dishes = {"burger": _dish(stock_qty=3)}
        r = self._post([{"slug": "burger", "qty": 3}])
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data["total"], "30.00")

    def test_owner_preview_exempt(self):
        _Dummy.test_can_preview = True
        _Dummy.test_dishes = {"burger": _dish(stock_qty=0)}
        r = self._post([{"slug": "burger", "qty": 1}])
        self.assertEqual(r.status_code, 200)
