"""Round 13 group 2 — M-10: MFA_REQUIRED_ROLES enforcement.

- _resolve_mfa_actor: authenticated path, pending-enrollment path, and every
  rejection (stale, no flag, role no longer forced, device already confirmed,
  unknown user, anonymous).
- ActivationView: a role-forced user without a device is NOT logged in by
  activation (same rule as LoginView).
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIRequestFactory

from accounts.mfa_views import MFA_PENDING_TTL_SECONDS, _resolve_mfa_actor
from accounts.views import ActivationView

STRONG_PASSWORD = "Zx9kLmop-42qR"


def _pending_request(pk=9, ts=None, enrollment=True):
    factory = APIRequestFactory()
    req = factory.post("/api/mfa/setup/", {}, format="json")
    req.user = SimpleNamespace(is_authenticated=False)
    req.session = {
        "_mfa_pending_user_id": pk,
        "_mfa_pending_ts": ts if ts is not None else timezone.now().timestamp(),
        "_mfa_enrollment_required": enrollment,
    }
    return req


def _pending_user(role="tenant_owner"):
    user = SimpleNamespace(pk=9, role=role)
    return user


class _DoesNotExist(Exception):
    pass


class ResolveMfaActorTests(SimpleTestCase):
    def _resolve(self, req, *, user=None, device_confirmed=False):
        with patch("accounts.mfa_views.User") as user_cls, patch(
            "accounts.mfa_views.UserTOTPDevice"
        ) as device_cls:
            user_cls.DoesNotExist = _DoesNotExist
            if user is None:
                user_cls.objects.get.side_effect = _DoesNotExist
            else:
                user_cls.objects.get.return_value = user
            device_cls.objects.filter.return_value.exists.return_value = device_confirmed
            return _resolve_mfa_actor(req)

    def test_authenticated_user_resolves(self):
        req = APIRequestFactory().post("/api/mfa/setup/", {}, format="json")
        req.user = SimpleNamespace(is_authenticated=True, pk=5)
        req.session = {}
        user, via_pending = self._resolve(req)
        self.assertEqual(user.pk, 5)
        self.assertFalse(via_pending)

    def test_pending_happy_path_resolves(self):
        req = _pending_request()
        with override_settings(MFA_REQUIRED_ROLES=["tenant_owner"]):
            user, via_pending = self._resolve(req, user=_pending_user())
        self.assertEqual(user.pk, 9)
        self.assertTrue(via_pending)

    def test_pending_stale_ts_rejected(self):
        req = _pending_request(
            ts=timezone.now().timestamp() - (MFA_PENDING_TTL_SECONDS + 60)
        )
        with override_settings(MFA_REQUIRED_ROLES=["tenant_owner"]):
            user, via_pending = self._resolve(req, user=_pending_user())
        self.assertIsNone(user)
        self.assertFalse(via_pending)

    def test_pending_without_enrollment_flag_rejected(self):
        # A verify-style challenge (confirmed device, no enrollment flag) must
        # NOT open the setup/confirm endpoints.
        req = _pending_request(enrollment=False)
        with override_settings(MFA_REQUIRED_ROLES=["tenant_owner"]):
            user, via_pending = self._resolve(req, user=_pending_user())
        self.assertIsNone(user)
        self.assertFalse(via_pending)

    def test_pending_role_no_longer_forced_rejected(self):
        req = _pending_request()
        with override_settings(MFA_REQUIRED_ROLES=["platform_superadmin"]):
            user, via_pending = self._resolve(req, user=_pending_user(role="tenant_owner"))
        self.assertIsNone(user)
        self.assertFalse(via_pending)

    def test_pending_with_confirmed_device_rejected(self):
        req = _pending_request()
        with override_settings(MFA_REQUIRED_ROLES=["tenant_owner"]):
            user, via_pending = self._resolve(
                req, user=_pending_user(), device_confirmed=True
            )
        self.assertIsNone(user)
        self.assertFalse(via_pending)

    def test_pending_unknown_user_rejected(self):
        req = _pending_request()
        with override_settings(MFA_REQUIRED_ROLES=["tenant_owner"]):
            user, via_pending = self._resolve(req, user=None)
        self.assertIsNone(user)
        self.assertFalse(via_pending)

    def test_anonymous_without_pending_rejected(self):
        req = APIRequestFactory().post("/api/mfa/setup/", {}, format="json")
        req.user = SimpleNamespace(is_authenticated=False)
        req.session = {}
        user, via_pending = self._resolve(req)
        self.assertIsNone(user)
        self.assertFalse(via_pending)


class ActivationViewRoleForcedTests(SimpleTestCase):
    """M-10: activation must not log in a role-forced user without a device."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = ActivationView.as_view()
        patcher = patch.object(ActivationView, "throttle_classes", [])
        patcher.start()
        self.addCleanup(patcher.stop)

    def _post(self, user, *, has_mfa, roles):
        request = self.factory.post(
            "/api/activate/",
            {"token": "t", "password": STRONG_PASSWORD},
            format="json",
        )
        request.user = MagicMock(is_authenticated=False)
        with override_settings(MFA_REQUIRED_ROLES=roles), patch(
            "accounts.views.ActivationSerializer"
        ) as serializer_cls, patch(
            "accounts.views.user_has_confirmed_mfa", return_value=has_mfa
        ), patch("accounts.views.login") as login_mock, patch(
            "accounts.views.serialize_user_session", return_value={"id": 1}
        ):
            serializer_cls.return_value.save.return_value = user
            response = self.view(request)
        return response, login_mock

    def test_role_forced_without_device_not_logged_in(self):
        user = MagicMock()
        user.role = "tenant_owner"
        response, login_mock = self._post(
            user, has_mfa=False, roles=["tenant_owner"]
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        login_mock.assert_not_called()
        self.assertTrue(response.data["login_required"])
        self.assertIsNone(response.data["user"])

    def test_role_not_forced_still_logs_in(self):
        user = MagicMock()
        user.role = "tenant_owner"
        response, login_mock = self._post(user, has_mfa=False, roles=[])
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        login_mock.assert_called_once()
        self.assertEqual(response.data["user"], {"id": 1})
