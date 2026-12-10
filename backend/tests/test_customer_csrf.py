"""H-8 — CustomerSessionAuthentication is a SessionAuthentication subclass:
unsafe customer requests without a valid CSRF token 403; safe methods are
unaffected; PSP webhooks (authentication_classes=[]) stay exempt; staff
SessionAuthentication still enforces CSRF.

The client MUST be APIClient(enforce_csrf_checks=True): with the default
client the CSRF check is bypassed and every test below would pass
vacuously. The csrftoken cookie is obtained from GET /api/customer/session/
(which carries @ensure_csrf_cookie), then sent back as X-CSRFToken.
"""
import itertools
from decimal import Decimal

import pytest
from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework import status
from rest_framework.test import APIClient

import _dbprobe
from accounts.models import Customer, CustomerPushSubscription, User

_DB_AVAILABLE = _dbprobe.db_available()

_phone_seq = itertools.count(600960100)


def _uphone():
    return "+212" + str(next(_phone_seq))


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class TestCustomerCsrf(TestCase):
    """H-8 backend pins."""

    def setUp(self):
        cache.clear()
        self.client = APIClient(SERVER_NAME="localhost", enforce_csrf_checks=True)

    def _customer(self, **kw):
        kw.setdefault("phone", _uphone())
        kw.setdefault("phone_verified", True)
        return Customer.objects.create(**kw)

    def _session_as(self, customer):
        session = self.client.session
        session["customer_id"] = customer.id
        session.save()

    def _csrf_token(self):
        # GET the session endpoint (ensure_csrf_cookie) and read the cookie.
        resp = self.client.get("/api/customer/session/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.content[:400])
        return self.client.cookies["csrftoken"].value

    def _push_body(self):
        return {
            "endpoint": "https://example.com/push/h8-1",
            "p256dh": "p256dh-test",
            "auth": "auth-test",
        }

    def test_customer_post_without_csrf_token_is_403(self):
        cust = self._customer()
        self._session_as(cust)
        resp = self.client.post(
            "/api/customer/push-subscribe/", self._push_body(), format="json"
        )
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertIn("CSRF", resp.content.decode())
        self.assertEqual(CustomerPushSubscription.objects.count(), 0)

    def test_customer_post_with_csrf_token_succeeds(self):
        cust = self._customer()
        self._session_as(cust)
        token = self._csrf_token()
        resp = self.client.post(
            "/api/customer/push-subscribe/", self._push_body(), format="json",
            HTTP_X_CSRFTOKEN=token,
        )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.content[:400])
        self.assertTrue(resp.data["subscribed"])
        self.assertEqual(
            CustomerPushSubscription.objects.filter(customer_id=cust.id).count(), 1
        )

    def test_customer_get_without_csrf_token_succeeds(self):
        cust = self._customer()
        self._session_as(cust)
        resp = self.client.get("/api/customer/session/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_money_post_without_csrf_token_is_403(self):
        # Behaviour pin on a money endpoint: P2P transfer without a token
        # 403s on CSRF before any money moves.
        sender = self._customer(wallet_balance=Decimal("50.00"))
        recip = self._customer()
        self._session_as(sender)
        with override_settings(WALLET_P2P_ENABLED=True):
            resp = self.client.post(
                "/api/customer/wallet/transfer/",
                {"recipient_phone": recip.phone, "amount": "5.00"},
                format="json",
            )
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertIn("CSRF", resp.content.decode())
        sender.refresh_from_db()
        recip.refresh_from_db()
        self.assertEqual(sender.wallet_balance, Decimal("50.00"))
        self.assertEqual(recip.wallet_balance, Decimal("0.00"))

    def test_money_post_with_csrf_token_succeeds(self):
        sender = self._customer(wallet_balance=Decimal("50.00"))
        recip = self._customer()
        self._session_as(sender)
        token = self._csrf_token()
        with override_settings(WALLET_P2P_ENABLED=True):
            resp = self.client.post(
                "/api/customer/wallet/transfer/",
                {"recipient_phone": recip.phone, "amount": "5.00"},
                format="json",
                HTTP_X_CSRFTOKEN=token,
            )
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.content[:400])
        sender.refresh_from_db()
        recip.refresh_from_db()
        self.assertEqual(sender.wallet_balance, Decimal("45.00"))
        self.assertEqual(recip.wallet_balance, Decimal("5.00"))

    @override_settings(PSP_TOPUP_ENABLED=False)
    def test_psp_webhook_still_accepts_post_without_csrf(self):
        # authentication_classes=[] — the webhook must NOT 403 on CSRF.
        # R13 M-24 (gate fixup): with PSP disabled the view answers 503
        # "PSP disabled." (retryable, so Stripe redelivers) instead of the
        # old implicit 200; a signature failure would be 400 — either way,
        # not a CSRF 403.
        resp = self.client.post(
            "/api/customer/topup/webhook/", {}, format="json"
        )
        self.assertNotEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertNotIn("CSRF", resp.content.decode())
        self.assertEqual(resp.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)

    def test_staff_session_auth_still_enforces_csrf(self):
        # No regression on the staff path: a staff session POST without a
        # token 403s on CSRF (DRF SessionAuthentication). force_login (not
        # force_authenticate) so the real session auth stack runs.
        admin = User.objects.create_user(
            username="h8-admin",
            password="<redacted>",
            is_superuser=True,
            is_staff=True,
            role=User.Roles.PLATFORM_SUPERADMIN,
        )
        cust = self._customer()
        self.client.force_login(admin)
        resp = self.client.patch(
            f"/api/admin/customers/{cust.id}/", {"is_suspended": False},
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertIn("CSRF", resp.content.decode())


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class TestDeployChecksH8(TestCase):
    """H-8 boot validation: rostoy.E001/E002 (SAMESITE) + E003 (DEBUG)."""

    def test_samesite_defaults_are_valid(self):
        from config.checks import session_cookie_samesite_validated

        self.assertEqual(session_cookie_samesite_validated(None), [])

    @override_settings(SESSION_COOKIE_SAMESITE="Bogus")
    def test_samesite_unknown_value_is_e001(self):
        from config.checks import session_cookie_samesite_validated

        issues = session_cookie_samesite_validated(None)
        self.assertEqual([i.id for i in issues], ["rostoy.E001"])

    @override_settings(
        SESSION_COOKIE_SAMESITE="None", SESSION_COOKIE_SECURE=False,
        CSRF_COOKIE_SAMESITE="Lax",
    )
    def test_samesite_none_without_secure_is_e002(self):
        from config.checks import session_cookie_samesite_validated

        issues = session_cookie_samesite_validated(None)
        self.assertEqual([i.id for i in issues], ["rostoy.E002"])

    @override_settings(
        SESSION_COOKIE_SAMESITE="None", SESSION_COOKIE_SECURE=True,
        CSRF_COOKIE_SAMESITE="None", CSRF_COOKIE_SECURE=True,
    )
    def test_samesite_none_with_secure_is_clean(self):
        from config.checks import session_cookie_samesite_validated

        self.assertEqual(session_cookie_samesite_validated(None), [])

    @override_settings(DEBUG=True)
    def test_debug_true_is_e003(self):
        from config.checks import debug_disabled_in_production

        issues = debug_disabled_in_production(None)
        self.assertEqual([i.id for i in issues], ["rostoy.E003"])

    @override_settings(DEBUG=False)
    def test_debug_false_is_clean(self):
        from config.checks import debug_disabled_in_production

        self.assertEqual(debug_disabled_in_production(None), [])
