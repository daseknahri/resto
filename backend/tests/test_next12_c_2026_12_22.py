"""Kepoli next12 Track C: legacy rating window + strict profile prefs.

Carried (rating legacy delivered_at=None): pre-stamp DELIVERED jobs
never closed the 14-day rating window and never blind-revealed --
delivered_at=None skipped both checks forever. Fall back to
created_at (every real row has one), like driver-history addresses.
Fresh: customer profile / service-profile PATCH .strip()-crashed on
non-string name/locale/driver_locale/email/birthday/vertical (500),
bool()-coerced notify prefs ("false" opted the customer back IN),
and int()-truncated default_address_id (1.9/True -> address 1).
Validate everything before any save/create.
"""
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate


class LegacyRatingWindowTests(SimpleTestCase):
    def _post(self, job):
        from accounts.models import Customer
        from accounts.views import DeliveryRatingView

        req = APIRequestFactory().post(
            "/api/marketplace/track/ORD-1/rate/?restaurant=myrestaurant",
            {"role": "driver", "score": 4}, format="json")
        force_authenticate(req, user=Customer(id=7))
        req.session = {}
        tenant_obj = SimpleNamespace(id=1, slug="myrestaurant",
                                     schema_name="resto")
        with patch("tenancy.models.Tenant") as tenant_m, \
                patch("accounts.models.DeliveryJob") as dj_m:
            tenant_m.objects.get.return_value = tenant_obj
            dj_m.objects.get.return_value = job
            dj_m.objects.filter.return_value.update.return_value = 1
            return DeliveryRatingView.as_view()(req, order_number="ORD-1")

    def _job(self, **over):
        base = dict(
            pk=1, id=1, tenant_id=1, order_number="ORD-1",
            driver=SimpleNamespace(id=7), delivered_at=None,
            created_at=timezone.now() - timedelta(days=20),
            customer_driver_rating=None, driver_customer_rating=None,
            restaurant_driver_rating=None)
        base.update(over)
        return SimpleNamespace(**base)

    def test_legacy_no_delivered_at_window_closes_from_created(self):
        resp = self._post(self._job())
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.data["code"], "rating_window_closed")

    def test_legacy_recent_created_still_ratable(self):
        resp = self._post(self._job(
            created_at=timezone.now() - timedelta(days=2)))
        self.assertEqual(resp.status_code, 200)

    def test_blind_reveal_legacy_from_created(self):
        from accounts.views import _blind_ratings

        job = self._job(
            customer_driver_rating=1, customer_driver_note="slow",
            driver_customer_rating=None, driver_customer_note="",
            restaurant_driver_rating=None, restaurant_driver_note="")
        out = _blind_ratings(job, "driver")
        self.assertEqual(out["customer_driver_rating"], 1)
        self.assertEqual(out["customer_driver_note"], "")


class ProfilePrefsStrictTests(SimpleTestCase):
    def _customer(self):
        from accounts.models import Customer

        cust = Customer(
            id=7, name="Old", locale="fr", driver_locale="fr",
            email="old@example.ma", notify_order_updates=True,
            notify_review_prompts=True, notify_promotions=True)
        cust.save = MagicMock()
        return cust

    def _patch_profile(self, data, cust):
        from accounts.views import CustomerProfileUpdateView

        req = APIRequestFactory().patch(
            "/api/customer/profile/", data, format="json")
        force_authenticate(req, user=cust)
        return CustomerProfileUpdateView.as_view()(req)

    def test_non_string_fields_and_false_prefs_400_no_save(self):
        for data in (
            {"name": ["x"]}, {"locale": ["fr"]},
            {"driver_locale": ["ary"]}, {"email": ["a@b.ma"]},
            {"birthday": ["2000-01-01"]},
            {"notify_promotions": "false"},
            {"notify_order_updates": 0},
        ):
            with self.subTest(data=data):
                cust = self._customer()
                resp = self._patch_profile(data, cust)
                self.assertEqual(resp.status_code, 400)
                cust.save.assert_not_called()

    def test_service_profile_strict_before_create(self):
        from accounts.views import CustomerServiceProfilesView

        for data in (
            {"vertical": ["food"]},
            {"vertical": "food", "notify_updates": "false"},
            {"vertical": "food", "default_address_id": 1.9},
            {"vertical": "food", "default_address_id": True},
        ):
            with self.subTest(data=data):
                cust = self._customer()
                req = APIRequestFactory().patch(
                    "/api/customer/service-profiles/", data, format="json")
                force_authenticate(req, user=cust)
                with patch(
                        "accounts.models.CustomerServiceProfile") as prof_m:
                    resp = CustomerServiceProfilesView.as_view()(req)
                self.assertEqual(resp.status_code, 400)
                prof_m.get_or_create_for.assert_not_called()
