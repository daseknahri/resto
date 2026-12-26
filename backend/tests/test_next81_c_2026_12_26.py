"""Kepoli next81 Track C: marketplace lat/lng plain-decimal belt.

Fresh (next80 C residual): min_rating/price_tier only accept plain
text, but ?lat=&lng= were parsed with raw float() in
MarketplaceView and canonicalised via float() in
_public_list_cache_key -- respelled text ("+35.7", "035.7",
"35_7", Arabic-Indic digits, "3.57e1", "inf", "nan", ".5", "35.")
distance-sorted on coordinates never typed in plain form and
collapsed into the plain cache lane. Only plain decimal text
(optional leading "-", digits, optional fraction) sorts now, in
both the view and the cache key; anything else reads as no
coordinates, like other garbage marketplace params. Plain forms
still canonicalise ("35.70" == "35.7" lane). Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.http import QueryDict
from django.test import SimpleTestCase, override_settings
from rest_framework import status
from rest_framework.test import APIRequestFactory

from accounts.views import MarketplaceView, _public_list_cache_key

RESPELLED_PAIRS = (
    ("+35.7", "-5.8"),
    ("035.7", "-5.8"),
    ("35_7", "-5.8"),
    ("٣٥.٧", "-5.8"),
    ("3.57e1", "-5.8"),
    ("inf", "-5.8"),
    ("nan", "-5.8"),
    (".5", "-5.8"),
    ("35.", "-5.8"),
    ("35.7", "+-5.8"),
    ("35.7", "-05.8"),
    ("35.7", "-5.8e0"),
    ("35.7", "x"),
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
class Next81CTests(SimpleTestCase):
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

    def test_respelled_coords_never_distance_sort(self):
        for lat, lng in RESPELLED_PAIRS:
            with self.subTest(lat=lat, lng=lng):
                self.assertIsNone(self._distance(lat, lng))

    def test_plain_coords_still_distance_sort(self):
        for lat, lng in (("35.7", "-5.8"), ("35.70", "-5.80"),
                         (" 35.7 ", " -5.8 "), ("0.5", "-0.5"),
                         ("35", "-5")):
            with self.subTest(lat=lat, lng=lng):
                self.assertIsNotNone(self._distance(lat, lng))

    def test_cache_key_respelled_reads_as_no_coords(self):
        def key(qs):
            req = SimpleNamespace(query_params=QueryDict(qs))
            return _public_list_cache_key("marketplace", req)

        plain = key("lat=35.7&lng=-5.8")
        self.assertEqual(key("lat=35.70&lng=-5.80"), plain)
        none = key("")
        self.assertNotEqual(plain, none)
        for qs in ("lat=%2B35.7&lng=-5.8", "lat=035.7&lng=-5.8",
                   "lat=3.57e1&lng=-5.8", "lat=inf&lng=-5.8",
                   "lat=nan&lng=-5.8", "lat=35.7&lng=x",
                   "lat=35.7"):
            with self.subTest(qs=qs):
                self.assertEqual(key(qs), none)
