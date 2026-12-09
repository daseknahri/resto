"""Round 13 group 2 — M-9: temp passwords expire; must_change_password is enforced.

- LoginSerializer rejects an expired temp password (explicit expiry and the
  legacy date_joined + TTL fallback), only after the password check.
- MustChangePasswordMiddleware 403s API/admin calls for flagged users except
  the change-password / logout / session allowlist.
- DB-backed: a password reset clears the flag + expiry, and the new password
  then logs in (the expired temp password no longer blocks); a self-set
  password via StaffChangePasswordView clears both too.
"""
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch
import json

import pytest
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.utils import timezone
from rest_framework.test import APIClient, APIRequestFactory

import _dbprobe

from accounts.serializers import LoginSerializer
from config.middleware import MustChangePasswordMiddleware

_DB_AVAILABLE = _dbprobe.db_available()
_PUBLIC_HOST = "localhost"


def _mock_user(**overrides):
    """User-shaped object for LoginSerializer.validate (mirrors the
    test_login_serializer_validate.py pattern)."""
    base = dict(
        pk=7,
        check_password=lambda _pw: True,
        is_active=True,
        tenant_id=None,
        tenant=None,
        must_change_password=True,
        temp_password_expires_at=None,
        date_joined=timezone.now(),
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _validate(user, identifier="jean@demo.com", password="TempPass123"):
    with patch("accounts.serializers.User") as user_cls:
        user_cls.objects.filter.return_value.order_by.return_value.first.return_value = user
        s = LoginSerializer()
        return s.validate({"identifier": identifier, "password": password})


class LoginTempPasswordExpiryTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_expired_temp_password_rejected(self):
        user = _mock_user(temp_password_expires_at=timezone.now() - timedelta(hours=1))
        with self.assertRaises(Exception) as cm:
            _validate(user)
        self.assertIn("expired", str(cm.exception).lower())

    def test_valid_temp_password_logs_in(self):
        user = _mock_user(temp_password_expires_at=timezone.now() + timedelta(hours=1))
        attrs = _validate(user)
        self.assertIs(attrs["user"], user)

    def test_legacy_invite_without_expiry_uses_date_joined(self):
        # Rows created before the field existed fall back to date_joined + TTL.
        user = _mock_user(
            temp_password_expires_at=None,
            date_joined=timezone.now() - timedelta(hours=80),
        )
        with self.assertRaises(Exception) as cm:
            _validate(user)
        self.assertIn("expired", str(cm.exception).lower())

    def test_legacy_recent_invite_logs_in(self):
        user = _mock_user(
            temp_password_expires_at=None,
            date_joined=timezone.now() - timedelta(hours=1),
        )
        attrs = _validate(user)
        self.assertIs(attrs["user"], user)

    def test_wrong_password_still_says_invalid_credentials(self):
        # The expiry check runs AFTER the password check, so it leaks nothing
        # to a wrong-password caller.
        user = _mock_user(
            check_password=lambda _pw: False,
            temp_password_expires_at=timezone.now() - timedelta(hours=1),
        )
        with self.assertRaises(Exception) as cm:
            _validate(user)
        self.assertIn("invalid credentials", str(cm.exception).lower())

    def test_unflagged_user_ignores_expiry(self):
        user = _mock_user(
            must_change_password=False,
            temp_password_expires_at=timezone.now() - timedelta(hours=1),
        )
        attrs = _validate(user)
        self.assertIs(attrs["user"], user)


class MustChangePasswordMiddlewareTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self._ok = SimpleNamespace(status_code=200)
        self.middleware = MustChangePasswordMiddleware(lambda req: self._ok)

    def _call(self, path, flag=True, authenticated=True):
        req = self.factory.get(path)
        req.user = SimpleNamespace(
            is_authenticated=authenticated, must_change_password=flag
        )
        return self.middleware(req)

    def test_api_path_blocked_for_flagged_user(self):
        resp = self._call("/api/owner/staff/")
        self.assertEqual(resp.status_code, 403)
        # Plain JsonResponse has no .json() (that is a test-client Response).
        self.assertEqual(json.loads(resp.content)["code"], "must_change_password")

    def test_change_password_allowed(self):
        self.assertEqual(self._call("/api/staff/change-password/").status_code, 200)

    def test_logout_and_session_allowed(self):
        self.assertEqual(self._call("/api/logout/").status_code, 200)
        self.assertEqual(self._call("/api/session/").status_code, 200)

    def test_admin_blocked(self):
        self.assertEqual(self._call("/admin/").status_code, 403)

    def test_spa_shell_not_gated(self):
        self.assertEqual(self._call("/signin").status_code, 200)
        self.assertEqual(self._call("/menu/demo").status_code, 200)

    def test_unflagged_user_passes(self):
        self.assertEqual(self._call("/api/owner/staff/", flag=False).status_code, 200)

    def test_anonymous_passes(self):
        self.assertEqual(
            self._call("/api/owner/staff/", authenticated=False).status_code, 200
        )


# ════════════════════════════════════════════════════════════════════════════════
# DB-backed tests (skip locally when Postgres is unavailable)
# ════════════════════════════════════════════════════════════════════════════════


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class TempPasswordResetAndChangeTests(TestCase):
    """A self-set password (reset or change-password) clears the flag + expiry."""

    def setUp(self):
        cache.clear()
        self.client = APIClient(SERVER_NAME=_PUBLIC_HOST)
        from accounts.models import PasswordResetToken, User

        self.user = User.objects.create_user(
            username="jeanr13",
            email="jean@demo.com",
            password="TempPass123!",
            must_change_password=True,
            temp_password_expires_at=timezone.now() - timedelta(hours=1),
        )
        self.token = PasswordResetToken.issue(self.user)

    def test_reset_clears_flag_and_expiry_then_new_password_logs_in(self):
        resp = self.client.post(
            "/api/password-reset/confirm/",
            {"token": self.token.token, "password": "Str0ngNewPass!9"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.user.refresh_from_db()
        self.assertFalse(self.user.must_change_password)
        self.assertIsNone(self.user.temp_password_expires_at)
        # The new password logs in — the expired temp password no longer blocks.
        resp = self.client.post(
            "/api/login/",
            {"identifier": "jean@demo.com", "password": "Str0ngNewPass!9"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_change_password_clears_flag_and_expiry(self):
        from accounts.views import StaffChangePasswordView

        factory = APIRequestFactory()
        req = factory.post(
            "/api/staff/change-password/",
            {
                "current_password": "TempPass123!",
                "new_password": "Str0ngNewPass!9",
            },
            format="json",
        )
        req.user = self.user
        with patch("accounts.views._update_session_auth_hash"):
            resp = StaffChangePasswordView.as_view()(req)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.user.refresh_from_db()
        self.assertFalse(self.user.must_change_password)
        self.assertIsNone(self.user.temp_password_expires_at)
