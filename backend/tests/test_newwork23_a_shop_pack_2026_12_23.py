"""Newwork23 Track A proof: other-business Phase 1 shop pack (23 Dec 2026).

Failing-test-first for the audited gaps (other-business-code-audit):
- no generic ``other`` business type (any catalogue business must squeeze
  into retail, unknown types fail OPEN to the full restaurant set);
- signup silently coerces an unknown business_type to restaurant, so a
  shop can start life with tables/reservations/kitchen live;
- applying a starter template silently overwrites business_type
  (wrong template flips capabilities with no explicit confirmation).

Pure unit tests (SimpleTestCase + mocks, no DB rows).
"""
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory

CAP_KEYS = ("tables", "dine_in", "waiter", "kitchen", "reservations")


@contextmanager
def _noop_atomic(*args, **kwargs):
    yield


class OtherBusinessTypeTests(SimpleTestCase):
    def test_other_is_a_business_type_choice(self):
        from tenancy.models import Profile

        self.assertIn("other", {c for c, _ in Profile.BusinessType.choices})
        self.assertEqual(Profile.BusinessType.OTHER, "other")

    def test_other_gets_shop_capabilities(self):
        from tenancy.models import Profile

        caps = Profile(business_type="other").capabilities
        self.assertFalse(any(caps[k] for k in CAP_KEYS))

    def test_unknown_type_fails_closed_not_restaurant(self):
        # A typo / future type must never silently gain tables, dine-in,
        # waiter, kitchen and reservations (the audited fail-open).
        from tenancy.models import Profile

        caps = Profile(business_type="clothing").capabilities
        self.assertFalse(any(caps[k] for k in CAP_KEYS))

    def test_blank_type_keeps_legacy_restaurant_set(self):
        # Blank = pre-business_type legacy row; never downgrade it.
        from tenancy.models import Profile

        for blank in ("", None):
            caps = Profile(business_type=blank).capabilities
            self.assertTrue(all(caps[k] for k in CAP_KEYS), blank)

    def test_restaurant_and_bakery_capabilities_unchanged(self):
        from tenancy.models import Profile

        self.assertTrue(all(Profile(business_type="restaurant").capabilities[k] for k in CAP_KEYS))
        bakery = Profile(business_type="bakery").capabilities
        self.assertTrue(bakery["kitchen"])
        self.assertFalse(bakery["reservations"])

    def test_other_maps_to_shops_vertical(self):
        from accounts.verticals import SHOPS, vertical_for_business_type

        self.assertEqual(vertical_for_business_type("other"), SHOPS)

    def test_unknown_type_maps_to_shops_not_food(self):
        from accounts.verticals import SHOPS, vertical_for_business_type

        self.assertEqual(vertical_for_business_type("clothing"), SHOPS)

    def test_blank_type_maps_to_food_legacy(self):
        from accounts.verticals import FOOD, vertical_for_business_type

        self.assertEqual(vertical_for_business_type(""), FOOD)
        self.assertEqual(vertical_for_business_type(None), FOOD)
        self.assertEqual(vertical_for_business_type("restaurant"), FOOD)
        self.assertEqual(vertical_for_business_type("cafe"), FOOD)


class SignupBusinessTypeTests(SimpleTestCase):
    """Unknown signup business_type is a field error, never a silent
    restaurant. A second invalid field keeps the request in validation
    so no provisioning is attempted either way."""

    def _post(self, business_type):
        from sales.billing_views import PublicSignupView

        factory = APIRequestFactory()
        req = factory.post(
            "/api/public/signup/",
            {
                "restaurant_name": "Magic Stic",
                "owner_name": "Owner",
                "email": "not-an-email",
                "phone": "0612345678",
                "password": "Str0ngPass!23",
                "plan_code": "basic",
                "business_type": business_type,
            },
            format="json",
        )
        return PublicSignupView.as_view()(req)

    def test_unknown_business_type_is_a_field_error(self):
        resp = self._post("clothing")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("business_type", resp.data.get("errors", {}))

    def test_other_business_type_is_accepted_by_validation(self):
        resp = self._post("other")
        self.assertEqual(resp.status_code, 400)  # email still invalid
        self.assertNotIn("business_type", resp.data.get("errors", {}))

    def test_known_shop_type_is_accepted_by_validation(self):
        resp = self._post("retail")
        self.assertNotIn("business_type", resp.data.get("errors", {}))


class TemplateBusinessTypeGuardTests(SimpleTestCase):
    def _post(self, body, current_type):
        from accounts.models import User
        from menu.views import ApplyTemplateView

        user = MagicMock(spec=User)
        user.is_authenticated = True
        user.is_superuser = False
        user.is_staff = False
        user.is_platform_admin = False
        user.role = User.Roles.TENANT_OWNER
        user.tenant_id = 1
        user.Roles = User.Roles
        prof = MagicMock()
        prof.business_type = current_type
        factory = APIRequestFactory()
        req = factory.post("/api/owner/apply-template/", body, format="json")
        req.user = user
        req.tenant = SimpleNamespace(id=1, schema_name="tenant1", slug="t1")
        with patch("django.db.transaction.atomic", _noop_atomic), patch(
            "menu.views.Profile"
        ) as mock_profile:
            mock_profile.objects.filter.return_value.first.return_value = prof
            resp = ApplyTemplateView.as_view()(req)
        return resp, prof

    def test_type_changing_template_without_confirm_is_refused(self):
        resp, prof = self._post(
            {"template": "cafe", "with_sample_content": False}, "retail"
        )
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(
            resp.data.get("code"), "business_type_change_requires_confirm"
        )
        self.assertEqual(resp.data.get("current_business_type"), "retail")
        self.assertEqual(resp.data.get("template_business_type"), "cafe")
        # Nothing mutated.
        self.assertEqual(prof.business_type, "retail")
        prof.save.assert_not_called()

    def test_type_changing_template_with_confirm_applies(self):
        resp, prof = self._post(
            {
                "template": "cafe",
                "with_sample_content": False,
                "confirm_business_type_change": True,
            },
            "retail",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(prof.business_type, "cafe")

    def test_same_type_template_needs_no_confirm(self):
        resp, prof = self._post(
            {"template": "retail", "with_sample_content": False}, "retail"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(prof.business_type, "retail")

    def test_other_tenant_applying_shop_template_needs_confirm(self):
        # 'other' is a real chosen type: a retail template must not
        # silently reclassify it either.
        resp, prof = self._post(
            {"template": "retail", "with_sample_content": False}, "other"
        )
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(prof.business_type, "other")


class MarketplaceOtherFilterTests(SimpleTestCase):
    def test_other_is_a_known_marketplace_filter_type(self):
        # ?business_type=other must filter, not be dropped as unknown
        # (which would return the unfiltered listing).
        from accounts.views import _KNOWN_BUSINESS_TYPES

        self.assertIn("other", _KNOWN_BUSINESS_TYPES)
