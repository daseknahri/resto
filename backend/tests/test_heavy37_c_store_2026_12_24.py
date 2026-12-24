"""Heavy37 C store: P2 owner delivery-pricing editor proof (24 Dec 2026).

Base heavy36-integrate a0472385. Residual: delivery pricing was
admin-only except menu-only (P1) flat fee + minimum, so a P2 store
owner carrying their own delivery could not price it (fee/minimum
reverted, base/per-km/free-over/radius/zone read-only) and had to
wait for a platform admin. Owner pricing is now editable when the
carrier is not the platform network; platform-carried pricing stays
admin-set (submitted values revert, whole-profile PUT safe), and
commission / platform enrolment / menu-only mode stay read-only.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import serializers

from tenancy.serializers import ProfileSerializer

PRICING = {
    "delivery_fee": Decimal("15"),
    "delivery_base_fee": Decimal("5"),
    "delivery_per_km": Decimal("2.50"),
    "delivery_free_over": Decimal("200"),
    "delivery_minimum_order": Decimal("50"),
    "delivery_radius_km": 8.0,
    "delivery_zone_description": "Tangier centre",
}


def _profile(**over):
    base = dict(
        delivery_enabled=True, delivery_provider="own",
        own_rider_name="Rider", own_rider_phone="0612345678",
        platform_delivery_enabled=False,
        delivery_fee=Decimal("10"), delivery_base_fee=Decimal("0"),
        delivery_per_km=Decimal("0"), delivery_free_over=Decimal("0"),
        delivery_minimum_order=Decimal("30"), delivery_radius_km=None,
        delivery_zone_description="", delivery_commission_pct=Decimal("0"),
        menu_only_mode=False, is_menu_published=False,
        is_menu_temporarily_disabled=False, menu_disabled_note="",
        city="", lat=None, lng=None, directory_opt_in=False,
        whatsapp="0612345678", phone="",
    )
    base.update(over)
    return SimpleNamespace(**base)


class OwnerDeliveryPricingTests(SimpleTestCase):
    def test_p2_own_carrier_owner_sets_all_pricing(self):
        out = ProfileSerializer(instance=_profile()).validate(dict(PRICING))
        for key, value in PRICING.items():
            self.assertEqual(out[key], value, key)

    def test_p1_menu_only_owner_sets_distance_pricing_too(self):
        out = ProfileSerializer(
            instance=_profile(menu_only_mode=True)).validate(dict(PRICING))
        self.assertEqual(out["delivery_per_km"], Decimal("2.50"))
        self.assertEqual(out["delivery_radius_km"], 8.0)

    def test_platform_carrier_pricing_reverts_to_admin_values(self):
        inst = _profile(delivery_provider="platform",
                        platform_delivery_enabled=True)
        out = ProfileSerializer(instance=inst).validate(dict(PRICING))
        self.assertEqual(out["delivery_fee"], Decimal("10"))
        self.assertEqual(out["delivery_per_km"], Decimal("0"))
        self.assertEqual(out["delivery_minimum_order"], Decimal("30"))
        self.assertIsNone(out["delivery_radius_km"])
        self.assertEqual(out["delivery_zone_description"], "")

    def test_switching_platform_to_own_unlocks_pricing_same_payload(self):
        inst = _profile(delivery_provider="platform",
                        platform_delivery_enabled=True)
        out = ProfileSerializer(instance=inst).validate(
            {**PRICING, "delivery_provider": "own"})
        self.assertEqual(out["delivery_fee"], Decimal("15"))

    def test_switching_own_to_platform_locks_pricing_same_payload(self):
        inst = _profile(platform_delivery_enabled=True)
        out = ProfileSerializer(instance=inst).validate(
            {**PRICING, "delivery_provider": "platform"})
        self.assertEqual(out["delivery_fee"], Decimal("10"))

    def test_platform_admin_sets_pricing_even_on_platform_carrier(self):
        user = SimpleNamespace(is_authenticated=True, is_superuser=False,
                               is_platform_admin=True)
        out = ProfileSerializer(
            instance=_profile(delivery_provider="platform",
                              platform_delivery_enabled=True),
            context={"request": SimpleNamespace(user=user)},
        ).validate(dict(PRICING))
        self.assertEqual(out["delivery_fee"], Decimal("15"))

    def test_owner_pricing_bounds_refused(self):
        inst = _profile()
        for bad in ({"delivery_per_km": Decimal("-1")},
                    {"delivery_base_fee": Decimal("10001")},
                    {"delivery_free_over": Decimal("100001")},
                    {"delivery_fee": None},
                    {"delivery_radius_km": -1.0},
                    {"delivery_radius_km": 101.0},
                    {"delivery_radius_km": float("inf")},
                    {"delivery_radius_km": float("nan")}):
            with self.assertRaises(serializers.ValidationError, msg=str(bad)):
                ProfileSerializer(instance=inst).validate(bad)

    def test_radius_clear_and_zone_trim(self):
        inst = _profile(delivery_radius_km=5.0)
        out = ProfileSerializer(instance=inst).validate(
            {"delivery_radius_km": None,
             "delivery_zone_description": "  Medina  "})
        self.assertIsNone(out["delivery_radius_km"])
        self.assertEqual(out["delivery_zone_description"], "Medina")

    def test_commission_enrolment_and_mode_stay_read_only(self):
        s = ProfileSerializer(data={
            "delivery_commission_pct": "20",
            "platform_delivery_enabled": True,
            "menu_only_mode": True,
            "delivery_per_km": "2.50",
        }, partial=True)
        s.is_valid()
        self.assertNotIn("delivery_commission_pct", s.validated_data)
        self.assertNotIn("platform_delivery_enabled", s.validated_data)
        self.assertNotIn("menu_only_mode", s.validated_data)
        self.assertIn("delivery_per_km", s.validated_data)

    def test_fresh_publish_with_owner_per_km_in_payload_passes(self):
        cat, dish = MagicMock(), MagicMock()
        cat.objects.filter.return_value.count.return_value = 1
        dish.objects.filter.return_value.count.return_value = 1
        inst = _profile(is_menu_published=False, delivery_fee=Decimal("0"),
                        delivery_minimum_order=Decimal("0"))
        with patch("menu.models.Category", cat), patch("menu.models.Dish", dish):
            out = ProfileSerializer(instance=inst).validate(
                {"is_menu_published": True,
                 "delivery_per_km": Decimal("2.50")})
        self.assertTrue(out["is_menu_published"])
        self.assertEqual(out["delivery_per_km"], Decimal("2.50"))
