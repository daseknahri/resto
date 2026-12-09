"""Round 13 group 2 — M-11: MFA setup/confirm brute-force protection.

- MFASetupView: per-actor throttle (10/hour) + current-password re-auth on the
  authenticated path (the pending-enrollment path skips it — the fresh login
  proof is the re-auth).
- MFAConfirmView: per-account lockout (10 failures / 15 min, fail-closed 503).
- MFADisableView: per-account lockout at start + increment on failed re-auth.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pyotp
import pytest
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

import _dbprobe

from accounts.models import User, UserTOTPDevice
from accounts.mfa_views import MFA_MAX_FAILURES
from accounts.throttles import (
    MFAConfirmThrottle,
    MFADisableThrottle,
    MFASetupThrottle,
)

_DB_AVAILABLE = _dbprobe.db_available()
_PUBLIC_HOST = "localhost"


def _reset_throttles():
    cache.clear()


class MFASetupThrottleKeyTests(SimpleTestCase):
    """The setup throttle keys on the resolved actor, not the IP."""

    def _key(self, *, user=None, pending_pk=None):
        req = MagicMock()
        req.user = user
        req.session = {"_mfa_pending_user_id": pending_pk} if pending_pk else {}
        req.META = {"REMOTE_ADDR": "203.0.113.7"}
        return MFASetupThrottle().get_cache_key(req, None)

    def test_authenticated_user_keyed_on_pk(self):
        key = self._key(user=SimpleNamespace(is_authenticated=True, pk=42))
        self.assertIn("mfasetup:42", key)

    def test_pending_challenge_keyed_on_pending_pk(self):
        key = self._key(
            user=SimpleNamespace(is_authenticated=False), pending_pk=9
        )
        self.assertIn("mfasetup:pending:9", key)

    def test_anonymous_falls_back_to_ip(self):
        key = self._key(user=SimpleNamespace(is_authenticated=False))
        self.assertIn("203.0.113.7", key)


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class MFASetupReauthTests(TestCase):
    def setUp(self):
        _reset_throttles()
        self.user = User.objects.create_user(
            username="owner_mfa_m11a",
            password="testpass123",
            role=User.Roles.TENANT_OWNER,
        )
        self.client = APIClient(SERVER_NAME=_PUBLIC_HOST)
        self.client.force_authenticate(user=self.user)

    def test_setup_without_password_returns_400(self):
        resp = self.client.post("/api/mfa/setup/", {}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data.get("code"), "password_required")

    def test_setup_with_wrong_password_returns_403(self):
        resp = self.client.post(
            "/api/mfa/setup/", {"password": "wrongpassword"}, format="json"
        )
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(resp.data.get("code"), "password_incorrect")

    def test_setup_with_correct_password_succeeds(self):
        resp = self.client.post(
            "/api/mfa/setup/", {"password": "testpass123"}, format="json"
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn("provisioning_uri", resp.data)

    def test_setup_throttled_after_10(self):
        for _ in range(10):
            resp = self.client.post(
                "/api/mfa/setup/", {"password": "testpass123"}, format="json"
            )
            self.assertEqual(resp.status_code, status.HTTP_200_OK)
        resp = self.client.post(
            "/api/mfa/setup/", {"password": "testpass123"}, format="json"
        )
        self.assertEqual(resp.status_code, status.HTTP_429_TOO_MANY_REQUESTS)


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class MFAConfirmLockoutTests(TestCase):
    def setUp(self):
        _reset_throttles()
        self.user = User.objects.create_user(
            username="owner_mfa_m11b",
            password="testpass123",
            role=User.Roles.TENANT_OWNER,
        )
        self.client = APIClient(SERVER_NAME=_PUBLIC_HOST)
        self.client.force_authenticate(user=self.user)
        self.client.post(
            "/api/mfa/setup/", {"password": "testpass123"}, format="json"
        )

    # Isolate the account lockout from the per-IP confirm throttle (10/hour):
    # this test drives MFA_MAX_FAILURES (10) rapid bad-code attempts, so the
    # throttle would 429 at attempt 11 and the lockout would never be reached.
    # Same pattern as B5_VerifyLockoutTests.
    @patch.object(MFAConfirmThrottle, "allow_request", return_value=True)
    def test_confirm_lockout_after_max_failures(self, _throttle):
        for _ in range(MFA_MAX_FAILURES):
            resp = self.client.post(
                "/api/mfa/confirm/", {"code": "000000"}, format="json"
            )
            self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        resp = self.client.post(
            "/api/mfa/confirm/", {"code": "000000"}, format="json"
        )
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)

    @patch.object(MFAConfirmThrottle, "allow_request", return_value=True)
    def test_confirm_failure_increments_counter(self, _throttle):
        self.client.post("/api/mfa/confirm/", {"code": "000000"}, format="json")
        self.assertEqual(cache.get(f"mfa_fail:u{self.user.pk}"), 1)


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class MFADisableLockoutTests(TestCase):
    def setUp(self):
        _reset_throttles()
        self.user = User.objects.create_user(
            username="owner_mfa_m11c",
            password="testpass123",
            role=User.Roles.TENANT_OWNER,
        )
        UserTOTPDevice.objects.create(
            user=self.user,
            secret=pyotp.random_base32(),
            confirmed=True,
            confirmed_at=timezone.now(),
        )
        self.client = APIClient(SERVER_NAME=_PUBLIC_HOST)
        self.client.force_authenticate(user=self.user)

    # Isolate the account lockout from the per-user disable throttle (10/hour).
    @patch.object(MFADisableThrottle, "allow_request", return_value=True)
    def test_disable_lockout_after_max_failures(self, _throttle):
        for _ in range(MFA_MAX_FAILURES):
            resp = self.client.post(
                "/api/mfa/disable/", {"password": "wrongpassword"}, format="json"
            )
            self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        resp = self.client.post(
            "/api/mfa/disable/", {"password": "wrongpassword"}, format="json"
        )
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertTrue(UserTOTPDevice.objects.filter(user=self.user).exists())

    @patch.object(MFADisableThrottle, "allow_request", return_value=True)
    def test_disable_success_clears_lockout(self, _throttle):
        self.client.post(
            "/api/mfa/disable/", {"password": "wrongpassword"}, format="json"
        )
        self.assertEqual(cache.get(f"mfa_fail:u{self.user.pk}"), 1)
        resp = self.client.post(
            "/api/mfa/disable/", {"password": "testpass123"}, format="json"
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn(cache.get(f"mfa_fail:u{self.user.pk}"), (None, 0))
