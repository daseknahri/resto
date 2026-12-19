"""Menu-only product mode (14 Dec 2026): online menu + WhatsApp only.

Mock-based SimpleTestCase (no DB), matching the suite convention.
Covers: surface classifier, middleware guard, entitlements override,
capability collapse, handoff serializer rules, and the WhatsApp handoff
working on a plan with no ordering flags when menu-only mode is on.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.core.cache import cache
from django.http import JsonResponse
from django.test import RequestFactory, SimpleTestCase
from rest_framework.test import APIRequestFactory

from menu.views import OrderHandoffSerializer, OrderHandoffView
from tenancy.menu_only import MenuOnlyModeMiddleware, menu_only_blocked
from tenancy.models import Profile
from tenancy.serializers import ProfileSerializer
from tenancy.tiering import plan_entitlements


class SurfaceClassifierTests(SimpleTestCase):
    def test_pos_surfaces_blocked(self):
        for path in [
            "/api/place-order/",
            "/api/checkout-intent/",
            "/api/order-eligibility/",
            "/api/staff/orders/",
            "/api/staff/orders/3/items/ready-all/",
            "/api/waiter-call/",
            "/api/owner/waiter-calls/",
            "/api/owner/chat/",
            "/api/availability/",
            "/api/tables/",
            "/api/tables/4/",
            "/api/owner/orders/bulk-status/",
            "/api/owner/orders/9/status/",
            "/api/owner/orders/9/delivery-action/",
            "/api/owner/orders/9/mark-paid/",
            "/api/owner/driver-cash-handin/confirm/",
            "/api/owner/drivers/",
            "/api/owner/drawer/open/",
            "/api/owner/z-report/",
            "/api/owner/wallet/topup/",
            "/api/owner/staff/",
            "/api/owner/promotions/",
            "/api/owner/branches/",
            "/api/owner/dishes/5/recipe/",
            # v1 alias collapses onto the same classification
            "/api/v1/place-order/",
            "/api/v1/staff/orders/",
        ]:
            self.assertTrue(menu_only_blocked(path, "POST"), path)

    def test_menu_surface_allowed(self):
        for path in [
            "/api/meta/",
            "/api/profile/",
            "/api/order-handoff/",
            "/api/categories/",
            "/api/dishes/",
            "/api/dish-options/",
            "/api/option-groups/",
            "/api/owner/sections/",
            "/api/owner/menu/import/",
            "/api/owner/apply-template/",
            "/api/uploads/image/",
            "/api/login/",
            "/api/session/",
            # read-only historical order history after a downgrade
            "/api/owner/orders/",
            "/api/owner/orders/9/",
            "/api/staff/change-password/",
            "/api/owner/dashboard/",
            "/api/table-context/table-1/",
            # Renewal proof + own-data portability (16 Dec fixes 2): the
            # 99 MAD owner must see scans/handoffs and export their data.
            "/api/analytics/summary/",
            "/api/owner/analytics/export/",
            "/api/owner/data-export/",
            "/api/v1/analytics/summary/",
            "/api/v1/owner/data-export/",
        ]:
            self.assertFalse(menu_only_blocked(path, "GET"), path)

    def test_pos_analytics_still_blocked(self):
        for path in [
            "/api/owner/repeat-analytics/",
            "/api/owner/revenue-chart/",
            "/api/owner/best-sellers/",
            "/api/owner/commission-statement/",
            "/api/owner/orders/export/",
        ]:
            self.assertTrue(menu_only_blocked(path, "GET"), path)


class MiddlewareTests(SimpleTestCase):
    def _run(self, path, *, menu_only, method="POST"):
        factory = RequestFactory()
        request = getattr(factory, method.lower())(path)
        request.tenant = SimpleNamespace(id=1, slug="demo")
        sentinel = JsonResponse({"ok": True})
        middleware = MenuOnlyModeMiddleware(lambda req: sentinel)
        with patch(
            "tenancy.menu_only.tenant_product_code",
            return_value="menu_whatsapp" if menu_only else "full_pos",
        ) as check:
            response = middleware(request)
        return response, sentinel, check

    def test_blocked_surface_403_in_menu_only(self):
        response, _sentinel, _check = self._run("/api/place-order/", menu_only=True)
        self.assertEqual(response.status_code, 403)
        self.assertIn(b"menu_only_mode", response.content)

    def test_full_product_unchanged(self):
        response, sentinel, _check = self._run("/api/place-order/", menu_only=False)
        self.assertIs(response, sentinel)

    def test_allowed_path_never_queries_profile(self):
        response, sentinel, check = self._run("/api/order-handoff/", menu_only=True)
        self.assertIs(response, sentinel)
        check.assert_not_called()

    def test_options_preflight_never_blocked(self):
        response, sentinel, check = self._run(
            "/api/place-order/", menu_only=True, method="OPTIONS"
        )
        self.assertIs(response, sentinel)
        check.assert_not_called()


class EntitlementsTests(SimpleTestCase):
    def _plan(self, **kw):
        base = dict(
            code="pro", name="Pro", can_checkout=True, can_whatsapp_order=True,
            max_languages=4, max_dishes=0, max_staff_accounts=0, is_active=True,
        )
        base.update(kw)
        return SimpleNamespace(**base)

    def test_menu_only_overrides_pro_plan(self):
        ents = plan_entitlements(self._plan(), menu_only_mode=True)
        self.assertEqual(ents["ordering_mode"], "whatsapp_only")
        self.assertTrue(ents["can_whatsapp_order"])
        self.assertTrue(ents["can_order"])
        self.assertFalse(ents["can_checkout"])
        self.assertFalse(ents["can_in_app_order"])
        self.assertTrue(ents["menu_only_mode"])

    def test_menu_only_works_on_flagless_plan(self):
        ents = plan_entitlements(
            self._plan(can_checkout=False, can_whatsapp_order=False),
            menu_only_mode=True,
        )
        self.assertEqual(ents["ordering_mode"], "whatsapp_only")
        self.assertTrue(ents["can_whatsapp_order"])

    def test_default_unchanged(self):
        ents = plan_entitlements(self._plan())
        self.assertEqual(ents["ordering_mode"], "checkout")
        self.assertFalse(ents["menu_only_mode"])


class CapabilityTests(SimpleTestCase):
    def test_menu_only_collapses_capabilities(self):
        profile = Profile(business_type="restaurant", menu_only_mode=True)
        self.assertEqual(
            profile.capabilities,
            {"tables": False, "dine_in": False, "waiter": False,
             "kitchen": False, "reservations": False},
        )

    def test_default_restaurant_unchanged(self):
        profile = Profile(business_type="restaurant")
        self.assertFalse(profile.menu_only_mode)
        self.assertTrue(all(profile.capabilities.values()))


class ProfileSerializerTests(SimpleTestCase):
    def test_menu_only_mode_is_owner_read_only(self):
        field = ProfileSerializer().fields["menu_only_mode"]
        self.assertTrue(field.read_only)


class HandoffSerializerMenuOnlyTests(SimpleTestCase):
    ITEMS = [{"slug": "tagine", "qty": 1}]

    def test_delivery_address_only_no_pin(self):
        ser = OrderHandoffSerializer(
            data={
                "items": self.ITEMS,
                "fulfillment_type": "delivery",
                "customer_name": "Sara",
                "customer_phone": "+212600000001",
                "delivery_address": "Rue 12, Tanger",
            },
            context={"menu_only_mode": True},
        )
        self.assertTrue(ser.is_valid(), ser.errors)

    def test_name_required(self):
        ser = OrderHandoffSerializer(
            data={"items": self.ITEMS, "fulfillment_type": "pickup"},
            context={"menu_only_mode": True},
        )
        self.assertFalse(ser.is_valid())
        self.assertIn("customer_name", ser.errors)

    def test_delivery_phone_required_pickup_phone_optional(self):
        delivery = OrderHandoffSerializer(
            data={
                "items": self.ITEMS, "fulfillment_type": "delivery",
                "customer_name": "Sara", "delivery_address": "Rue 12",
            },
            context={"menu_only_mode": True},
        )
        self.assertFalse(delivery.is_valid())
        self.assertIn("customer_phone", delivery.errors)
        pickup = OrderHandoffSerializer(
            data={
                "items": self.ITEMS, "fulfillment_type": "pickup",
                "customer_name": "Sara",
            },
            context={"menu_only_mode": True},
        )
        self.assertTrue(pickup.is_valid(), pickup.errors)

    def test_full_product_pin_rule_unchanged(self):
        ser = OrderHandoffSerializer(
            data={
                "items": self.ITEMS, "fulfillment_type": "delivery",
                "delivery_address": "Rue 12",
            }
        )
        self.assertFalse(ser.is_valid())
        self.assertIn("delivery_location_url", ser.errors)


class _MenuOnlyHandoffView(OrderHandoffView):
    test_profile = None
    test_dishes = {}

    def _profile_for_tenant(self, tenant):
        return self.__class__.test_profile

    def _fetch_dishes(self, slugs, can_preview):
        return self.__class__.test_dishes

    def _fetch_options(self, option_ids, can_preview):
        return {}

    def _can_preview_unpublished(self, tenant):
        return False


class HandoffViewMenuOnlyTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.factory = APIRequestFactory()
        # Plan with NO ordering flags: menu-only mode alone must enable
        # the WhatsApp handoff.
        self.tenant = SimpleNamespace(
            id=1, name="Menu Demo",
            plan=SimpleNamespace(can_whatsapp_order=False, can_checkout=False),
        )
        self.profile = SimpleNamespace(
            is_menu_temporarily_disabled=False,
            menu_disabled_note="",
            is_menu_published=True,
            is_open=True,
            whatsapp="+212600971900",
            phone="",
            menu_only_mode=True,
            delivery_enabled=True,
            delivery_fee=Decimal("10.00"),
            delivery_per_km=Decimal("0"),
            business_hours_schedule={},
            timezone="Africa/Casablanca",
        )
        _MenuOnlyHandoffView.test_profile = self.profile
        _MenuOnlyHandoffView.test_dishes = {
            "tagine": SimpleNamespace(
                slug="tagine", name="Tagine poulet", price=Decimal("65.00"),
                currency="MAD", category_id=1,
                option_groups=SimpleNamespace(all=lambda: []),
            )
        }

    def _post(self, payload):
        request = self.factory.post("/api/order-handoff/", payload, format="json")
        request.tenant = self.tenant
        with patch(
            "menu.views._is_restaurant_currently_open", return_value=True
        ):
            return _MenuOnlyHandoffView.as_view()(request)

    def test_whatsapp_handoff_structured_message(self):
        response = self._post({
            "items": [{"slug": "tagine", "qty": 2}],
            "fulfillment_type": "delivery",
            "customer_name": "Sara",
            "customer_phone": "+212600000001",
            "delivery_address": "Rue 12, Tanger",
        })
        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(response.data["url"].startswith("https://wa.me/212600971900?text="))
        message = response.data["message"]
        self.assertIn("2 x Tagine poulet", message)
        self.assertIn("Customer: Sara", message)
        self.assertIn("Delivery address: Rue 12, Tanger", message)
        self.assertIn("Total: 140.00 MAD", message)  # 2x65 + 10 delivery
        self.assertIn("Please confirm availability", message)

    def test_delivery_disabled_rejected(self):
        self.profile.delivery_enabled = False
        response = self._post({
            "items": [{"slug": "tagine", "qty": 1}],
            "fulfillment_type": "delivery",
            "customer_name": "Sara",
            "customer_phone": "+212600000001",
            "delivery_address": "Rue 12, Tanger",
        })
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data["code"], "delivery_unavailable")
