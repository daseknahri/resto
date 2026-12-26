"""Kepoli next82 Track C: marketplace lat/lng range belt.

Fresh (next81 C residual): only plain decimal text distance-sorts
now, but plain out-of-range text ("999", "90.1", lng "181") still
sorted and minted its own cache lane -- coordinates that cannot
exist on Earth (the _parse_coord sibling doors already refuse
out-of-range). Plain lat must be within [-90, 90] and lng within
[-180, 180] now, in both MarketplaceView and
_public_list_cache_key; anything else reads as no coordinates,
like other garbage marketplace params. Boundaries still sort.
Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.http import QueryDict
from django.test import SimpleTestCase, override_settings
from rest_framework import status
from rest_framework.test import APIRequestFactory

from accounts.views import MarketplaceView, _public_list_cache_key

OUT_OF_RANGE_PAIRS = (
    ("91", "-5.8"), ("90.1", "-5.8"), ("-90.1", "-5.8"),
    ("999", "999"), ("-999", "-5.8"),
    ("35.7", "181"), ("35.7", "180.1"), ("35.7", "-180.1"),
    ("35.7", "999"),
)


def _anon():
    u = MagicMock()
    u.is_authenticated = False
    return u


def _profile():
    tenant = SimpleNamespace(id=1, slug="demo", name="Demo")
    return SimpleNamespace(
        tenant=tenant, city="Tangier", cuisine_type="", tags=[],
        rating_avg=None, rating_count=0, marketplace_promos=None,
        lat=35.7, lng=-5.8, tagline="", logo_url="",
        business_type="restaurant", address="", delivery_enabled=True,
        delivery_fee=None, delivery_base_fee=None,
        delivery_per_km=None, delivery_free_over=None,
        delivery_minimum_order=None, price_tier=1,
        business_hours_schedule={}, is_open=True,
        is_menu_temporarily_disabled=False, timezone="",
        closure_dates=[], default_prep_minutes=None)


@override_settings(CACHES={"default": {
    "BACKEND": "django.core.cache.backends.dummy.DummyCache"}})
class Next82CTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.factory = APIRequestFactory()
        self.view = MarketplaceView.as_view()

    def _distance(self, lat, lng):
        with patch("tenancy.models.Profile") as mock_p:
            qs = MagicMock()
            mock_p.objects.filter.return_value \
                .select_related.return_value \
                .order_by.return_value = qs
            qs.filter.return_value = qs
            profile = _profile()
            qs.__getitem__ = lambda s, k: [profile]
            optin_m = MagicMock()
            optin_m.objects.values.return_value = []
            fs_m = MagicMock()
            fs_m.objects.filter.return_value = []
            req = self.factory.get(
                "/api/marketplace/", {"lat": lat, "lng": lng})
            req.user = _anon()
            with patch("accounts.models.PlatformFlashSaleOptIn",
                       optin_m), \
                    patch("accounts.models.PlatformFlashSale", fs_m):
                resp = self.view(req)
            self.assertEqual(resp.status_code, status.HTTP_200_OK)
            rows = resp.data["restaurants"]
            self.assertEqual(len(rows), 1, resp.data)
            return rows[0]["distance_km"]

    def test_out_of_range_coords_never_distance_sort(self):
        for lat, lng in OUT_OF_RANGE_PAIRS:
            with self.subTest(lat=lat, lng=lng):
                self.assertIsNone(self._distance(lat, lng))

    def test_in_range_and_boundary_coords_still_sort(self):
        for lat, lng in (("35.7", "-5.8"), ("90", "180"),
                         ("-90", "-180"), ("90.0", "180.0"),
                         ("0.5", "-0.5")):
            with self.subTest(lat=lat, lng=lng):
                self.assertIsNotNone(self._distance(lat, lng))

    def test_cache_key_out_of_range_reads_as_no_coords(self):
        def key(qs):
            req = SimpleNamespace(query_params=QueryDict(qs))
            return _public_list_cache_key("marketplace", req)

        plain = key("lat=35.7&lng=-5.8")
        boundary = key("lat=90&lng=180")
        none = key("")
        self.assertNotEqual(plain, none)
        self.assertNotEqual(boundary, none)
        for qs in ("lat=91&lng=-5.8", "lat=90.1&lng=-5.8",
                   "lat=-90.1&lng=-5.8", "lat=999&lng=999",
                   "lat=35.7&lng=181", "lat=35.7&lng=-180.1"):
            with self.subTest(qs=qs):
                self.assertEqual(key(qs), none)
