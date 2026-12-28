"""Kepoli next85 Track C: haversine + profile coordinate belts.

Fresh (next84 C residual): the marketplace stored-coordinate read
belt ranges finite values, but (1) the shared _haversine_km still
assumed float inputs -- Decimal coords crashed it, bool coords
float-coerced to 1.0/0.0, out-of-range/inf/nan minted or crashed
distance at every driver/job call site; (2) a stored boolean
profile coordinate still sorted in the marketplace; (3) the
profile lat/lng write door had no range/plain validation, so 999
degrees (or a respelled/bool coordinate) stored cleanly. The
haversine refuses unusable coordinates loud (callers already
try/except to no-distance/soft-pass), stored bool reads as no
distance, and profile writes are plain finite in-range or null.
Wallet OFF.
"""
import math
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.test import SimpleTestCase, override_settings
from rest_framework import status
from rest_framework.test import APIRequestFactory

from accounts.views import MarketplaceView, _haversine_km
from tenancy.serializers import ProfileSerializer


class Next85CHaversineTests(SimpleTestCase):
    def test_unusable_coords_refused(self):
        bad = (
            (True, 0, 35.7, -5.8), (35.7, False, 35.7, -5.8),
            (999, 0, 35.7, -5.8), (35.7, 181, 35.7, -5.8),
            (-90.1, 0, 0, 0), (0, -180.1, 0, 0),
            (math.inf, 0, 0, 0), (0, math.nan, 0, 0),
            (None, 0, 0, 0), ("1e1", 0, 0, 0), ("1_0", 0, 0, 0),
            ("abc", 0, 0, 0), ([35.7], 0, 0, 0),
        )
        for coords in bad:
            with self.subTest(coords=repr(coords)):
                with self.assertRaises(ValueError):
                    _haversine_km(*coords)

    def test_plain_coords_still_measure(self):
        self.assertEqual(_haversine_km(35.7, -5.8, 35.7, -5.8), 0.0)
        # Decimal stored coords measure instead of crashing.
        dist = _haversine_km(
            Decimal("35.7"), Decimal("-5.8"), 35.8, -5.8)
        self.assertTrue(10.0 < dist < 12.0, dist)
        # Plain text and boundaries still measure.
        self.assertGreater(_haversine_km("90", "180", -90, -180), 0)
        self.assertEqual(_haversine_km(0, 0, 0, 0), 0.0)


class Next85CProfileWriteTests(SimpleTestCase):
    def test_lat_lng_refuse_unusable(self):
        bad = (
            ("lat", 999), ("lat", 90.1), ("lat", -90.1),
            ("lng", 181), ("lng", -180.1),
            ("lat", True), ("lng", False),
            ("lat", "1e1"), ("lng", "1_0"), ("lat", "abc"),
            ("lat", math.inf), ("lng", math.nan),
            ("lat", [35.7]),
        )
        for field, value in bad:
            with self.subTest(field=field, value=repr(value)):
                s = ProfileSerializer(
                    data={field: value}, partial=True)
                self.assertFalse(s.is_valid())
                self.assertIn(field, s.errors)

    def test_lat_lng_plain_still_pass(self):
        for field, value in (("lat", 35.7), ("lng", -5.8),
                             ("lat", 90), ("lng", 180),
                             ("lat", -90), ("lng", -180),
                             ("lat", 0), ("lng", "0"),
                             ("lat", "35.7"), ("lat", None),
                             ("lng", None)):
            with self.subTest(field=field, value=repr(value)):
                s = ProfileSerializer(
                    data={field: value}, partial=True)
                self.assertTrue(s.is_valid(), s.errors)
        s = ProfileSerializer(data={}, partial=True)
        self.assertTrue(s.is_valid(), s.errors)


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
class Next85CMarketplaceBoolTests(SimpleTestCase):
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

    def test_stored_bool_coord_no_distance(self):
        for plat, plng in ((True, -5.8), (35.7, False),
                           (False, False)):
            with self.subTest(lat=repr(plat), lng=repr(plng)):
                self.assertIsNone(self._distance(plat, plng))

    def test_real_stored_coord_still_sorts(self):
        self.assertIsNotNone(self._distance(35.7, -5.8))
        self.assertIsNotNone(self._distance(0, 0))
