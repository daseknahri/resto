"""Heavy46 B money: respelled numeric read filters + heal amount.

Fresh vs heavy45-B / next66 a-c (settings-import _money, ride tip,
delivery_config money already swept in next66, not duplicated):

1. Admin wallet list ``min_balance`` (heavy45-B named residual)
   Decimal()-parsed respelled text (Arabic-Indic/fullwidth/
   underscore/exponent) onto a balance filter never typed in plain
   form, and NaN/Infinity/huge (1e999) reached the DB filter.
   Garbage already fell back to 0; respelled/non-finite/over-column
   now takes the same fallback. Plain text unchanged.
2. ``heal_invoice_amount`` (next66-A named residual) Decimal()-
   parsed respelled/exponent string amounts onto a healed invoice
   amount never typed in plain form. String money is plain decimal
   text only; JSON numbers unchanged (sub-cent/huge already refused).
3. Marketplace ``min_rating`` / ``price_tier`` query filters
   float()/int()-parsed respelled text, NaN/Infinity rating and a
   huge price_tier reached the SQL filter, and the public-list
   cache key canonicalised respelled spellings onto the plain
   entry. Respelled/non-finite/huge now reads as absent (the
   existing garbage shape) in BOTH the filter and the cache key;
   plain values unchanged. Wallet untouched/OFF.
"""
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.test import SimpleTestCase, override_settings
from rest_framework import status
from rest_framework.test import APIRequestFactory

from accounts.views import MarketplaceView, _public_list_cache_key
from menu.views import AdminWalletListView
from tests.test_b8_rating_denorm import _anon, _make_profile

ARABIC_10 = "١٠"  # Arabic-Indic ten
FULLWIDTH_10 = "１０"  # fullwidth ten
ARABIC_45 = "٤.٥"  # Arabic-Indic 4.5 (ASCII dot)
FULLWIDTH_2 = "２"  # fullwidth two


def _admin():
    u = MagicMock()
    u.is_authenticated = True
    u.is_superuser = True
    u.is_staff = True
    u.is_platform_admin = True
    return u


class AdminWalletMinBalanceStrictTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        patcher = patch("menu.views.log_admin_action")
        self.mock_log = patcher.start()
        self.addCleanup(patcher.stop)
        self.factory = APIRequestFactory()
        self.view = AdminWalletListView.as_view()

    def _filter_value(self, raw):
        with patch("accounts.models.Customer") as mock_cust:
            qs = MagicMock()
            mock_cust.objects.filter.return_value.order_by.return_value = qs
            qs.count.return_value = 0
            qs.__getitem__ = lambda s, k: []
            req = self.factory.get("/api/admin/wallets/",
                                   {"min_balance": raw})
            req.user = _admin()
            resp = self.view(req)
            self.assertEqual(resp.status_code, status.HTTP_200_OK)
            return mock_cust.objects.filter.call_args.kwargs[
                "wallet_balance__gte"]

    def test_respelled_min_balance_falls_back_to_zero(self):
        for raw in (ARABIC_10, FULLWIDTH_10, "1_0", "1e1", " ١٠ "):
            with self.subTest(raw=raw):
                self.assertEqual(self._filter_value(raw), Decimal("0"))

    def test_nonfinite_and_huge_min_balance_falls_back_to_zero(self):
        for raw in ("NaN", "Infinity", "-Infinity", "1e999",
                    "999999999.99", "-999999999.99", "9" * 5000):
            with self.subTest(raw=raw[:20]):
                self.assertEqual(self._filter_value(raw), Decimal("0"))

    def test_plain_min_balance_unchanged(self):
        self.assertEqual(self._filter_value("10.00"), Decimal("10.00"))
        self.assertEqual(self._filter_value("5"), Decimal("5"))
        self.assertEqual(self._filter_value("-5"), Decimal("-5"))
        self.assertEqual(self._filter_value("99999999.99"),
                         Decimal("99999999.99"))
        self.assertEqual(self._filter_value("garbage"), Decimal("0"))


class HealInvoiceAmountStrictTests(SimpleTestCase):
    def test_respelled_amount_refused_before_lookup(self):
        from sales.billing import heal_invoice_amount

        for amount in (ARABIC_10, FULLWIDTH_10, "9_9", "9.9e1",
                       "١٠٠"):
            with self.subTest(amount=amount):
                with self.assertRaises(ValueError) as ctx:
                    heal_invoice_amount(1, actor=None, amount=amount,
                                        reason="fix")
                self.assertIn("positive decimal", str(ctx.exception))


@override_settings(CACHES={"default": {
    "BACKEND": "django.core.cache.backends.dummy.DummyCache"}})
class MarketplaceNumericFilterStrictTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.factory = APIRequestFactory()
        self.view = MarketplaceView.as_view()

    def _filter_calls(self, params):
        profile = _make_profile(rating_avg=4.5, rating_count=10)
        capture = MagicMock()
        with patch("tenancy.models.Profile") as mock_p:
            mock_p.objects.filter.return_value.select_related \
                .return_value.order_by.return_value = capture
            capture.filter.return_value = capture
            capture.__getitem__ = lambda s, k: [profile]
            with patch("accounts.views._compute_is_open_now",
                       return_value=True), \
                    patch("django_tenants.utils.schema_context"), \
                    patch("menu.models.Rating"), \
                    patch("menu.models.Promotion") as mock_promo:
                mock_promo.objects.filter.return_value.order_by \
                    .return_value.__getitem__ = lambda s, k: []
                optin_m = MagicMock()
                optin_m.objects.values.return_value = []
                fs_m = MagicMock()
                fs_m.objects.filter.return_value = []
                with patch("accounts.models.PlatformFlashSaleOptIn",
                           optin_m), \
                        patch("accounts.models.PlatformFlashSale", fs_m):
                    req = self.factory.get("/api/marketplace/", params)
                    req.user = _anon()
                    resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        return [c.kwargs for c in capture.filter.call_args_list
                if c.kwargs]

    def test_respelled_min_rating_ignored(self):
        for raw in (ARABIC_45, "４.５", "4_5", "4.5e0", "NaN",
                    "Infinity", "-Infinity"):
            with self.subTest(raw=raw):
                calls = self._filter_calls({"min_rating": raw})
                self.assertFalse(
                    any("rating_avg__gte" in c for c in calls), calls)

    def test_respelled_or_huge_price_tier_ignored(self):
        for raw in (FULLWIDTH_2, "٢", "1_0", "99999999999999999999",
                    "9" * 5000):
            with self.subTest(raw=raw[:20]):
                calls = self._filter_calls({"price_tier": raw})
                self.assertFalse(
                    any("price_tier" in c for c in calls), calls)

    def test_plain_filters_unchanged(self):
        calls = self._filter_calls({"min_rating": "4.0",
                                    "price_tier": "2"})
        self.assertTrue(any(c.get("rating_avg__gte") == 4.0
                            for c in calls), calls)
        self.assertTrue(any(c.get("price_tier") == 2
                            for c in calls), calls)

    def test_cache_key_respelled_reads_as_absent(self):
        def key(params):
            req = self.factory.get("/api/marketplace/", params)
            req.query_params = req.GET
            return _public_list_cache_key("marketplace", req)

        absent = key({})
        for params in ({"min_rating": ARABIC_45},
                       {"min_rating": "NaN"},
                       {"price_tier": FULLWIDTH_2},
                       {"price_tier": "99999999999999999999"}):
            with self.subTest(params=params):
                self.assertEqual(key(params), absent)
        self.assertNotEqual(key({"min_rating": "4.5"}), absent)
        self.assertNotEqual(key({"price_tier": "2"}), absent)
