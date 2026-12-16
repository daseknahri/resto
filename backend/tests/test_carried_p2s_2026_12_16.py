"""
Carried P2s (queue item 2, 16 Dec 2026) — backend tests.

  - OwnerStaffForceClockOutView  POST /api/owner/staff/<id>/force-clock-out/
    owner closes a staffer's forgotten open shift(s); optional explicit
    clock_out; CAS close; audit log; 404/400 shapes.
  - BE error-code i18n: ProfileSerializer raises carry stable codes and
    config.exceptions surfaces allowlisted codes as code + field_codes
    without changing the legacy {field: [messages]} shape.
  - Stripe charge.refunded / charge.dispute.created: ERROR log on the
    payments channel, 200, NO money movement (clawback policy pending
    the user ruling in the 16 Dec decision prep).

House style: SimpleTestCase + mocks, no real DB.
"""
import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIRequestFactory

from accounts.models import User
from accounts.views import OwnerStaffForceClockOutView


def _owner(tenant_id=1):
    u = MagicMock()
    u.is_authenticated = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.tenant_id = tenant_id
    u.role = User.Roles.TENANT_OWNER
    u.Roles = User.Roles
    return u


def _staff_user(user_id=10):
    return SimpleNamespace(id=user_id)


def _shift(pk=1, clock_in=None, note=""):
    return SimpleNamespace(
        id=pk,
        user_id=10,
        clock_in=clock_in or (timezone.now() - timedelta(hours=30)),
        clock_out=None,
        note=note,
    )


class OwnerForceClockOutTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerStaffForceClockOutView.as_view()

    def _post(self, payload=None, user=None, staff_id=10):
        req = self.factory.post(
            f"/api/owner/staff/{staff_id}/force-clock-out/",
            payload or {},
            format="json",
        )
        req.user = user or _owner()
        req.tenant = SimpleNamespace(id=1)
        return self.view(req, staff_id=staff_id)

    def _patched(self, open_shifts, staff=_staff_user(), update_return=1):
        user_patch = patch("accounts.models.User")
        shift_patch = patch("menu.models.Shift")
        log_patch = patch("accounts.views.log_admin_action")
        mocks = (user_patch.start(), shift_patch.start(), log_patch.start())
        self.addCleanup(user_patch.stop)
        self.addCleanup(shift_patch.stop)
        self.addCleanup(log_patch.stop)
        mock_user, mock_shift, mock_log = mocks
        mock_user.Roles = User.Roles
        mock_user.objects.filter.return_value.first.return_value = staff

        def _filter(**kwargs):
            qs = MagicMock()
            if "user_id" in kwargs:
                qs.order_by.return_value = list(open_shifts)
            else:  # CAS close by id
                qs.update.return_value = update_return
            return qs

        mock_shift.objects.filter.side_effect = _filter
        return mock_user, mock_shift, mock_log

    def test_non_owner_is_403(self):
        u = _owner()
        u.role = User.Roles.TENANT_STAFF
        resp = self._post(user=u)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(resp.data["code"], "forbidden")

    def test_staff_not_in_tenant_is_404(self):
        self._patched([], staff=None)
        resp = self._post()
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(resp.data["code"], "not_found")

    def test_no_open_shift_is_404_not_clocked_in(self):
        self._patched([])
        resp = self._post()
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(resp.data["code"], "not_clocked_in")

    def test_closes_forgotten_shift_at_now(self):
        shift = _shift()
        _, _mock_shift, mock_log = self._patched([shift])
        before = timezone.now()
        resp = self._post()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["staff_id"], 10)
        self.assertEqual(resp.data["shifts_closed"], 1)
        self.assertEqual(resp.data["shift"], {"is_clocked_in": False, "clock_in": None})
        closed_at = datetime.fromisoformat(resp.data["clock_out"])
        self.assertGreaterEqual(closed_at, before)
        mock_log.assert_called_once()
        self.assertEqual(mock_log.call_args.kwargs["action"], "staff_force_clock_out")

    def test_closes_all_duplicate_open_shifts(self):
        shifts = [_shift(pk=1), _shift(pk=2, clock_in=timezone.now() - timedelta(hours=29))]
        self._patched(shifts)
        resp = self._post()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["shifts_closed"], 2)

    def test_explicit_clock_out_is_used(self):
        clock_in = timezone.now() - timedelta(hours=30)
        end = clock_in + timedelta(hours=8)
        self._patched([_shift(clock_in=clock_in)])
        resp = self._post(payload={"clock_out": end.isoformat()})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(datetime.fromisoformat(resp.data["clock_out"]), end)

    def test_future_clock_out_is_400(self):
        self._patched([_shift()])
        future = (timezone.now() + timedelta(hours=2)).isoformat()
        resp = self._post(payload={"clock_out": future})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "invalid_clock_out")

    def test_clock_out_before_clock_in_is_400(self):
        clock_in = timezone.now() - timedelta(hours=2)
        self._patched([_shift(clock_in=clock_in)])
        early = (clock_in - timedelta(hours=1)).isoformat()
        resp = self._post(payload={"clock_out": early})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "invalid_clock_out")

    def test_unparseable_clock_out_is_400(self):
        self._patched([_shift()])
        resp = self._post(payload={"clock_out": "yesterday-ish"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "invalid_clock_out")

    def test_concurrent_self_clock_out_is_404(self):
        # CAS matched 0 rows: the staffer closed it themselves first.
        self._patched([_shift()], update_return=0)
        resp = self._post()
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(resp.data["code"], "not_clocked_in")


class FieldErrorCodeSurfacingTests(SimpleTestCase):
    """config.exceptions: allowlisted codes surface, shape preserved."""

    def _handle(self, exc):
        from config.exceptions import exception_handler

        return exception_handler(exc, {"request": None, "view": None})

    def test_coded_field_error_surfaces_code_and_field_codes(self):
        # Serializer shape: {field: [ErrorDetail]} with the code attached.
        from rest_framework.exceptions import ErrorDetail

        exc = ValidationError(
            {
                "whatsapp": [
                    ErrorDetail(
                        "Add a valid WhatsApp number.",
                        code="whatsapp_required_publish",
                    )
                ]
            }
        )
        resp = self._handle(exc)
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.data["whatsapp"], ["Add a valid WhatsApp number."])
        self.assertEqual(resp.data["code"], "whatsapp_required_publish")
        self.assertEqual(
            resp.data["field_codes"], {"whatsapp": "whatsapp_required_publish"}
        )

    def test_distinct_per_field_codes(self):
        from rest_framework.exceptions import ErrorDetail

        exc = ValidationError(
            {
                "city": ErrorDetail("Add your city.", code="directory_city_required"),
                "lat": ErrorDetail("Set location.", code="directory_location_required"),
            }
        )
        resp = self._handle(exc)
        self.assertEqual(resp.data["field_codes"]["city"], "directory_city_required")
        self.assertEqual(resp.data["field_codes"]["lat"], "directory_location_required")
        self.assertEqual(resp.data["code"], "directory_city_required")

    def test_uncoded_validation_error_body_unchanged(self):
        from rest_framework.exceptions import ErrorDetail

        exc = ValidationError(
            {"name": [ErrorDetail("This field is required.", code="required")]}
        )
        resp = self._handle(exc)
        self.assertEqual(resp.data, {"name": ["This field is required."]})

    def test_builtin_drf_codes_not_surfaced(self):
        from rest_framework.exceptions import ErrorDetail

        exc = ValidationError(
            {"name": [ErrorDetail("Too long.", code="max_length")]}
        )
        resp = self._handle(exc)
        self.assertNotIn("code", resp.data)
        self.assertNotIn("field_codes", resp.data)


class ProfileSerializerErrorCodeTests(SimpleTestCase):
    def _serializer(self):
        from tenancy.serializers import ProfileSerializer

        return ProfileSerializer()

    def test_whatsapp_missing_country_code(self):
        with self.assertRaises(ValidationError) as ctx:
            self._serializer().validate_whatsapp("612345678")
        self.assertEqual(ctx.exception.detail[0].code, "whatsapp_missing_country_code")

    def test_whatsapp_invalid_chars(self):
        with self.assertRaises(ValidationError) as ctx:
            self._serializer().validate_whatsapp("call-me")
        self.assertEqual(ctx.exception.detail[0].code, "whatsapp_invalid_chars")

    def test_phone_too_short(self):
        with self.assertRaises(ValidationError) as ctx:
            self._serializer().validate_phone("123")
        self.assertEqual(ctx.exception.detail[0].code, "phone_too_short")

    def test_valid_whatsapp_passes(self):
        self.assertEqual(
            self._serializer().validate_whatsapp("0612345678"), "0612345678"
        )


_PSP_ON = dict(
    PSP_TOPUP_ENABLED=True,
    PSP_STRIPE_SECRET_KEY="sk_test_dummy",
    PSP_STRIPE_WEBHOOK_SECRET="",
    PSP_SITE_URL="https://example.com",
    DEBUG=True,
)


class StripeRefundDisputeLogTests(SimpleTestCase):
    """Refund/dispute: ERROR log + 200, no money movement (policy pending)."""

    def _post_event(self, event):
        from accounts.views import CustomerTopUpWebhookView

        factory = APIRequestFactory()
        payload = json.dumps(event).encode()
        req = factory.post(
            "/api/customer/topup/webhook/",
            data=payload,
            content_type="application/json",
        )
        with patch.dict("sys.modules", {"stripe": MagicMock()}), patch(
            "accounts.views.payments_logger"
        ) as mock_logger:
            resp = CustomerTopUpWebhookView.as_view()(req)
        return resp, mock_logger

    @override_settings(**_PSP_ON)
    def test_charge_refunded_logs_error_and_200(self):
        resp, mock_logger = self._post_event(
            {
                "id": "evt_1",
                "type": "charge.refunded",
                "data": {
                    "object": {
                        "id": "ch_1",
                        "payment_intent": "pi_1",
                        "amount_refunded": 200000,
                        "currency": "mad",
                    }
                },
            }
        )
        self.assertEqual(resp.status_code, 200)
        mock_logger.error.assert_called_once()
        self.assertIn("TOPUP_REFUND_OR_DISPUTE", mock_logger.error.call_args.args[0])

    @override_settings(**_PSP_ON)
    def test_charge_dispute_created_logs_error_and_200(self):
        resp, mock_logger = self._post_event(
            {
                "id": "evt_2",
                "type": "charge.dispute.created",
                "data": {"object": {"id": "dp_1", "amount": 50000, "currency": "mad"}},
            }
        )
        self.assertEqual(resp.status_code, 200)
        mock_logger.error.assert_called_once()
        self.assertIn("TOPUP_REFUND_OR_DISPUTE", mock_logger.error.call_args.args[0])
