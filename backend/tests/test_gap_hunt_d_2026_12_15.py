"""Gap hunt D (15 Dec 2026): tenant isolation/security + performance fixes.

- Spoofable-IP throttles (place-order guest, analytics, public leads):
  rotating the client-supplied X-Forwarded-For prefix must not change
  the bucket; a different proxy-appended client IP must.
- Public cache keys canonicalized (junk params cannot bypass/fill;
  locale resolves ?lang= OR Accept-Language into bounded buckets).
- Referral lookup throttled.
- Deletion-request + waiter-call same-tenant guards (defense in depth).
- Owner driver list cash_at_cap on the normal max_active_jobs path.
- Owner waitlist bounded + truncated flag.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.conf import settings
from django.http import QueryDict
from django.test import SimpleTestCase
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import User


def _req(xff=None, remote="10.0.0.1", user=None, path="/"):
    factory = APIRequestFactory()
    extra = {"REMOTE_ADDR": remote}
    if xff:
        extra["HTTP_X_FORWARDED_FOR"] = xff
    req = factory.get(path, **extra)
    req.user = user or SimpleNamespace(is_authenticated=False)
    return req


class TrustedIpThrottleTests(SimpleTestCase):
    def test_place_order_guest_xff_rotation_same_bucket(self):
        from menu.throttles import PlaceOrderThrottle

        t = PlaceOrderThrottle()
        a = t.get_cache_key(_req("9.9.9.9, 203.0.113.9"), None)
        b = t.get_cache_key(_req("8.8.8.8, 203.0.113.9"), None)
        c = t.get_cache_key(_req("9.9.9.9, 203.0.113.10"), None)
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)

    def test_analytics_xff_rotation_same_bucket(self):
        from menu.throttles import AnalyticsEventThrottle

        t = AnalyticsEventThrottle()
        a = t.get_cache_key(_req("9.9.9.9, 203.0.113.9"), None)
        b = t.get_cache_key(_req("8.8.8.8, 203.0.113.9"), None)
        self.assertEqual(a, b)

    def test_public_lead_xff_rotation_same_bucket_auth_exempt(self):
        from sales.throttles import PublicLeadThrottle

        t = PublicLeadThrottle()
        a = t.get_cache_key(_req("9.9.9.9, 203.0.113.9"), None)
        b = t.get_cache_key(_req("8.8.8.8, 203.0.113.9"), None)
        self.assertEqual(a, b)
        authed = _req("9.9.9.9, 203.0.113.9",
                      user=SimpleNamespace(is_authenticated=True))
        self.assertIsNone(t.get_cache_key(authed, None))

    def test_referral_lookup_throttled(self):
        from accounts.throttles import ReferralLookupThrottle
        from accounts.views import ReferralCodeLookupView

        self.assertIn(ReferralLookupThrottle, ReferralCodeLookupView.throttle_classes)
        rates = settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]
        self.assertEqual(rates["referral_lookup"], "60/hour")


class PublicListCacheKeyTests(SimpleTestCase):
    def _key(self, qs):
        from accounts.views import _public_list_cache_key

        req = SimpleNamespace(query_params=QueryDict(qs))
        with patch("accounts.views.cache") as mock_cache:
            mock_cache.get.return_value = 3
            return _public_list_cache_key("marketplace", req)

    def test_junk_params_do_not_change_key(self):
        self.assertEqual(self._key("city=Paris"), self._key("city=Paris&x=1&y=zzz"))
        self.assertEqual(self._key(""), self._key("x=1"))

    def test_equivalent_params_share_key(self):
        self.assertEqual(self._key("city=Paris"), self._key("city=%20paris%20"))
        self.assertEqual(self._key("tags=b,a"), self._key("tags=a,b,a"))
        self.assertEqual(self._key("fulfillment=any"), self._key(""))
        self.assertEqual(
            self._key("business_type=cafe,unknown"), self._key("business_type=cafe")
        )
        self.assertEqual(self._key("min_rating=4.50"), self._key("min_rating=4.5"))

    def test_real_filters_change_key(self):
        self.assertNotEqual(self._key("city=Paris"), self._key("city=Lyon"))
        self.assertNotEqual(self._key("page=1"), self._key("page=2"))
        self.assertNotEqual(self._key("open=1"), self._key(""))
        self.assertNotEqual(
            self._key("lat=35.7&lng=-5.8"), self._key("lat=35.8&lng=-5.8")
        )


class LocaleBucketTests(SimpleTestCase):
    def _bucket(self, qs="", accept=None):
        from tenancy.cache_utils import resolved_locale_bucket

        headers = {"Accept-Language": accept} if accept else {}
        req = SimpleNamespace(
            query_params=QueryDict(qs), headers=headers, META={}
        )
        return resolved_locale_bucket(req)

    def test_lang_param_normalized_and_bounded(self):
        self.assertEqual(self._bucket("lang=fr-CA"), "fr")
        self.assertEqual(self._bucket("lang=ARY"), "ary")
        self.assertEqual(self._bucket("lang=junkjunk"), "")
        self.assertEqual(self._bucket("lang=de"), "")

    def test_header_fallback_and_lang_precedence(self):
        self.assertEqual(self._bucket("", "ar-MA,fr;q=0.8"), "ar")
        self.assertEqual(self._bucket("lang=fr", "ar"), "fr")
        self.assertEqual(self._bucket("", "de-DE,de;q=0.9"), "")
        self.assertEqual(self._bucket(), "")

    def test_meta_variants_cover_buckets(self):
        from tenancy.api import _META_CACHE_LOCALE_VARIANTS
        from tenancy.cache_utils import LOCALE_BUCKETS

        for loc in LOCALE_BUCKETS:
            self.assertIn(loc, _META_CACHE_LOCALE_VARIANTS)


class MenuListCacheKeyTests(SimpleTestCase):
    def _key(self, qs="", accept=None):
        from menu.views import CategoryViewSet

        vs = object.__new__(CategoryViewSet)
        headers = {"Accept-Language": accept} if accept else {}
        vs.request = SimpleNamespace(
            query_params=QueryDict(qs),
            headers=headers,
            META={},
            user=SimpleNamespace(is_authenticated=False),
            tenant=SimpleNamespace(id=1, slug="demo"),
        )
        with patch("menu.views.cache") as mock_cache:
            mock_cache.get.return_value = 1
            return vs._menu_list_cache_key()

    def test_junk_params_same_key(self):
        self.assertEqual(self._key("category=3"), self._key("category=3&x=9"))

    def test_locale_distinguishes_and_unifies(self):
        self.assertNotEqual(self._key("", "fr"), self._key("", "ar"))
        self.assertEqual(self._key("lang=fr"), self._key("", "fr-FR"))
        self.assertEqual(self._key("lang=junk"), self._key(""))

    def test_filter_changes_key(self):
        self.assertNotEqual(self._key("category=3"), self._key("category=4"))


class SameTenantGuardTests(SimpleTestCase):
    def test_deletion_request_foreign_owner_403(self):
        from tenancy.api import OwnerDeletionRequestView

        factory = APIRequestFactory()
        req = factory.post("/api/owner/deletion-request/", {}, format="json")
        req.user = SimpleNamespace(
            is_authenticated=True, is_tenant_owner=True, tenant_id=2
        )
        req.tenant = SimpleNamespace(id=1, pk=1)
        resp = OwnerDeletionRequestView().post(req)
        self.assertEqual(resp.status_code, 403)

    def test_waiter_list_foreign_staff_403(self):
        from menu.waiter_views import OwnerWaiterCallListView

        req = SimpleNamespace(
            tenant=SimpleNamespace(id=1),
            user=SimpleNamespace(
                is_authenticated=True, is_superuser=False,
                is_platform_admin=False, tenant_id=2, role="tenant_staff",
            ),
        )
        with patch("tenancy.capabilities.tenant_capability_enabled",
                   return_value=True):
            resp = OwnerWaiterCallListView().get(req)
        self.assertEqual(resp.status_code, 403)

    def test_waiter_ack_foreign_owner_403(self):
        from menu.waiter_views import OwnerWaiterCallAcknowledgeView

        req = SimpleNamespace(
            tenant=SimpleNamespace(id=1),
            user=SimpleNamespace(
                is_authenticated=True, is_superuser=False,
                is_platform_admin=False, tenant_id=2, role="tenant_owner",
            ),
        )
        with patch("menu.views._staff_clocked_in", return_value=True), \
                patch("tenancy.capabilities.tenant_capability_enabled",
                      return_value=True):
            resp = OwnerWaiterCallAcknowledgeView().post(req, 5)
        self.assertEqual(resp.status_code, 403)

    def test_same_tenant_staff_passes_guard(self):
        from menu.waiter_views import _same_tenant_staff

        req = SimpleNamespace(
            tenant=SimpleNamespace(id=1),
            user=SimpleNamespace(
                is_authenticated=True, is_superuser=False,
                is_platform_admin=False, tenant_id=1, role="tenant_staff",
            ),
        )
        self.assertTrue(_same_tenant_staff(req))


class OwnerDriverCashCapTests(SimpleTestCase):
    def test_cash_at_cap_on_normal_path(self):
        from menu.views import OwnerDriverListView

        driver = SimpleNamespace(
            id=7, name="Dina", driver_vehicle="moto",
            is_driver_online=True,
            driver_position_updated_at=timezone.now(),
        )
        qs = MagicMock()
        qs.filter.return_value = qs  # next3-C can_work_qs chain
        qs.exclude.return_value = qs
        qs.order_by.return_value = qs
        qs.count.return_value = 1
        qs.__getitem__.return_value = [driver]
        factory = APIRequestFactory()
        req = factory.get("/api/owner/drivers/")
        req.tenant = SimpleNamespace(id=1)
        force_authenticate(
            req, user=User(id=1, role=User.Roles.TENANT_OWNER, tenant_id=1)
        )
        with patch("accounts.models.Customer") as mock_customer, \
                patch("accounts.models.DeliveryJob") as mock_job, \
                patch("accounts.delivery_config.max_active_jobs",
                      return_value=2), \
                patch("accounts.cash_service.cash_held_map",
                      return_value={7: Decimal("600")}), \
                patch("accounts.cash_service.driver_cash_cap",
                      return_value=Decimal("500")):
            mock_customer.objects.all.return_value = qs
            mock_job.objects.filter.return_value.values.return_value \
                .annotate.return_value = []
            resp = OwnerDriverListView.as_view()(req)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data["drivers"][0]["cash_at_cap"])


class OwnerWaitlistCapTests(SimpleTestCase):
    def test_waitlist_capped_and_flagged(self):
        from menu.views import OwnerWaitlistView

        entries = [
            {"id": i, "booked_for": None, "party_size": 2, "name": "A",
             "phone": "", "email": "", "notes": "", "status": "pending",
             "notified_at": None, "created_at": None}
            for i in range(501)
        ]
        factory = APIRequestFactory()
        req = factory.get("/api/owner/waitlist/")
        req.tenant = SimpleNamespace(id=1)
        force_authenticate(
            req, user=User(id=1, role=User.Roles.TENANT_OWNER, tenant_id=1)
        )
        with patch("menu.views.WaitlistEntry") as mock_we:
            mock_we.objects.all.return_value.order_by.return_value \
                .values.return_value = entries
            resp = OwnerWaitlistView.as_view()(req)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["count"], 500)
        self.assertTrue(resp.data["truncated"])
