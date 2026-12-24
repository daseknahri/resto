"""Store track C: P1/P2 tier truth for physical-product stores
(retail/grocery/pharmacy/other) on heavy34 9a4be06c (24 Dec 2026).

Walk: P1 99 catalogue + WhatsApp only; P2 149 online ordering +
confirm + delivery; reservation/table/kitchen NEVER for stores at
any tier; P1->P2 upgrade keeps catalogue/profile data.

Proven gaps (red first):
- Reservation slot availability, waitlist join and owner waitlist
  had no reservations-capability check: a P2/P3 STORE served table
  slots and accepted waitlist bookings although Profile.capabilities
  says reservations=False and owner reservation list/detail/export
  already refuse shops.
- Owner reservation bulk-status / bulk-reminder / timeline /
  reminder / bulk-reminder-result had no capability check either
  (list/detail/patch/export did): a P2 store owner could mutate
  reservation leads by direct API.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from tenancy.models import Profile
from tenancy.product_gating import product_blocked
from tenancy.tiering import plan_entitlements, product_code_for_plan

SHOP_TYPES = ("retail", "grocery", "pharmacy", "other")
CAP_KEYS = ("tables", "dine_in", "waiter", "kitchen", "reservations")


def _profile(business_type, plan_code="growth", menu_only=False):
    profile = Profile(business_type=business_type,
                      menu_only_mode=menu_only)
    profile._state.fields_cache["tenant"] = SimpleNamespace(
        plan=SimpleNamespace(code=plan_code))
    return profile


class StoreTierMatrixTests(SimpleTestCase):
    """Built truth that must keep holding (walk pins)."""

    def test_store_capabilities_off_at_p1_and_p2(self):
        for bt in SHOP_TYPES:
            for plan, menu_only in (("starter", True), ("growth", False)):
                caps = _profile(bt, plan, menu_only).capabilities
                self.assertFalse(any(caps[k] for k in CAP_KEYS),
                                 f"{bt}/{plan}: {caps}")

    def test_p2_restaurant_keeps_reservations_only(self):
        caps = _profile("restaurant", "growth").capabilities
        self.assertTrue(caps["reservations"])
        self.assertFalse(caps["tables"] or caps["kitchen"]
                         or caps["waiter"] or caps["dine_in"])

    def test_p1_route_gate_blocks_ordering_surfaces(self):
        for path in ("/api/place-order/", "/api/checkout-intent/",
                     "/api/owner/orders/1/status/",
                     "/api/owner/orders/bulk-status/",
                     "/api/owner/delivery-zone/",
                     "/api/owner/delivery-radius/",
                     "/api/owner/drivers/",
                     "/api/availability/", "/api/waitlist/",
                     "/api/owner/waitlist/",
                     "/api/owner/reservations/",
                     "/api/owner/tables/", "/api/owner/kitchen/",
                     "/api/waiter-call/", "/api/marketplace/order/"):
            self.assertTrue(product_blocked(path, "menu_whatsapp"), path)

    def test_p1_route_gate_keeps_catalogue_and_whatsapp(self):
        for path in ("/api/order-handoff/", "/api/owner/dishes/",
                     "/api/dishes", "/api/profile/", "/api/meta/",
                     "/api/owner/billing/", "/api/tier-upgrade-requests/"):
            self.assertFalse(product_blocked(path, "menu_whatsapp"), path)

    def test_p2_route_gate_allows_ordering_blocks_pos(self):
        for path in ("/api/place-order/", "/api/owner/orders/1/status/",
                     "/api/owner/orders/1/delivery-action/",
                     "/api/owner/delivery-zone/", "/api/owner/drivers/"):
            self.assertFalse(product_blocked(path, "online_ordering"), path)
        for path in ("/api/owner/tables/", "/api/owner/kitchen/",
                     "/api/waiter-call/", "/api/staff/orders/",
                     "/api/table-session/"):
            self.assertTrue(product_blocked(path, "online_ordering"), path)

    def test_entitlements_p1_vs_p2(self):
        plan = SimpleNamespace(code="starter", can_checkout=True,
                               can_whatsapp_order=True)
        p1 = plan_entitlements(plan, menu_only_mode=True)
        self.assertEqual(p1["product_code"], "menu_whatsapp")
        self.assertFalse(p1["can_checkout"])
        self.assertTrue(p1["can_whatsapp_order"])
        caps = p1["product_capabilities"]
        self.assertFalse(caps["order_dashboard"] or caps["delivery"]
                         or caps["in_system_checkout"]
                         or caps["reservations_dashboard"])
        plan2 = SimpleNamespace(code="growth", can_checkout=False,
                                can_whatsapp_order=True)
        p2 = plan_entitlements(plan2, menu_only_mode=False)
        self.assertEqual(p2["product_code"], "online_ordering")
        self.assertTrue(p2["can_checkout"])
        caps2 = p2["product_capabilities"]
        self.assertTrue(caps2["order_dashboard"] and caps2["delivery"]
                        and caps2["in_system_checkout"])
        self.assertFalse(caps2["pos"] or caps2["tables"]
                         or caps2["kitchen"] or caps2["waiter"])

    def test_upgrade_p1_to_p2_keeps_data_by_construction(self):
        # Product flips on plan + menu_only flag only; the upgrade
        # approval clears exactly that flag on the same Profile row
        # (catalogue/stock/delivery settings live on tenant/profile
        # rows it never touches).
        self.assertEqual(product_code_for_plan("starter", True),
                         "menu_whatsapp")
        self.assertEqual(product_code_for_plan("growth", False),
                         "online_ordering")
        from sales.billing import _set_menu_only_mode
        with patch("sales.billing.Profile") as mock_profile:
            _set_menu_only_mode(7, SimpleNamespace(code="growth"))
        mock_profile.objects.filter.assert_called_once_with(tenant_id=7)
        mock_profile.objects.filter.return_value.update \
            .assert_called_once_with(menu_only_mode=False)


class StoreReservationLeakTests(SimpleTestCase):
    """Red-first: store (reservations capability off) must refuse."""

    def _req(self, data=None):
        return SimpleNamespace(
            tenant=MagicMock(id=1), data=data or {},
            query_params={"date": "2026-12-30"}, user=MagicMock())

    def test_slot_availability_refuses_store(self):
        from menu.views import SlotAvailabilityView
        profile = MagicMock(max_covers_per_slot=0,
                            slot_duration_minutes=60)
        with patch("tenancy.capabilities.tenant_capability_enabled",
                   return_value=False), \
                patch("menu.views.Profile") as mock_profile:
            mock_profile.objects.filter.return_value.first \
                .return_value = profile
            resp = SlotAvailabilityView().get(self._req())
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.data.get("code"),
                         "reservations_unavailable")

    def test_waitlist_join_refuses_store_and_creates_nothing(self):
        from menu.views import WaitlistJoinView
        req = self._req({
            "name": "Sara", "phone": "0612345678",
            "booked_for": "2027-01-05T19:00:00+00:00", "party_size": 2,
        })
        with patch("tenancy.capabilities.tenant_capability_enabled",
                   return_value=False), \
                patch("menu.views.WaitlistEntry") as mock_we:
            resp = WaitlistJoinView().post(req)
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.data.get("code"),
                         "reservations_unavailable")
        mock_we.objects.create.assert_not_called()

    def test_owner_waitlist_refuses_store(self):
        from menu.views import OwnerWaitlistView
        with patch("tenancy.capabilities.tenant_capability_enabled",
                   return_value=False), \
                patch("menu.views.WaitlistEntry") as mock_we:
            mock_we.objects.all.return_value.order_by.return_value \
                .values.return_value = []
            resp = OwnerWaitlistView().get(self._req())
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.data.get("code"),
                         "reservations_unavailable")

    def test_owner_reservation_mutations_refuse_store(self):
        from sales.views import (
            OwnerReservationBulkReminderResultView,
            OwnerReservationBulkReminderView,
            OwnerReservationBulkStatusView,
            OwnerReservationReminderView,
            OwnerReservationTimelineView,
        )
        calls = [
            lambda: OwnerReservationBulkStatusView().post(self._req()),
            lambda: OwnerReservationBulkReminderView().post(self._req()),
            lambda: OwnerReservationBulkReminderResultView().post(
                self._req()),
            lambda: OwnerReservationTimelineView().get(self._req(), 1),
            lambda: OwnerReservationTimelineView().post(self._req(), 1),
            lambda: OwnerReservationReminderView().post(self._req(), 1),
        ]
        with patch("tenancy.capabilities.tenant_capability_enabled",
                   return_value=False):
            for call in calls:
                resp = call()
                self.assertEqual(resp.status_code, 403)
                self.assertEqual(resp.data.get("code"),
                                 "reservations_unavailable")
