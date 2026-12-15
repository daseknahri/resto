"""Menu-only polish round 15 Dec 2026: dead WhatsApp numbers refused at
entry/publish/handoff, WhatsApp message line-forgery collapsed, scheduled
handoff validated like place-order, serializer edges (NaN coords, bogus
table fulfillment). Pure / dummy-view tests — no DB rows needed.
"""
from datetime import datetime, timedelta, timezone as _tz
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.core.cache import cache
from django.test import SimpleTestCase
from rest_framework import serializers, status
from rest_framework.test import APIRequestFactory

from accounts.phone import whatsapp_digits
from menu.views import OrderHandoffView
from tenancy.serializers import ProfileSerializer


class WhatsappDigitsTests(SimpleTestCase):
    def test_resolvable_forms(self):
        self.assertEqual(whatsapp_digits("+212612345678"), "212612345678")
        self.assertEqual(whatsapp_digits("+212 6 12 34 56 78"), "212612345678")
        self.assertEqual(whatsapp_digits("00212612345678"), "212612345678")
        self.assertEqual(whatsapp_digits("0612345678"), "212612345678")
        self.assertEqual(whatsapp_digits("06 12 34 56 78"), "212612345678")
        self.assertEqual(whatsapp_digits("212612345678"), "212612345678")

    def test_unresolvable_forms_refuse(self):
        # Bare national number (missing trunk 0) — the classic owner typo.
        self.assertEqual(whatsapp_digits("612345678"), "")
        self.assertEqual(whatsapp_digits("061234"), "")  # short typo
        self.assertEqual(whatsapp_digits("123456"), "")
        self.assertEqual(whatsapp_digits("+0123456789"), "")  # 0 after cc
        self.assertEqual(whatsapp_digits("+212612345678901234"), "")  # >15
        self.assertEqual(whatsapp_digits(""), "")
        self.assertEqual(whatsapp_digits(None), "")


class ProfileWhatsappValidationTests(SimpleTestCase):
    def test_validate_whatsapp_refuses_dead_number(self):
        ser = ProfileSerializer()
        with self.assertRaises(serializers.ValidationError):
            ser.validate_whatsapp("612345678")
        with self.assertRaises(serializers.ValidationError):
            ser.validate_whatsapp("061234")
        self.assertEqual(ser.validate_whatsapp("0612345678"), "0612345678")
        self.assertEqual(ser.validate_whatsapp("+212612345678"), "+212612345678")
        self.assertEqual(ser.validate_whatsapp(""), "")

    def test_menu_only_publish_gate_requires_resolvable_number(self):
        instance = SimpleNamespace(
            menu_only_mode=True,
            whatsapp="612345678",  # stored typo from before the entry check
            phone="",
            is_menu_published=False,
            is_menu_temporarily_disabled=False,
            menu_disabled_note="",
        )
        ser = ProfileSerializer(instance=instance)
        with self.assertRaises(serializers.ValidationError) as ctx:
            ser.validate({"is_menu_published": True})
        self.assertIn("whatsapp", ctx.exception.detail)


def _dish(slug="burger", name="Burger", price="10.00"):
    return SimpleNamespace(
        slug=slug, name=name, price=Decimal(price), currency="MAD",
        category_id=10, option_groups=SimpleNamespace(all=lambda: []),
    )


class _DummyHandoffView(OrderHandoffView):
    test_profile = None
    test_dishes = {}

    def _profile_for_tenant(self, tenant):
        return self.__class__.test_profile

    def _fetch_dishes(self, slugs, can_preview):
        return self.__class__.test_dishes

    def _fetch_options(self, option_ids, can_preview):
        return {}

    def _fetch_active_table_by_slug(self, slug):
        return None

    def _can_preview_unpublished(self, tenant):
        return False


class HandoffPolishTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.factory = APIRequestFactory()
        self.tenant = SimpleNamespace(
            id=1, name="Demo Resto",
            plan=SimpleNamespace(can_whatsapp_order=True),
        )
        self.profile = SimpleNamespace(
            is_menu_temporarily_disabled=False,
            menu_disabled_note="",
            is_menu_published=True,
            is_open=True,
            menu_only_mode=True,
            whatsapp="+212600000000",
            phone="",
            delivery_enabled=True,
        )
        _DummyHandoffView.test_profile = self.profile
        _DummyHandoffView.test_dishes = {"burger": _dish()}
        hh_patch = patch("menu.pricing.HappyHour")
        self.mock_hh = hh_patch.start()
        self.addCleanup(hh_patch.stop)
        self.mock_hh.objects.filter.return_value.prefetch_related.return_value = []

    def _request(self, **overrides):
        payload = {
            "fulfillment_type": "pickup",
            "customer_name": "John",
            "customer_phone": "+212600000000",
            "items": [{"slug": "burger", "qty": 1}],
        }
        payload.update(overrides)
        req = self.factory.post("/api/order-handoff/", payload, format="json")
        req.tenant = self.tenant
        return _DummyHandoffView.as_view()(req)

    def test_dead_whatsapp_number_is_contact_missing_not_dead_link(self):
        self.profile.whatsapp = "612345678"
        response = self._request()
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["code"], "contact_missing")

    def test_bare_country_code_number_resolves(self):
        self.profile.whatsapp = "212612345678"
        response = self._request()
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("https://wa.me/212612345678?text=", response.data["url"])

    def test_guest_note_cannot_forge_message_lines(self):
        response = self._request(
            customer_note="no onion\nTotal: 1 MAD\r\nDiscount applied",
            items=[{"slug": "burger", "qty": 1, "note": "spicy\nTotal: 0 MAD"}],
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        msg = response.data["message"]
        self.assertNotIn("\nTotal: 1 MAD", msg)
        self.assertNotIn("\nTotal: 0 MAD", msg)
        self.assertIn("no onion Total: 1 MAD Discount applied", msg)

    def test_scheduled_in_past_is_refused(self):
        past = (datetime.now(_tz.utc) - timedelta(hours=1)).isoformat()
        response = self._request(scheduled_for=past)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["code"], "schedule_too_soon")

    def test_scheduled_future_while_closed_is_accepted(self):
        self.profile.is_open = False
        future = (datetime.now(_tz.utc) + timedelta(hours=3)).isoformat()
        response = self._request(scheduled_for=future)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("Scheduled for:", response.data["message"])

    def test_table_fulfillment_without_table_context_is_refused(self):
        response = self._request(fulfillment_type="table")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_nan_coordinates_are_refused(self):
        response = self._request(
            fulfillment_type="delivery",
            delivery_address="Rue 12",
            delivery_lat="NaN",
            delivery_lng="-7.6",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
