"""Product1 (18 Dec 2026): delivery carrier gate, account rule defaults,
own-rider stamp fields, simple reservations for menu-only tenants.
Mock/unsaved-instance style, matching suite convention (no DB)."""
from types import SimpleNamespace

from django.test import SimpleTestCase

from tenancy.menu_only import menu_only_blocked
from tenancy.models import Profile
from tenancy.product1 import (
    delivery_activation_error,
    delivery_provider_effective,
    own_rider_declared,
)
from tenancy.serializers import ProfileSerializer


def prof(**kw):
    base = dict(delivery_provider="", platform_delivery_enabled=False,
                own_rider_name="", own_rider_phone="")
    base.update(kw)
    return SimpleNamespace(**base)


class DeliveryCarrierGateTests(SimpleTestCase):
    def test_undeclared_cannot_activate(self):
        self.assertEqual(delivery_activation_error(prof()), "delivery_rider_required")

    def test_own_rider_can_activate(self):
        self.assertEqual(delivery_activation_error(prof(delivery_provider="own")), "")

    def test_platform_needs_admin_enrolment(self):
        self.assertEqual(
            delivery_activation_error(prof(delivery_provider="platform")),
            "delivery_platform_not_enrolled")
        self.assertEqual(delivery_activation_error(prof(
            delivery_provider="platform", platform_delivery_enabled=True)), "")

    def test_legacy_platform_enrolment_honoured(self):
        self.assertEqual(
            delivery_provider_effective(prof(platform_delivery_enabled=True)),
            "platform")

    def test_own_rider_declared_needs_name_and_dialable_phone(self):
        self.assertFalse(own_rider_declared(prof(own_rider_name="Yassine")))
        self.assertFalse(own_rider_declared(
            prof(own_rider_name="Yassine", own_rider_phone="123")))
        self.assertTrue(own_rider_declared(
            prof(own_rider_name="Yassine", own_rider_phone="0612345678")))

    def test_new_profile_delivery_off_by_default(self):
        self.assertFalse(Profile().delivery_enabled)
        self.assertEqual(Profile().delivery_provider, "")
        self.assertFalse(Profile().account_required_pickup_delivery)


class SerializerActivationGateTests(SimpleTestCase):
    def _ser(self, instance, data):
        return ProfileSerializer(instance=instance, data=data, partial=True)

    def test_turning_delivery_on_without_carrier_refused(self):
        inst = Profile(delivery_enabled=False, delivery_provider="")
        ser = self._ser(inst, {"delivery_enabled": True})
        self.assertFalse(ser.is_valid(), ser.errors)
        self.assertIn("delivery_provider", ser.errors)

    def test_turning_delivery_on_with_own_rider_ok(self):
        inst = Profile(delivery_enabled=False, delivery_provider="")
        ser = self._ser(inst, {
            "delivery_enabled": True, "delivery_provider": "own",
            "own_rider_name": "Yassine", "own_rider_phone": "0612345678"})
        self.assertTrue(ser.is_valid(), ser.errors)

    def test_own_rider_without_phone_refused(self):
        inst = Profile(delivery_enabled=False, delivery_provider="")
        ser = self._ser(inst, {
            "delivery_enabled": True, "delivery_provider": "own",
            "own_rider_name": "Yassine", "own_rider_phone": ""})
        self.assertFalse(ser.is_valid(), ser.errors)

    def test_platform_without_enrolment_refused(self):
        inst = Profile(delivery_enabled=False, platform_delivery_enabled=False)
        ser = self._ser(inst, {
            "delivery_enabled": True, "delivery_provider": "platform"})
        self.assertFalse(ser.is_valid(), ser.errors)

    def test_legacy_on_unrelated_save_not_wedged(self):
        inst = Profile(delivery_enabled=True, delivery_provider="")
        ser = self._ser(inst, {"tagline": "Best tacos"})
        self.assertTrue(ser.is_valid(), ser.errors)

    def test_removing_carrier_while_on_refused(self):
        inst = Profile(delivery_enabled=True, delivery_provider="own",
                       own_rider_name="Yassine", own_rider_phone="0612345678")
        ser = self._ser(inst, {"delivery_provider": ""})
        self.assertFalse(ser.is_valid(), ser.errors)


class MenuOnlyReservationTests(SimpleTestCase):
    def test_owner_reservations_board_blocked(self):
        # Superseded 19 Dec 2026 (three-products ruling): P1 reservations
        # land on the owner's WhatsApp; the board is Product 2/3. The
        # reservations *capability* stays on so the customer reserve page
        # (WhatsApp handoff) remains reachable.
        self.assertTrue(menu_only_blocked("/api/owner/reservations/", "GET"))
        self.assertTrue(menu_only_blocked("/api/owner/reservations/7/", "PUT"))

    def test_pos_still_blocked(self):
        self.assertTrue(menu_only_blocked("/api/place-order/", "POST"))
        self.assertTrue(menu_only_blocked("/api/owner/kitchen/", "GET")
                        or menu_only_blocked("/api/staff/orders/", "GET"))

    def test_capabilities_menu_only_keeps_reservations_only(self):
        caps = Profile(menu_only_mode=True, business_type="restaurant").capabilities
        self.assertTrue(caps["reservations"])
        self.assertFalse(caps["tables"])
        self.assertFalse(caps["waiter"])
        self.assertFalse(caps["kitchen"])
