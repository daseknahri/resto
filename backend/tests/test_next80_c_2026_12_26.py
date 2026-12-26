"""Kepoli next80 Track C: marketplace min_rating plain-text belt.

Fresh (next79 C residual): MarketplaceView parsed ?min_rating=
with raw float(), so respelled text ("+4.5", "04.5", "4_5",
Arabic-Indic digits, "4.5e0", "inf", "nan") filtered on a rating
never typed in plain form, and _public_list_cache_key
canonicalised the same spellings via float() into the plain
cache lane. Only plain decimal text (digits, optional fraction)
filters now, in both the view and the cache key; anything else
reads as no rating filter, like other garbage marketplace
params. Plain forms keep canonicalising ("4.50" == "4.5" lane).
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

RESPELLED = ("+4.5", "04.5", "4_5", "٤.٥", "4.5e0", "inf",
             "-inf", "nan", ".5", "5.", "-1", "x")


def _anon():
    u = MagicMock()
    u.is_authenticated = False
    return u


@override_settings(CACHES={"default": {
    "BACKEND": "django.core.cache.backends.dummy.DummyCache"}})
class Next80CTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.factory = APIRequestFactory()
        self.view = MarketplaceView.as_view()

    def _rating_filter_calls(self, raw):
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
                "/api/marketplace/", {"min_rating": raw})
            req.user = _anon()
            with patch("accounts.models.PlatformFlashSaleOptIn",
                       optin_m), \
                    patch("accounts.models.PlatformFlashSale", fs_m):
                resp = self.view(req)
            self.assertEqual(resp.status_code, status.HTTP_200_OK)
            return [c.kwargs["rating_avg__gte"]
                    for c in qs.filter.call_args_list
                    if "rating_avg__gte" in c.kwargs]

    def test_respelled_min_rating_never_filters(self):
        for raw in RESPELLED:
            with self.subTest(min_rating=repr(raw)):
                self.assertEqual(self._rating_filter_calls(raw), [])

    def test_plain_min_rating_still_filters(self):
        for raw, expected in (("4", 4.0), ("4.0", 4.0),
                              ("4.5", 4.5), (" 4.5 ", 4.5),
                              ("0.5", 0.5)):
            with self.subTest(min_rating=repr(raw)):
                self.assertEqual(
                    self._rating_filter_calls(raw), [expected])

    def test_cache_key_respelled_reads_as_no_filter(self):
        def key(raw):
            req = SimpleNamespace(
                query_params=QueryDict(f"min_rating={raw}"))
            return _public_list_cache_key("marketplace", req)

        plain = key("4.5")
        self.assertEqual(key("4.50"), plain)
        none = _public_list_cache_key(
            "marketplace",
            SimpleNamespace(query_params=QueryDict("")))
        self.assertNotEqual(plain, none)
        for raw in ("%2B4.5", "04.5", "4_5", "inf", "nan", "x"):
            with self.subTest(min_rating=raw):
                self.assertEqual(key(raw), none)
