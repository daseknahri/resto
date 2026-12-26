"""Kepoli next79 Track C: marketplace price_tier plain-text belt.

Fresh (next78 C residual): MarketplaceView parsed ?price_tier=
with raw int(), so respelled text ("+2", "02", Arabic-Indic /
fullwidth digits) filtered to a tier never typed in plain form,
and _public_list_cache_key canonicalised the same spellings via
int() into the plain "2" cache lane. Only the exact plain tier
text "1"/"2"/"3" (the model choices) filters now, in both the
view and the cache key; anything else reads as no tier filter,
like other garbage marketplace params. Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.http import QueryDict
from django.test import SimpleTestCase, override_settings
from rest_framework import status
from rest_framework.test import APIRequestFactory

from accounts.views import MarketplaceView, _public_list_cache_key

RESPELLED = ("+2", "02", "٢", "２", "2_0", "0", "4", "-1", "x")


def _anon():
    u = MagicMock()
    u.is_authenticated = False
    return u


@override_settings(CACHES={"default": {
    "BACKEND": "django.core.cache.backends.dummy.DummyCache"}})
class Next79CTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.factory = APIRequestFactory()
        self.view = MarketplaceView.as_view()

    def _tier_filter_calls(self, raw):
        with patch("tenancy.models.Profile") as mock_p:
            qs = MagicMock()
            mock_p.objects.filter.return_value \
                .select_related.return_value \
                .order_by.return_value = qs
            qs.filter.return_value = qs
            qs.__getitem__ = lambda s, k: []
            optin_m = MagicMock()
            optin_m.objects.values.return_value = []
            fs_m = MagicMock()
            fs_m.objects.filter.return_value = []
            req = self.factory.get(
                "/api/marketplace/", {"price_tier": raw})
            req.user = _anon()
            with patch("accounts.models.PlatformFlashSaleOptIn",
                       optin_m), \
                    patch("accounts.models.PlatformFlashSale", fs_m):
                resp = self.view(req)
            self.assertEqual(resp.status_code, status.HTTP_200_OK)
            return [c.kwargs["price_tier"]
                    for c in qs.filter.call_args_list
                    if "price_tier" in c.kwargs]

    def test_respelled_price_tier_never_filters(self):
        for raw in RESPELLED:
            with self.subTest(price_tier=repr(raw)):
                self.assertEqual(self._tier_filter_calls(raw), [])

    def test_plain_price_tier_still_filters(self):
        for raw, expected in (("1", 1), ("2", 2), ("3", 3),
                              (" 2 ", 2)):
            with self.subTest(price_tier=repr(raw)):
                self.assertEqual(
                    self._tier_filter_calls(raw), [expected])

    def test_cache_key_respelled_reads_as_no_filter(self):
        def key(raw):
            req = SimpleNamespace(
                query_params=QueryDict(f"price_tier={raw}"))
            return _public_list_cache_key("marketplace", req)

        plain = key("2")
        none = _public_list_cache_key(
            "marketplace",
            SimpleNamespace(query_params=QueryDict("")))
        self.assertNotEqual(plain, none)
        for raw in ("%2B2", "02", "%D9%A2", "4", "x"):
            with self.subTest(price_tier=raw):
                self.assertEqual(key(raw), none)
