"""H-7: Django admin login requires an MFA-verified session.

MFAAdminMiddleware bounces any authenticated staff user without
session["mfa_verified_at"] to the SPA sign-in; the flag is set only by
MFAVerifyView (login-step proof) and MFAConfirmView (enrollment proof),
and cleared on MFA disable / logout (session flush).

DB-backed (TestCase) — skipped when Postgres is unavailable, same pattern
as test_mfa_totp.py.
"""
import json

import pyotp
import pytest

import _dbprobe

from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from accounts.models import User, UserTOTPDevice

_DB_AVAILABLE = _dbprobe.db_available()

_PUBLIC_HOST = "localhost"


def _reset_throttles():
    cache.clear()


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
@override_settings(
    # Admin HTML renders {% static %} admin CSS; the whitenoise manifest
    # storage has no collected manifest in the test env, so /admin/ renders
    # 500 without this. Plain StaticFilesStorage serves the same files
    # unhashed — the gate under test is the middleware redirect, not static.
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    },
)
class TestAdminMfaGate(TestCase):
    def setUp(self):
        _reset_throttles()
        self.staff = User.objects.create_user(
            username="staff_mfa_h7",
            password="testpass123",
            is_staff=True,
            role=User.Roles.TENANT_STAFF,
        )
        self.secret = pyotp.random_base32()
        UserTOTPDevice.objects.create(
            user=self.staff,
            secret=self.secret,
            confirmed=True,
            confirmed_at=timezone.now(),
        )
        self.client = Client(SERVER_NAME=_PUBLIC_HOST)

    def _login_and_verify(self):
        resp = self.client.post(
            "/api/login/",
            data=json.dumps({"identifier": self.staff.username, "password": "testpass123"}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 202, resp.content[:400])
        code = pyotp.TOTP(self.secret).now()
        resp = self.client.post(
            "/api/mfa/verify/",
            data=json.dumps({"code": code}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200, resp.content[:400])
        return resp

    def test_admin_without_mfa_flag_redirects_to_signin(self):
        self.client.force_login(self.staff)
        resp = self.client.get("/admin/")
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], "/signin?next=%2Fadmin%2F")

    def test_admin_with_mfa_flag_allowed(self):
        self.client.force_login(self.staff)
        session = self.client.session
        session["mfa_verified_at"] = int(timezone.now().timestamp())
        session.save()
        resp = self.client.get("/admin/")
        self.assertEqual(resp.status_code, 200)

    def test_admin_superuser_without_device_redirects(self):
        su = User.objects.create_superuser(
            username="su_mfa_h7", password="testpass123", email="su@example.com"
        )
        self.client.force_login(su)
        resp = self.client.get("/admin/")
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], "/signin?next=%2Fadmin%2F")

    def test_admin_unauthenticated_gets_admin_login(self):
        resp = self.client.get("/admin/")
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(resp["Location"].startswith("/admin/login/"))

    def test_mfa_verify_sets_flag(self):
        self._login_and_verify()
        self.assertIn("mfa_verified_at", self.client.session)
        resp = self.client.get("/admin/")
        self.assertEqual(resp.status_code, 200)

    def test_mfa_confirm_sets_flag(self):
        user = User.objects.create_user(
            username="owner_mfa_h7c",
            password="testpass123",
            is_staff=True,
            role=User.Roles.TENANT_OWNER,
        )
        self.client.force_login(user)
        # M-11 (r13): the authenticated setup path requires the current
        # password (re-auth) before a device secret is issued.
        resp = self.client.post(
            "/api/mfa/setup/",
            data=json.dumps({"password": "testpass123"}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200, resp.content[:400])
        device = UserTOTPDevice.objects.get(user=user)
        code = pyotp.TOTP(device.secret).now()
        resp = self.client.post(
            "/api/mfa/confirm/",
            data=json.dumps({"code": code}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200, resp.content[:400])
        self.assertIn("mfa_verified_at", self.client.session)
        resp = self.client.get("/admin/")
        self.assertEqual(resp.status_code, 200)

    def test_logout_clears_flag(self):
        self._login_and_verify()
        self.assertIn("mfa_verified_at", self.client.session)
        resp = self.client.post("/api/logout/", content_type="application/json")
        self.assertEqual(resp.status_code, 200, resp.content[:400])
        self.assertNotIn("mfa_verified_at", self.client.session)
        resp = self.client.get("/admin/")
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(resp["Location"].startswith("/admin/login/"))

    def test_disable_clears_flag(self):
        # H-7 open flag: disabling MFA must not leave a live MFA-verified
        # session behind.
        self._login_and_verify()
        self.assertIn("mfa_verified_at", self.client.session)
        resp = self.client.post(
            "/api/mfa/disable/",
            data=json.dumps({"password": "testpass123"}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200, resp.content[:400])
        self.assertNotIn("mfa_verified_at", self.client.session)
        resp = self.client.get("/admin/")
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], "/signin?next=%2Fadmin%2F")
