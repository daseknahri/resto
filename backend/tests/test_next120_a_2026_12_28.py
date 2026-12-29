"""Kepoli next120 Track A: billing/signup/settings-import.

Recorded lead (next119 A residual) verified on base: sales
C1-control lanes were never judged -- the tenant-header
name/plan_name, the ?q=/?source= search belts, the
delivery-zone text, the signup names and the lead
name/source/phone serializer lanes all judged C0/DEL only,
so a C1 control (\\x80-\\x9f) stored verbatim / searched
verbatim while every sibling belt (image_url next117,
cash text next119) refuses DEL/C1 like C0. C1 controls now
refuse at those doors; exact non-ASCII text and the strip
house shapes keep their pinned lanes. Wallet OFF.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from django.test import TransactionTestCase


def _noop_ctx(*a, **k):
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=None)
    cm.__exit__ = MagicMock(return_value=False)
    return cm


class Next120ATenantHeaderC1Tests(TransactionTestCase):
    def _import(self, payload):
        from sales.views import _apply_tenant_settings_import

        patches = {}
        for name in ("Category", "ComboComponent", "Dish",
                     "DishOption", "TableLink", "SuperCategory"):
            patcher = patch(f"sales.views.{name}")
            patches[name] = patcher.start()
            self.addCleanup(patcher.stop)
        patches["SuperCategory"].objects.all.return_value = []
        tenant = SimpleNamespace(id=7, slug="demo", schema_name="demo")
        with patch("sales.views.transaction"), \
                patch("sales.views.schema_context", _noop_ctx), \
                patch("sales.views.get_or_create_default_super_category",
                      return_value=SimpleNamespace(id=1, slug="menu")):
            try:
                summary = _apply_tenant_settings_import(
                    tenant=tenant, payload=payload)
                error = None
            except ValueError as exc:
                summary, error = None, exc
        return summary, error

    def test_c1_header_text_refused_before_wipe(self):
        for block in ({"name": "Chez\x80Karim"},
                      {"name": "Chez\x9fKarim"},
                      {"name": "Chez\x85Karim"},
                      {"plan_name": "Pro\x80Plan"},
                      {"plan_name": "Pro\x9fPlan"}):
            with self.subTest(block=repr(block)):
                _summary, error = self._import(
                    {"tenant": block, "categories": []})
                self.assertIsNotNone(error)
                self.assertIn("tenant.", str(error))

    def test_sound_header_text_still_imports(self):
        for block in ({"name": "Chez Karim"},
                      {"name": "مطعم الأطلس"},
                      {"plan_name": "Pro Plan"},
                      {"name": "Chez Karim", "plan_code": "pro",
                       "plan_name": "Pro", "slug": "chez-karim",
                       "schema_name": "chez_karim",
                       "lifecycle_status": "active",
                       "domains": ["chez.example.com"]}):
            with self.subTest(block=repr(block)):
                _summary, error = self._import(
                    {"tenant": block, "categories": []})
                self.assertIsNone(error)


class Next120ASearchBeltC1Tests(TransactionTestCase):
    def test_c1_search_refused(self):
        from sales.views import _search_belt

        for q in ("chez\x80karim", "chez\x9fkarim", "chez\x85karim"):
            with self.subTest(q=repr(q)):
                resp = _search_belt(SimpleNamespace(
                    query_params={"q": q}))
                self.assertIsNotNone(resp)
                self.assertEqual(resp.status_code, 400)

    def test_sound_search_passes(self):
        from sales.views import _search_belt

        for q in ("chez karim", "مطعم", "", None):
            with self.subTest(q=repr(q)):
                params = {} if q is None else {"q": q}
                self.assertIsNone(_search_belt(
                    SimpleNamespace(query_params=params)))

    def test_c1_audit_search_refused(self):
        from sales.views import AdminAuditLogViewSet

        resp = AdminAuditLogViewSet().list(SimpleNamespace(
            query_params={"q": "chez\x80karim"}))
        self.assertEqual(resp.status_code, 400)

    def test_c1_lead_source_refused(self):
        from rest_framework.exceptions import ValidationError

        from sales.views import LeadViewSet

        view = LeadViewSet()
        view.action = "list"
        view.request = SimpleNamespace(
            query_params={"source": "walk\x80in"})
        with self.assertRaises(ValidationError):
            view.get_queryset()


class Next120ALeadSerializerC1Tests(TransactionTestCase):
    def test_c1_lead_fields_refused(self):
        from rest_framework import serializers

        from sales.serializers import LeadSerializer

        ser = LeadSerializer()
        for field in ("validate_name", "validate_source",
                      "validate_phone"):
            for bad in ("a\x80b", "a\x9fb", "a\x85b"):
                with self.subTest(field=field, bad=repr(bad)):
                    with self.assertRaises(
                            serializers.ValidationError):
                        getattr(ser, field)(bad)

    def test_sound_lead_fields_pass(self):
        from sales.serializers import LeadSerializer

        ser = LeadSerializer()
        self.assertEqual(ser.validate_name("مطعم الأطلس"),
                         "مطعم الأطلس")
        self.assertEqual(ser.validate_source("walk-in"), "walk-in")
        self.assertEqual(ser.validate_phone("+212612345678"),
                         "+212612345678")


def _signup_payload(**over):
    payload = {
        "restaurant_name": "Chez Test", "owner_name": "Owner",
        "email": "not-an-email", "phone": "0612345678",
        "password": "Str0ng!Passw0rd", "plan_code": "basic",
    }
    payload.update(over)
    return payload


class Next120ASignupNameC1Tests(TransactionTestCase):
    def _signup(self, data):
        from sales.billing_views import PublicSignupView

        with patch("sales.billing_views._verify_captcha",
                   return_value=True):
            return PublicSignupView().post(
                SimpleNamespace(data=data, META={}))

    def test_c1_signup_names_refused(self):
        for over, field in (
                ({"restaurant_name": "Chez\x80Karim"},
                 "restaurant_name"),
                ({"restaurant_name": "Chez\x9fKarim"},
                 "restaurant_name"),
                ({"owner_name": "Own\x80er"}, "owner_name"),
                ({"owner_name": "Own\x85er"}, "owner_name")):
            with self.subTest(over=repr(over)):
                resp = self._signup(_signup_payload(**over))
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertIn(
                    field, resp.data.get("errors", {}))

    def test_sound_signup_names_pass_name_gate(self):
        for over in ({"restaurant_name": "Chez Karim"},
                     {"restaurant_name": "مطعم الأطلس"},
                     {"owner_name": " Owner "}):
            with self.subTest(over=over):
                resp = self._signup(_signup_payload(**over))
                self.assertEqual(resp.status_code, 400, resp.data)
                errors = resp.data.get("errors", {})
                self.assertIn("email", errors)
                self.assertNotIn("restaurant_name", errors)
                self.assertNotIn("owner_name", errors)


class Next120ADeliveryZoneC1Tests(TransactionTestCase):
    def _patch(self, data):
        from sales.views import AdminTenantDeliveryView

        profile = SimpleNamespace(
            delivery_enabled=True,
            platform_delivery_enabled=False,
            delivery_fee=Decimal("0.00"),
            delivery_base_fee=Decimal("0.00"),
            delivery_per_km=Decimal("0.00"),
            delivery_free_over=Decimal("0.00"),
            delivery_minimum_order=Decimal("0.00"),
            delivery_radius_km=None,
            delivery_zone_description="",
            delivery_commission_pct=Decimal("0.00"),
            marketplace_commission_pct=None,
            save=Mock(),
        )
        tenant = SimpleNamespace(
            id=1, pk=1, slug="demo", name="Demo",
            schema_name="demo")
        req = SimpleNamespace(
            data=data, user=SimpleNamespace(id=1))
        with patch("tenancy.models.Profile") as prof_model, patch(
                "sales.views.schema_context",
                lambda *a, **k: _noop_ctx()), patch(
                "sales.views.get_object_or_404",
                return_value=tenant), patch(
                "sales.views.log_admin_action"):
            prof_model.objects.filter.return_value.first \
                .return_value = profile
            resp = AdminTenantDeliveryView().patch(
                req, tenant_id=1)
        return resp, profile

    def test_c1_zone_refused(self):
        for zone in ("Medina\x80only", "Medina\x9fonly",
                     "Medina\x85only"):
            with self.subTest(zone=repr(zone)):
                resp, profile = self._patch(
                    {"delivery_zone_description": zone})
                self.assertEqual(resp.status_code, 400, resp.data)
                profile.save.assert_not_called()

    def test_plain_zone_proceeds(self):
        for zone in ("Medina only", "المدينة القديمة", "", None):
            with self.subTest(zone=repr(zone)):
                resp, _profile = self._patch(
                    {"delivery_zone_description": zone})
                self.assertEqual(resp.status_code, 200, resp.data)
