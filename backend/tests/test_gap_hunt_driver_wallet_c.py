"""Gap hunt C (15 Dec 2026): driver/wallet money poisoning + language.

NaN quantizes cleanly in Decimal, so every `amount <= 0` comparison after
a quantize raised raw InvalidOperation (500) instead of WalletError/400.
Webhook credited any currency/shape 1:1 into MAD. Ride/package + doc
pushes ignored driver_locale (English default).
"""
import json
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, override_settings
from rest_framework.test import APIRequestFactory

from accounts.wallet_service import WalletError, _coerce_id, _money


class MoneyPoisonTests(SimpleTestCase):
    def test_money_rejects_non_finite_bool_huge(self):
        for bad in ("NaN", "nan", float("nan"), "Infinity", "-Infinity",
                    True, False, "1000000000000", "1e30"):
            with self.assertRaises(WalletError, msg=repr(bad)):
                _money(bad)

    def test_money_accepts_normal(self):
        # next33-b: sub-cent refused at the wallet boundary, not rounded.
        self.assertEqual(_money("10.01"), Decimal("10.01"))
        with self.assertRaises(WalletError):
            _money("10.005")
        self.assertEqual(_money(None), Decimal("0.00"))
        self.assertEqual(_money(0), Decimal("0.00"))

    def test_coerce_id_rejects_bool_float(self):
        for bad in (True, False, 1.9, 2.0):
            with self.assertRaises(WalletError, msg=repr(bad)):
                _coerce_id(bad, "customer")
        self.assertEqual(_coerce_id("42", "customer"), 42)


_PSP_ON = dict(PSP_TOPUP_ENABLED=True, PSP_STRIPE_SECRET_KEY="sk_test",
               PSP_STRIPE_WEBHOOK_SECRET="", DEBUG=True)


def _webhook_event(**obj_over):
    obj = {"id": "cs_gap_c", "payment_status": "paid",
           "amount_total": 15000, "currency": "mad",
           "metadata": {"customer_id": "42", "amount": "150.00"}}
    obj.update(obj_over)
    return {"id": "evt_gap_c", "type": "checkout.session.completed",
            "data": {"object": obj}}


class TopUpWebhookPoisonTests(SimpleTestCase):
    def _post(self, event):
        from accounts.views import CustomerTopUpWebhookView
        payload = json.dumps(event).encode()
        req = APIRequestFactory().post(
            "/api/customer/topup/webhook/", data=payload,
            content_type="application/json")
        mock_stripe = MagicMock()
        with patch.dict("sys.modules", {"stripe": mock_stripe}), \
                patch("accounts.wallet_service.credit_wallet") as mock_credit:
            resp = CustomerTopUpWebhookView.as_view()(req)
        return resp, mock_credit

    @override_settings(**_PSP_ON)
    def test_valid_mad_session_credits(self):
        resp, mock_credit = self._post(_webhook_event())
        self.assertEqual(resp.status_code, 200)
        mock_credit.assert_called_once()

    @override_settings(**_PSP_ON)
    def test_non_mad_never_credits(self):
        resp, mock_credit = self._post(_webhook_event(currency="eur"))
        self.assertEqual(resp.status_code, 400)
        mock_credit.assert_not_called()

    @override_settings(**_PSP_ON)
    def test_missing_currency_or_session_id_never_credits(self):
        for over in ({"currency": None}, {"id": ""}, {"id": None}):
            resp, mock_credit = self._post(_webhook_event(**over))
            self.assertEqual(resp.status_code, 400, over)
            mock_credit.assert_not_called()

    @override_settings(**_PSP_ON)
    def test_bad_amount_shapes_never_credit(self):
        for bad in (True, "15000", 150.0, 0, -500, 999, 200001):
            resp, mock_credit = self._post(_webhook_event(amount_total=bad))
            self.assertEqual(resp.status_code, 400, bad)
            mock_credit.assert_not_called()


class DriverPushLocaleTests(SimpleTestCase):
    def test_ride_pool_honours_driver_locale_and_fr_default(self):
        from accounts.push import _RIDE_OFFER_MESSAGES, _driver_push_locale

        class C:
            pass
        c = C(); c.driver_locale = "ar"; c.locale = "en"
        self.assertEqual(_driver_push_locale(c, _RIDE_OFFER_MESSAGES), "ar")
        c.driver_locale = "ary"  # Darija ride copy added 21 Dec 2026 (P1 fix C)
        self.assertEqual(_driver_push_locale(c, _RIDE_OFFER_MESSAGES), "ary")
        c.driver_locale = ""; c.locale = "en"
        self.assertEqual(_driver_push_locale(c, _RIDE_OFFER_MESSAGES), "fr")
