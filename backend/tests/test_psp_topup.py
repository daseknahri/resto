"""A3: PSP top-up seam — unit tests.

All tests run without a database (SimpleTestCase) and without stripe installed,
which mirrors production state before PSP_TOPUP_ENABLED=1 is set.

Covered invariants:
  • Intent endpoint returns {"enabled": False} when flag is off.
  • Intent endpoint returns 401 when flag is on but no session.
  • Webhook endpoint returns {"ok": False} + 503 when flag is off (no side-effects,
    retryable — R13 M-24).
  • Webhook handler credits the wallet idempotently on a valid event.
  • Webhook handler rejects events with missing metadata.
  • Idempotency key is namespaced as "stripe:<event_id>" (never a raw DB id).
"""

import json
from unittest.mock import MagicMock, patch
from django.test import SimpleTestCase, override_settings
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import Customer


_PSP_ON = dict(
    PSP_TOPUP_ENABLED=True,
    PSP_STRIPE_SECRET_KEY="sk_test_dummy",
    PSP_STRIPE_WEBHOOK_SECRET="",
    PSP_SITE_URL="https://example.com",
    # These webhook tests exercise the unsigned event-handling path (no signing secret set).
    # That path is now DEBUG-only (the fail-closed guard returns 503 without a secret outside
    # DEBUG), and Django's test runner forces DEBUG=False — so opt in explicitly.
    DEBUG=True,
)

_PSP_OFF = dict(
    PSP_TOPUP_ENABLED=False,
    PSP_STRIPE_SECRET_KEY="",
    PSP_STRIPE_WEBHOOK_SECRET="",
    PSP_SITE_URL="",
)


# ── Intent view ───────────────────────────────────────────────────────────────

class IntentDisabledTests(SimpleTestCase):
    """Intent endpoint returns {enabled: False} when the feature flag is off."""

    @override_settings(**_PSP_OFF)
    def test_returns_disabled(self):
        from accounts.views import CustomerTopUpIntentView
        factory = APIRequestFactory()
        req = factory.post("/api/customer/topup/intent/", {"amount": "100"}, format="json")
        req.session = {}
        resp = CustomerTopUpIntentView.as_view()(req)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data, {"enabled": False})


class IntentUnauthenticatedTests(SimpleTestCase):
    """Intent endpoint returns 401 when the flag is on but there's no customer principal.

    RISK IDENTITY-1: the view reads customer_or_none(request) rather than the raw
    session, but stays AllowAny so the PSP_TOPUP_ENABLED probe still answers
    {"enabled": False} before auth (its docstring's "safe to call always" contract).
    """

    @override_settings(**_PSP_ON)
    def test_returns_401_without_session(self):
        from accounts.views import CustomerTopUpIntentView
        factory = APIRequestFactory()
        req = factory.post("/api/customer/topup/intent/", {"amount": "100"}, format="json")
        req.session = {}  # no customer_id
        resp = CustomerTopUpIntentView.as_view()(req)
        self.assertEqual(resp.status_code, 401)

    @override_settings(**_PSP_ON)
    def test_returns_400_for_invalid_amount(self):
        from accounts.views import CustomerTopUpIntentView
        factory = APIRequestFactory()
        req = factory.post("/api/customer/topup/intent/", {"amount": "abc"}, format="json")
        req.session = {}
        force_authenticate(req, user=Customer(id=1, phone_verified=True))
        resp = CustomerTopUpIntentView.as_view()(req)
        self.assertEqual(resp.status_code, 400)

    @override_settings(**_PSP_ON)
    def test_returns_400_for_out_of_range_amount(self):
        from accounts.views import CustomerTopUpIntentView
        factory = APIRequestFactory()
        req = factory.post("/api/customer/topup/intent/", {"amount": "5"}, format="json")
        req.session = {}
        force_authenticate(req, user=Customer(id=1, phone_verified=True))
        resp = CustomerTopUpIntentView.as_view()(req)
        self.assertEqual(resp.status_code, 400)


# ── Webhook view ──────────────────────────────────────────────────────────────

class WebhookDisabledTests(SimpleTestCase):
    """Webhook endpoint refuses (503, retryable) when the feature flag is off."""

    @override_settings(**_PSP_OFF)
    def test_returns_disabled(self):
        # R13 M-24: PSP-disabled is 503 (retryable), not 200 — a 200 would
        # make Stripe mark the event delivered and never retry the top-up.
        from accounts.views import CustomerTopUpWebhookView
        factory = APIRequestFactory()
        payload = json.dumps({"type": "checkout.session.completed"}).encode()
        req = factory.post("/api/customer/topup/webhook/", data=payload, content_type="application/json")
        resp = CustomerTopUpWebhookView.as_view()(req)
        self.assertEqual(resp.status_code, 503)
        self.assertFalse(resp.data.get("ok"))


class WebhookEventHandlingTests(SimpleTestCase):
    """Webhook credits wallet on checkout.session.completed; idempotency key is schema-namespaced."""

    def _make_stripe_event(self, event_id="evt_test123", customer_id="42",
                           amount_total=15000, meta_amount="150.00"):
        return {
            "id": event_id,
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "id": "cs_test_abc",
                    "payment_status": "paid",
                    "amount_total": amount_total,   # settled amount, minor units (cents)
                    "currency": "mad",
                    "metadata": {"customer_id": customer_id, "amount": meta_amount},
                }
            },
        }

    @override_settings(**_PSP_ON)
    def test_credits_wallet_on_completed_event(self):
        from accounts.views import CustomerTopUpWebhookView
        event = self._make_stripe_event()
        payload = json.dumps(event).encode()

        factory = APIRequestFactory()
        req = factory.post("/api/customer/topup/webhook/", data=payload, content_type="application/json")

        mock_tx = MagicMock()
        with patch("accounts.views.CustomerTopUpWebhookView.__module__"):
            pass
        # Patch credit_wallet inside the wallet_service import used by the view.
        with patch("accounts.wallet_service.credit_wallet") as mock_credit:
            mock_credit.return_value = mock_tx
            # Also patch the stripe import to succeed (stripe may not be installed in test env)
            mock_stripe = MagicMock()
            mock_stripe.api_key = ""
            mock_stripe.error.SignatureVerificationError = Exception
            with patch.dict("sys.modules", {"stripe": mock_stripe}):
                resp = CustomerTopUpWebhookView.as_view()(req)

        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data.get("ok"))
        mock_credit.assert_called_once()
        call_kwargs = mock_credit.call_args.kwargs
        # R7-23: the key is the session-scoped shared key — the webhook and the
        # reconciler must credit with the same key so the wallet service dedups
        # them (the old stripe:<event_id> key could not).
        self.assertEqual(call_kwargs["idempotency_key"], "topup:cs_test_abc")
        self.assertEqual(call_kwargs["customer_id"], "42")
        # Amount is the SETTLED amount_total (15000 cents → 150.00), not metadata.
        self.assertEqual(str(call_kwargs["amount"]), "150.00")

    @override_settings(**_PSP_ON)
    def test_credits_settled_amount_total_over_metadata(self):
        """MONEY-3: the settled amount_total wins over the client-echoed metadata amount."""
        from accounts.views import CustomerTopUpWebhookView
        event = self._make_stripe_event(amount_total=5000, meta_amount="999.00")
        payload = json.dumps(event).encode()
        factory = APIRequestFactory()
        req = factory.post("/api/customer/topup/webhook/", data=payload, content_type="application/json")
        with patch("accounts.wallet_service.credit_wallet") as mock_credit:
            mock_credit.return_value = MagicMock()
            mock_stripe = MagicMock()
            mock_stripe.api_key = ""
            mock_stripe.error.SignatureVerificationError = Exception
            with patch.dict("sys.modules", {"stripe": mock_stripe}):
                resp = CustomerTopUpWebhookView.as_view()(req)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(str(mock_credit.call_args.kwargs["amount"]), "50.00")  # 5000 cents

    @override_settings(**_PSP_ON)
    def test_unpaid_session_does_not_credit(self):
        """A session that didn't clear (payment_status != paid) must not credit."""
        from accounts.views import CustomerTopUpWebhookView
        event = self._make_stripe_event()
        event["data"]["object"]["payment_status"] = "unpaid"
        payload = json.dumps(event).encode()
        factory = APIRequestFactory()
        req = factory.post("/api/customer/topup/webhook/", data=payload, content_type="application/json")
        with patch("accounts.wallet_service.credit_wallet") as mock_credit:
            mock_stripe = MagicMock()
            mock_stripe.api_key = ""
            mock_stripe.error.SignatureVerificationError = Exception
            with patch.dict("sys.modules", {"stripe": mock_stripe}):
                resp = CustomerTopUpWebhookView.as_view()(req)
        self.assertTrue(resp.data.get("ok"))
        mock_credit.assert_not_called()

    @override_settings(**_PSP_ON)
    def test_ignores_non_completed_event(self):
        from accounts.views import CustomerTopUpWebhookView
        payload = json.dumps({"id": "evt_xyz", "type": "payment_intent.created", "data": {}}).encode()
        factory = APIRequestFactory()
        req = factory.post("/api/customer/topup/webhook/", data=payload, content_type="application/json")

        mock_stripe = MagicMock()
        mock_stripe.api_key = ""
        mock_stripe.error.SignatureVerificationError = Exception
        with patch.dict("sys.modules", {"stripe": mock_stripe}):
            with patch("accounts.wallet_service.credit_wallet") as mock_credit:
                resp = CustomerTopUpWebhookView.as_view()(req)

        self.assertTrue(resp.data.get("ok"))
        mock_credit.assert_not_called()

    @override_settings(**_PSP_ON)
    def test_returns_400_for_missing_metadata(self):
        from accounts.views import CustomerTopUpWebhookView
        event = {
            "id": "evt_bad",
            "type": "checkout.session.completed",
            "data": {"object": {"id": "cs_bad", "metadata": {}}},
        }
        payload = json.dumps(event).encode()
        factory = APIRequestFactory()
        req = factory.post("/api/customer/topup/webhook/", data=payload, content_type="application/json")

        mock_stripe = MagicMock()
        mock_stripe.api_key = ""
        mock_stripe.error.SignatureVerificationError = Exception
        with patch.dict("sys.modules", {"stripe": mock_stripe}):
            resp = CustomerTopUpWebhookView.as_view()(req)

        self.assertEqual(resp.status_code, 400)


class WebhookFailsClosedWithoutSecretTests(SimpleTestCase):
    """Security (defense-in-depth): with PSP enabled but no signing secret, the webhook must
    fail CLOSED outside DEBUG. Otherwise a forged checkout.session.completed could be POSTed by
    anyone and mint arbitrary wallet credit. The unsigned-JSON fallback is a DEBUG-only
    local-testing convenience.
    """

    _NO_SECRET = dict(
        PSP_TOPUP_ENABLED=True,
        PSP_STRIPE_SECRET_KEY="sk_test_dummy",
        PSP_STRIPE_WEBHOOK_SECRET="",
        PSP_SITE_URL="https://example.com",
    )

    def _forged_event_request(self):
        event = {
            "id": "evt_forged",
            "type": "checkout.session.completed",
            "data": {"object": {
                "id": "cs_forged", "payment_status": "paid", "amount_total": 9999999,
                "metadata": {"customer_id": "42", "amount": "99999.99"},
            }},
        }
        payload = json.dumps(event).encode()
        return APIRequestFactory().post(
            "/api/customer/topup/webhook/", data=payload, content_type="application/json"
        )

    @override_settings(DEBUG=False, **_NO_SECRET)
    def test_forged_event_rejected_when_secret_unset_in_production(self):
        from accounts.views import CustomerTopUpWebhookView
        req = self._forged_event_request()
        with patch("accounts.wallet_service.credit_wallet") as mock_credit:
            resp = CustomerTopUpWebhookView.as_view()(req)
        self.assertEqual(resp.status_code, 503)
        mock_credit.assert_not_called()  # no wallet credit from unsigned input

    @override_settings(DEBUG=True, **_NO_SECRET)
    def test_unsigned_still_accepted_in_debug(self):
        """DEBUG keeps the local-testing unsigned path working (guards against over-closing)."""
        from accounts.views import CustomerTopUpWebhookView
        event = {
            "id": "evt_dev", "type": "checkout.session.completed",
            "data": {"object": {
                "id": "cs_dev", "payment_status": "paid", "amount_total": 15000, "currency": "mad",
                "metadata": {"customer_id": "42", "amount": "150.00"},
            }},
        }
        payload = json.dumps(event).encode()
        req = APIRequestFactory().post(
            "/api/customer/topup/webhook/", data=payload, content_type="application/json"
        )
        with patch("accounts.wallet_service.credit_wallet") as mock_credit:
            mock_credit.return_value = MagicMock()
            mock_stripe = MagicMock()
            mock_stripe.api_key = ""
            mock_stripe.error.SignatureVerificationError = Exception
            with patch.dict("sys.modules", {"stripe": mock_stripe}):
                resp = CustomerTopUpWebhookView.as_view()(req)
        self.assertEqual(resp.status_code, 200)
        mock_credit.assert_called_once()

# ── Gap-hunt 2026-11-22: webhook hardening (W P1-1 / P1-2 / P1-7 / P2-5) ───────

class WebhookGapHuntTests(SimpleTestCase):
    """Webhook must require exactly "paid", credit async successes, fail clean on a
    deleted customer, and never fall back to the metadata amount."""

    def _make_event(self, event_id="evt_gap1", event_type="checkout.session.completed",
                    payment_status="paid", amount_total=15000, customer_id="42"):
        obj = {
            "id": "cs_test_gap",
            "payment_status": payment_status,
            "amount_total": amount_total,
            "currency": "mad",
            "metadata": {"customer_id": customer_id, "amount": "150.00"},
        }
        if payment_status is None:
            del obj["payment_status"]
        if amount_total is None:
            del obj["amount_total"]
        return {"id": event_id, "type": event_type, "data": {"object": obj}}

    def _post(self, event):
        payload = json.dumps(event).encode()
        factory = APIRequestFactory()
        req = factory.post("/api/customer/topup/webhook/", data=payload, content_type="application/json")
        return req

    def _stripe_mock(self):
        mock_stripe = MagicMock()
        mock_stripe.api_key = ""
        mock_stripe.error.SignatureVerificationError = Exception
        return mock_stripe

    @override_settings(**_PSP_ON)
    def test_missing_payment_status_does_not_credit(self):
        """W P1-2: a session with NO payment_status must not credit (old code accepted None)."""
        from accounts.views import CustomerTopUpWebhookView
        event = self._make_event(payment_status=None)
        req = self._post(event)
        with patch("accounts.wallet_service.credit_wallet") as mock_credit:
            with patch.dict("sys.modules", {"stripe": self._stripe_mock()}):
                resp = CustomerTopUpWebhookView.as_view()(req)
        self.assertTrue(resp.data.get("ok"))
        mock_credit.assert_not_called()

    @override_settings(**_PSP_ON)
    def test_async_payment_succeeded_credits(self):
        """W P1-1: checkout.session.async_payment_succeeded credits once (async methods)."""
        from accounts.views import CustomerTopUpWebhookView
        event = self._make_event(event_id="evt_async1", event_type="checkout.session.async_payment_succeeded")
        req = self._post(event)
        with patch("accounts.wallet_service.credit_wallet") as mock_credit:
            mock_credit.return_value = MagicMock()
            with patch.dict("sys.modules", {"stripe": self._stripe_mock()}):
                resp = CustomerTopUpWebhookView.as_view()(req)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data.get("ok"))
        mock_credit.assert_called_once()
        self.assertEqual(mock_credit.call_args.kwargs["idempotency_key"], "topup:cs_test_gap")
        self.assertEqual(str(mock_credit.call_args.kwargs["amount"]), "150.00")

    @override_settings(**_PSP_ON)
    def test_deleted_customer_returns_422_not_500(self):
        """W P1-7: credit_wallet raising Customer.DoesNotExist must fail clean (422), never 500."""
        from accounts.views import CustomerTopUpWebhookView
        event = self._make_event()
        req = self._post(event)
        with patch("accounts.wallet_service.credit_wallet") as mock_credit:
            mock_credit.side_effect = Customer.DoesNotExist
            with patch.dict("sys.modules", {"stripe": self._stripe_mock()}):
                resp = CustomerTopUpWebhookView.as_view()(req)
        self.assertEqual(resp.status_code, 422)
        self.assertFalse(resp.data.get("ok"))

    @override_settings(**_PSP_ON)
    def test_missing_amount_total_returns_400(self):
        """W P2-5: no metadata-amount fallback — a paid session without amount_total is a 400."""
        from accounts.views import CustomerTopUpWebhookView
        event = self._make_event(amount_total=None)
        req = self._post(event)
        with patch("accounts.wallet_service.credit_wallet") as mock_credit:
            with patch.dict("sys.modules", {"stripe": self._stripe_mock()}):
                resp = CustomerTopUpWebhookView.as_view()(req)
        self.assertEqual(resp.status_code, 400)
        mock_credit.assert_not_called()
