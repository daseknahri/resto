"""R13-G4 M-21/C-2 parity tests (no DB): push-subscribe scoping, upload
single-source, shared no-show guard, shared cash-out error body."""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.db import IntegrityError
from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.delivery_service import job_noshow_paid
from accounts.driver_service import CashoutError, cashout_error_payload
from accounts.models import Customer, DeliveryJob
from accounts.views import CustomerPushSubscribeView
from menu.views import OwnerPushSubscribeView


def _owner_user(user_id=42):
    from accounts.models import User

    u = MagicMock(spec=User)
    u.id = user_id
    u.pk = user_id
    u.is_authenticated = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_OWNER
    u.tenant_id = 10
    u.Roles = User.Roles
    return u


class OwnerPushSubscribeScopeTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerPushSubscribeView.as_view()

    def _post(self, data, user_id=42):
        req = self.factory.post("/api/owner/push-subscribe/", data, format="json")
        req.user = _owner_user(user_id)
        req.tenant = SimpleNamespace(id=10)
        return self.view(req)

    def test_upsert_scoped_on_user_and_endpoint(self):
        with patch("menu.models.PushSubscription") as mock_ps:
            mock_ps.objects.filter.return_value.exclude.return_value.count.return_value = 0
            mock_ps.objects.update_or_create.return_value = (MagicMock(), True)
            resp = self._post({"endpoint": "https://push.example/x", "p256dh": "k", "auth": "a"})
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        _, kwargs = mock_ps.objects.update_or_create.call_args
        self.assertEqual(kwargs["user_id"], 42)
        self.assertEqual(kwargs["endpoint"], "https://push.example/x")

    def test_foreign_endpoint_conflicts_409_not_500(self):
        with patch("menu.models.PushSubscription") as mock_ps:
            mock_ps.objects.filter.return_value.exclude.return_value.count.return_value = 0
            mock_ps.objects.update_or_create.side_effect = IntegrityError("dup")
            resp = self._post({"endpoint": "https://push.example/x", "p256dh": "k", "auth": "a"})
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "endpoint_conflict")

    def test_delete_scoped_to_own_user(self):
        with patch("menu.models.PushSubscription") as mock_ps:
            mock_ps.objects.filter.return_value.delete.return_value = (1, {})
            req = self.factory.delete(
                "/api/owner/push-subscribe/", {"endpoint": "https://push.example/x"}, format="json"
            )
            req.user = _owner_user(42)
            req.tenant = SimpleNamespace(id=10)
            resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_204_NO_CONTENT)
        mock_ps.objects.filter.assert_called_once_with(endpoint="https://push.example/x", user_id=42)


class CustomerPushSubscribeConflictTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = CustomerPushSubscribeView.as_view()

    def test_foreign_endpoint_conflicts_409_not_500(self):
        with patch("accounts.models.CustomerPushSubscription") as mock_ps:
            mock_ps.objects.filter.return_value.exclude.return_value.count.return_value = 0
            mock_ps.objects.update_or_create.side_effect = IntegrityError("dup")
            req = self.factory.post(
                "/api/customer/push-subscribe/",
                {"endpoint": "https://push.example/x", "p256dh": "k", "auth": "a"},
                format="json",
            )
            req.session = {}
            force_authenticate(req, user=Customer(id=5))
            resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "endpoint_conflict")


class DriverDocUploadBlocklistTests(SimpleTestCase):
    def test_svg_rejected_from_single_source_blocklist(self):
        from accounts.ride_views import _save_driver_doc_image
        from tenancy.api import _BLOCKED_IMAGE_CONTENT_TYPES

        # Guard (C-2): the ride upload path must share tenancy's list, which
        # blocks image/svg — the old ride-local list did not.
        self.assertIn("image/svg", _BLOCKED_IMAGE_CONTENT_TYPES)
        upload = SimpleNamespace(size=100, content_type="image/svg+xml", name="x.svg")
        with self.assertRaises(ValueError):
            _save_driver_doc_image(upload, request=None)

    def test_oversize_rejected_from_single_source_cap(self):
        from accounts.ride_views import _save_driver_doc_image
        from tenancy.api import MAX_UPLOAD_BYTES

        upload = SimpleNamespace(
            size=MAX_UPLOAD_BYTES + 1, content_type="image/png", name="x.png"
        )
        with self.assertRaises(ValueError):
            _save_driver_doc_image(upload, request=None)


class JobNoshowPaidTests(SimpleTestCase):
    def test_resolution_signal_true_without_db_hit(self):
        job = SimpleNamespace(id=7, resolution=DeliveryJob.Resolution.NOSHOW_PAID)
        with patch("accounts.models.WalletTransaction") as mock_wtx:
            self.assertTrue(job_noshow_paid(job))
            mock_wtx.objects.filter.assert_not_called()

    def test_ledger_backstop_true(self):
        job = SimpleNamespace(id=7, resolution=DeliveryJob.Resolution.REDISPATCHED)
        with patch("accounts.models.WalletTransaction") as mock_wtx:
            mock_wtx.objects.filter.return_value.exists.return_value = True
            self.assertTrue(job_noshow_paid(job))
            mock_wtx.objects.filter.assert_called_once_with(idempotency_key="noshow:7")

    def test_neither_false(self):
        job = SimpleNamespace(id=7, resolution=None)
        with patch("accounts.models.WalletTransaction") as mock_wtx:
            mock_wtx.objects.filter.return_value.exists.return_value = False
            self.assertFalse(job_noshow_paid(job))


class PushSubscribeThrottleTests(SimpleTestCase):
    """R13-G4 (L-16): both push-subscribe endpoints carry the shared
    push_subscribe throttle (30/hour)."""

    def test_owner_view_is_throttled(self):
        from menu.throttles import OwnerPushSubscribeThrottle

        self.assertIn(OwnerPushSubscribeThrottle, OwnerPushSubscribeView.throttle_classes)

    def test_customer_view_is_throttled(self):
        from accounts.throttles import CustomerPushSubscribeThrottle

        self.assertIn(
            CustomerPushSubscribeThrottle, CustomerPushSubscribeView.throttle_classes
        )

    def test_push_subscribe_rate_configured(self):
        from django.conf import settings

        self.assertEqual(
            settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]["push_subscribe"],
            "30/hour",
        )


class CashoutErrorPayloadTests(SimpleTestCase):
    def test_cashout_error_keeps_code(self):
        self.assertEqual(
            cashout_error_payload(CashoutError("Expired.", code="expired")),
            {"detail": "Expired.", "code": "expired"},
        )

    def test_plain_error_defaults_code(self):
        self.assertEqual(
            cashout_error_payload(ValueError("boom")),
            {"detail": "boom", "code": "cashout_error"},
        )
