"""Kepoli next82 Track B: checkout idempotency-key truncation belt.

Fresh (next81 B residual, other truncate-then-check doors): sibling
money doors refuse an overlong idempotency_key hard (cash hand-in,
voucher batch, driver payout), but both checkout doors truncated
the client key to the 64-char Order column before lookup/store --
two distinct keys sharing a 64-char prefix collapsed into one
replay lane (second order replayed/mismatched instead of placing),
and the direct door str()-coerced 123 / ["k"] into a key never
typed as text. Non-string or >64 (stripped) keys are a hard 400
bad_idempotency_key before any lookup/create now, on both doors.
Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from accounts.views import MarketplacePlaceOrderView
from menu.views import PlaceOrderView

BAD_KEYS = ("k" * 65, "k" * 128, "x" * 64 + "y")


class Next82BMarketplaceTests(SimpleTestCase):
    def _post(self, data):
        mock_tenant = MagicMock()
        mock_tenant.DoesNotExist = type("DoesNotExist", (Exception,), {})
        mock_tenant.objects.get.side_effect = mock_tenant.DoesNotExist
        with patch("tenancy.models.Tenant", mock_tenant):
            resp = MarketplacePlaceOrderView().post(
                SimpleNamespace(data=data))
        return resp, mock_tenant

    def test_overlong_key_refused_before_lookup(self):
        for key in BAD_KEYS:
            with self.subTest(length=len(key)):
                resp, mock_tenant = self._post({
                    "idempotency_key": key, "restaurant": "demo",
                    "items": [{"slug": "x", "qty": 1}]})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_idempotency_key")
                mock_tenant.objects.get.assert_not_called()

    def test_plain_key_still_proceeds(self):
        for data in ({"idempotency_key": "k" * 64},
                     {"idempotency_key": "  " + "k" * 64 + "  "},
                     {"idempotency_key": ""}, {}):
            with self.subTest(data=repr(data)[:40]):
                resp, _mock = self._post({
                    **data, "restaurant": "demo",
                    "items": [{"slug": "x", "qty": 1}]})
                # Tenant lookup runs (mocked missing) -- not refused
                # at the key belt.
                self.assertEqual(resp.status_code, 404, resp.data)
                self.assertEqual(resp.data.get("code"), "not_found")


class Next82BDirectTests(SimpleTestCase):
    def _post(self, data):
        tenant = SimpleNamespace(
            id=1, plan=SimpleNamespace(can_whatsapp_order=True,
                                       can_checkout=True))
        profile = SimpleNamespace(is_menu_temporarily_disabled=False,
                                  is_menu_published=True)
        user = MagicMock()
        user.is_authenticated = False
        request = SimpleNamespace(data=data, tenant=tenant, user=user,
                                  session={})
        with patch("menu.views.Profile") as mock_profile, \
                patch("menu.views.customer_or_none",
                      return_value=None), \
                patch("menu.views._is_restaurant_currently_open",
                      return_value=True), \
                patch("menu.views._orders_paused_now",
                      return_value=False), \
                patch("menu.views.Order") as mock_order:
            mock_profile.objects.filter.return_value.first.return_value \
                = profile
            mock_order.objects.filter.return_value.first.return_value \
                = None
            resp = PlaceOrderView().post(request)
        return resp, mock_order

    def test_bad_key_refused_before_lookup(self):
        for key in BAD_KEYS + (123, ["k"], {"k": 1}, True):
            with self.subTest(key=repr(key)[:40]):
                resp, mock_order = self._post(
                    {"idempotency_key": key, "items": []})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_idempotency_key")
                mock_order.objects.filter.assert_not_called()

    def test_plain_key_still_proceeds(self):
        for data in ({"idempotency_key": "k" * 64},
                     {"idempotency_key": "  " + "k" * 64 + "  "},
                     {"idempotency_key": ""}, {}):
            with self.subTest(data=repr(data)[:40]):
                resp, _mock = self._post({**data, "items": []})
                # Reaches serializer validation -- not refused at
                # the key belt.
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertNotEqual(resp.data.get("code"),
                                    "bad_idempotency_key")
