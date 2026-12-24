"""Integration 15 Dec: free-delivery quote trap + sample-menu publish guard.

1. A fresh Profile defaults delivery_enabled=True with all pricing 0, which
   quoted FREE delivery in the WhatsApp handoff and would charge 0 at
   checkout. Now: delivery_pricing_configured() names the state, the handoff
   says "fee to be confirmed" instead of quoting 0, a FRESH publish with
   delivery on + no fee is refused, published profiles get a
   delivery_fee_unconfigured publish warning, and a menu-only owner (own
   WhatsApp delivery, no admin pricing) can set delivery_fee /
   delivery_minimum_order themselves — full-POS owners still cannot
   (submitted values revert to the admin-set ones).
2. Starter-template sample categories/dishes seed as DRAFT
   (is_published=False) so the English sample menu can never go live
   untouched; the publish gate counts customer-visible dishes.

SimpleTestCase + mocks (no DB). Run with DJANGO_DEBUG=True.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import serializers

from menu.views import OrderHandoffView
from tenancy.delivery_pricing import delivery_pricing_configured
from tenancy.serializers import ProfileSerializer, _get_publish_warnings


def _profile(**over):
    base = dict(
        delivery_enabled=True, delivery_fee=Decimal("0"),
        delivery_base_fee=Decimal("0"), delivery_per_km=Decimal("0"),
        delivery_free_over=Decimal("0"), delivery_minimum_order=Decimal("0"),
        delivery_provider="", platform_delivery_enabled=False,
        menu_only_mode=False, is_menu_published=False,
        is_menu_temporarily_disabled=False, menu_disabled_note="",
        city="", lat=None, lng=None, directory_opt_in=False,
        whatsapp="", phone="",
    )
    base.update(over)
    return SimpleNamespace(**base)


class DeliveryPricingConfiguredTests(SimpleTestCase):
    def test_fresh_profile_defaults_are_unconfigured(self):
        self.assertFalse(delivery_pricing_configured(_profile()))

    def test_flat_base_or_per_km_counts(self):
        self.assertTrue(delivery_pricing_configured(_profile(delivery_fee=Decimal("10"))))
        self.assertTrue(delivery_pricing_configured(_profile(delivery_base_fee=Decimal("5"))))
        self.assertTrue(delivery_pricing_configured(_profile(delivery_per_km=Decimal("2"))))

    def test_free_over_alone_does_not_count(self):
        # Threshold with no fee under it = free for every order: same trap.
        self.assertFalse(delivery_pricing_configured(_profile(delivery_free_over=Decimal("100"))))

    def test_junk_values_are_unconfigured_not_exceptions(self):
        self.assertFalse(delivery_pricing_configured(_profile(delivery_fee="junk", delivery_per_km=None)))


class HandoffQuoteTests(SimpleTestCase):
    def test_unconfigured_fee_is_pending_not_free(self):
        fee = OrderHandoffView._quote_delivery_fee(_profile(), Decimal("50"), None, None)
        self.assertIsNone(fee)

    def test_configured_flat_fee_still_quotes(self):
        fee = OrderHandoffView._quote_delivery_fee(
            _profile(delivery_fee=Decimal("10")), Decimal("50"), None, None)
        self.assertEqual(fee, Decimal("10.00"))


class PublishWarningsTests(SimpleTestCase):
    def test_published_unconfigured_delivery_warns(self):
        with patch("menu.models.Dish") as mock_dish:
            mock_dish.objects.filter.return_value.count.return_value = 0
            warnings = _get_publish_warnings(_profile(is_menu_published=True))
        self.assertIn("delivery_fee_unconfigured", [w["code"] for w in warnings])

    def test_no_warning_when_configured_or_disabled_or_unpublished(self):
        with patch("menu.models.Dish") as mock_dish:
            mock_dish.objects.filter.return_value.count.return_value = 0
            for prof in (
                _profile(is_menu_published=True, delivery_fee=Decimal("10")),
                _profile(is_menu_published=True, delivery_enabled=False),
                _profile(is_menu_published=False),
            ):
                codes = [w["code"] for w in _get_publish_warnings(prof)]
                self.assertNotIn("delivery_fee_unconfigured", codes)


def _visible_menu_managers():
    cat = MagicMock()
    cat.objects.filter.return_value.count.return_value = 1
    dish = MagicMock()
    dish.objects.filter.return_value.count.return_value = 1
    return cat, dish


class FreshPublishDeliveryGateTests(SimpleTestCase):
    def _validate(self, attrs, instance):
        cat, dish = _visible_menu_managers()
        with patch("menu.models.Category", cat), patch("menu.models.Dish", dish):
            return ProfileSerializer(instance=instance).validate(attrs)

    def test_fresh_publish_delivery_on_no_fee_refused(self):
        with self.assertRaises(serializers.ValidationError) as ctx:
            self._validate({"is_menu_published": True}, _profile())
        self.assertIn("delivery_enabled", ctx.exception.detail)

    def test_fresh_publish_delivery_off_passes(self):
        out = self._validate(
            {"is_menu_published": True, "delivery_enabled": False}, _profile())
        self.assertTrue(out["is_menu_published"])

    def test_fresh_publish_admin_set_fee_passes(self):
        out = self._validate(
            {"is_menu_published": True}, _profile(delivery_fee=Decimal("10")))
        self.assertTrue(out["is_menu_published"])

    def test_menu_only_owner_sets_fee_in_publish_payload(self):
        out = self._validate(
            {"is_menu_published": True, "delivery_fee": Decimal("15"),
             "delivery_minimum_order": Decimal("50")},
            _profile(menu_only_mode=True, whatsapp="0612345678", phone=""))
        self.assertEqual(out["delivery_fee"], Decimal("15"))
        self.assertEqual(out["delivery_minimum_order"], Decimal("50"))

    def test_already_published_save_not_wedged(self):
        # Legacy published + unconfigured: unrelated saves still work
        # (the publish warning flags it instead of a hard block).
        out = self._validate(
            {"is_menu_published": True, "phone": "+212600000000"},
            _profile(is_menu_published=True))
        self.assertEqual(out["phone"], "+212600000000")


class OwnerDeliveryFeeWriteTests(SimpleTestCase):
    def test_full_pos_owner_fee_reverts_to_admin_value(self):
        # Heavy37 C: revert now scopes to PLATFORM-carried delivery;
        # own-carrier owners price their own delivery (proof file).
        inst = _profile(delivery_fee=Decimal("10"), delivery_minimum_order=Decimal("30"),
                        delivery_provider="platform",
                        platform_delivery_enabled=True)
        out = ProfileSerializer(instance=inst).validate(
            {"delivery_fee": Decimal("0"), "delivery_minimum_order": Decimal("0")})
        self.assertEqual(out["delivery_fee"], Decimal("10"))
        self.assertEqual(out["delivery_minimum_order"], Decimal("30"))

    def test_menu_only_owner_fee_bounds(self):
        inst = _profile(menu_only_mode=True)
        with self.assertRaises(serializers.ValidationError):
            ProfileSerializer(instance=inst).validate({"delivery_fee": Decimal("-1")})
        with self.assertRaises(serializers.ValidationError):
            ProfileSerializer(instance=inst).validate({"delivery_fee": Decimal("10001")})
        out = ProfileSerializer(instance=inst).validate({"delivery_fee": Decimal("12.50")})
        self.assertEqual(out["delivery_fee"], Decimal("12.50"))

    def test_platform_admin_can_set_fee_for_full_pos(self):
        user = SimpleNamespace(is_authenticated=True, is_superuser=False,
                               is_platform_admin=True)
        request = SimpleNamespace(user=user)
        out = ProfileSerializer(
            instance=_profile(), context={"request": request}).validate(
            {"delivery_fee": Decimal("20")})
        self.assertEqual(out["delivery_fee"], Decimal("20"))
