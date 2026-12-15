"""Gap hunt A 15 Dec 2026: menu-only + onboarding + i18n.

Template card-layout values that 400'd every wizard save, dead wa.me
links outside the handoff (activation), dead whatsapp shadowing a valid
phone at handoff, Darija locale 400ing the handoff, menu-only
reservation leads accepted into the void, menu-only auto-list.
Pure / dummy-view tests — no DB rows needed.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.core.cache import cache
from django.test import SimpleTestCase
from rest_framework import serializers, status
from rest_framework.test import APIRequestFactory

from menu.views import OrderHandoffView
from sales.messaging import send_activation_whatsapp
from tenancy.serializers import ProfileSerializer, _autolist_on_publish


class CardLayoutTests(SimpleTestCase):
    def test_legacy_template_layouts_normalise(self):
        ser = ProfileSerializer()
        self.assertEqual(ser.validate_menu_card_layout("grid"), "card")
        self.assertEqual(ser.validate_menu_card_layout("list"), "compact")
        self.assertEqual(ser.validate_menu_card_layout("row"), "row")
        self.assertEqual(ser.validate_menu_card_layout(""), "row")
        with self.assertRaises(serializers.ValidationError):
            ser.validate_menu_card_layout("banana")

    def test_legacy_layout_round_trips_through_serializer_field(self):
        # The whole-profile wizard save must not 400 on a stored grid/list.
        ser = ProfileSerializer(data={"menu_card_layout": "grid"}, partial=True)
        self.assertTrue(ser.is_valid(), ser.errors)
        self.assertEqual(ser.validated_data["menu_card_layout"], "card")


class AutolistTests(SimpleTestCase):
    def _args(self, **over):
        args = dict(
            is_published_now=True, was_published=False,
            owner_set_directory=False, already_listed=False,
            city="Tanger", lat=35.78, lng=-5.81,
        )
        args.update(over)
        return args

    def test_menu_only_never_auto_lists(self):
        self.assertFalse(_autolist_on_publish(**self._args(menu_only=True)))
        self.assertTrue(_autolist_on_publish(**self._args(menu_only=False)))


class ActivationWhatsappTests(SimpleTestCase):
    def _link(self, phone):
        return send_activation_whatsapp(
            phone, "https://x/owner", "https://x/signin",
            "https://x/activate?t=1", "https://x/owner/onboarding",
            "https://x/browse", "tok",
        )

    def test_national_and_plus_forms_resolve(self):
        self.assertIn("https://wa.me/212612345678?text=", self._link("0612345678"))
        self.assertIn("https://wa.me/212612345678?text=", self._link("+212612345678"))

    def test_dead_number_returns_empty_not_dead_link(self):
        self.assertEqual(self._link("612345678"), "")
        self.assertEqual(self._link("061234"), "")


def _dish():
    return SimpleNamespace(
        slug="burger", name="Burger", price=Decimal("10.00"), currency="MAD",
        category_id=10, option_groups=SimpleNamespace(all=lambda: []),
    )


class _DummyHandoffView(OrderHandoffView):
    test_profile = None

    def _profile_for_tenant(self, tenant):
        return self.__class__.test_profile

    def _fetch_dishes(self, slugs, can_preview):
        return {"burger": _dish()}

    def _fetch_options(self, option_ids, can_preview):
        return {}

    def _fetch_active_table_by_slug(self, slug):
        return None

    def _can_preview_unpublished(self, tenant):
        return False


class HandoffGapATests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.factory = APIRequestFactory()
        self.tenant = SimpleNamespace(
            id=1, name="Demo Resto",
            plan=SimpleNamespace(can_whatsapp_order=True),
        )
        self.profile = SimpleNamespace(
            is_menu_temporarily_disabled=False, menu_disabled_note="",
            is_menu_published=True, is_open=True, menu_only_mode=True,
            whatsapp="612345678",  # dead legacy typo
            phone="0612345678",  # valid fallback
            delivery_enabled=True, language="fr", timezone="Africa/Casablanca",
            delivery_minimum_order=Decimal("0"),
        )
        _DummyHandoffView.test_profile = self.profile
        hh_patch = patch("menu.pricing.HappyHour")
        self.mock_hh = hh_patch.start()
        self.addCleanup(hh_patch.stop)
        self.mock_hh.objects.filter.return_value.prefetch_related.return_value = []

    def _request(self, **overrides):
        payload = {
            "fulfillment_type": "pickup",
            "customer_name": "John",
            "items": [{"slug": "burger", "qty": 1}],
        }
        payload.update(overrides)
        req = self.factory.post("/api/order-handoff/", payload, format="json")
        req.tenant = self.tenant
        return _DummyHandoffView.as_view()(req)

    def test_dead_whatsapp_falls_back_to_valid_phone(self):
        response = self._request()
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("https://wa.me/212612345678?text=", response.data["url"])

    def test_darija_locale_accepted_arabic_message(self):
        response = self._request(locale="ary")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("مرحبا", response.data["message"])


class MenuOnlyReservationLeadTests(SimpleTestCase):
    def test_reservation_lead_refused_for_menu_only_tenant(self):
        from sales.views import LeadViewSet

        factory = APIRequestFactory()
        req = factory.post(
            "/api/leads/",
            {"name": "Guest", "phone": "0612345678", "source": "table_reservation"},
            format="json",
        )
        req.tenant = SimpleNamespace(id=1, schema_name="tenant1")
        with patch(
            "tenancy.menu_only.tenant_menu_only_mode", return_value=True
        ):
            response = LeadViewSet.as_view({"post": "create"})(req)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(response.data["code"], "reservations_unavailable")
