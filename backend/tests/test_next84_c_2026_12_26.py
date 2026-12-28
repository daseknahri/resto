"""Kepoli next84 Track C: stored profile coordinate range belt.

Fresh (next83 C residual): user-side marketplace coordinates are
plain + in-range only and a stored zero coordinate now sorts, but
stored profile coordinates outside lat [-90, 90] / lng [-180, 180]
(or inf/nan drift) still distance-sorted -- a profile stored at
999 degrees minted a bogus distance_km and sorted by it, and an
infinite stored coordinate crashed the haversine. Stored
coordinates count only when finite and in range now; boundaries
and zero still sort, missing still reads as no distance.
Wallet OFF.
"""
import math
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.test import SimpleTestCase, override_settings
from rest_framework import status
from rest_framework.test import APIRequestFactory

from accounts.views import MarketplaceView


def _anon():
    u = MagicMock()
    u.is_authenticated = False
    return u


def _profile(lat, lng):
    tenant = SimpleNamespace(id=1, slug="demo", name="Demo")
    return SimpleNamespace(
        tenant=tenant, city="Tangier", cuisine_type="", tags=[],
        rating_avg=None, rating_count=0, marketplace_promos=None,
        lat=lat, lng=lng, tagline="", logo_url="",
        business_type="restaurant", address="", delivery_enabled=True,
        delivery_fee=None, delivery_base_fee=None,
        delivery_per_km=None, delivery_free_over=None,
        delivery_minimum_order=None, price_tier=1,
        business_hours_schedule={}, is_open=True,
        is_menu_temporarily_disabled=False, timezone="",
        closure_dates=[], default_prep_minutes=None)


@override_settings(CACHES={"default": {
    "BACKEND": "django.core.cache.backends.dummy.DummyCache"}})
class Next84CTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.factory = APIRequestFactory()
        self.view = MarketplaceView.as_view()

    def _distance(self, plat, plng):
        with patch("tenancy.models.Profile") as mock_p:
            qs = MagicMock()
            mock_p.objects.filter.return_value \
                .select_related.return_value \
                .order_by.return_value = qs
            qs.filter.return_value = qs
            profile = _profile(plat, plng)
            qs.__getitem__ = lambda s, k: [profile]
            optin_m = MagicMock()
            optin_m.objects.values.return_value = []
            fs_m = MagicMock()
            fs_m.objects.filter.return_value = []
            req = self.factory.get(
                "/api/marketplace/", {"lat": "35.7", "lng": "-5.8"})
            req.user = _anon()
            with patch("accounts.models.PlatformFlashSaleOptIn",
                       optin_m), \
                    patch("accounts.models.PlatformFlashSale", fs_m):
                resp = self.view(req)
            self.assertEqual(resp.status_code, status.HTTP_200_OK)
            rows = resp.data["restaurants"]
            self.assertEqual(len(rows), 1, resp.data)
            return rows[0]["distance_km"]

    def test_out_of_range_stored_coords_no_distance(self):
        for plat, plng in ((999, -5.8), (90.1, 0), (-90.1, 0),
                           (35.7, 181), (35.7, -180.1),
                           (math.inf, 0), (35.7, -math.inf),
                           (math.nan, 0), (35.7, math.nan)):
            with self.subTest(lat=repr(plat), lng=repr(plng)):
                self.assertIsNone(self._distance(plat, plng))

    def test_boundary_and_zero_stored_coords_still_sort(self):
        for plat, plng in ((90, 180), (-90, -180), (0, 0),
                           (35.7, -5.8)):
            with self.subTest(lat=repr(plat), lng=repr(plng)):
                self.assertIsNotNone(self._distance(plat, plng))

    def test_missing_stored_coords_still_no_distance(self):
        for plat, plng in ((None, -5.8), (35.7, None)):
            with self.subTest(lat=repr(plat), lng=repr(plng)):
                self.assertIsNone(self._distance(plat, plng))
