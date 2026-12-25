"""Kepoli next64 Track B: flash-sale opt-in liveness strictness.

Fresh (next63 B residual): owner opt-in only required
is_active=True, so opting into an already-expired or
cap-exhausted sale created the opt-in row and returned
201 "Opted in." for a discount that can never go live.
Refuse a NEW opt-in when the window has ended or the
redemption cap is exhausted; a future window still opts
in (legitimate pre-positioning), and an existing opt-in
retry stays idempotent 200. Wallet OFF.
"""
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIRequestFactory


def _owner():
    from accounts.models import User

    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_OWNER
    u.tenant_id = 1
    u.Roles = User.Roles
    return u


def _fs(*, start_delta, end_delta, max_redemptions=None,
        redemption_count=0):
    now = timezone.now()
    fs = MagicMock()
    fs.id = 3
    fs.is_active = True
    fs.active_from = now + start_delta
    fs.active_until = now + end_delta
    fs.max_redemptions = max_redemptions
    fs.redemption_count = redemption_count
    fs.discount_value = Decimal("15.00")
    fs.is_live.return_value = (
        start_delta <= timedelta(0) <= end_delta
        and not (max_redemptions is not None
                 and redemption_count >= max_redemptions))
    return fs


class Next64BTests(TransactionTestCase):
    def _post(self, fs, created=True):
        from accounts.views import OwnerFlashSaleOptInView

        factory = APIRequestFactory()
        req = factory.post("/api/owner/flash-sales/3/opt-in/")
        req.user = _owner()
        req.tenant = SimpleNamespace(id=1)
        optin = MagicMock()
        with patch("accounts.models.PlatformFlashSale") as mock_fs:
            mock_fs.objects.get.return_value = fs
            with patch(
                    "accounts.models.PlatformFlashSaleOptIn") as mock_opt:
                mock_opt.objects.get_or_create.return_value = (
                    optin, created)
                with patch(
                        "django_tenants.utils.schema_context") as ctx:
                    ctx.return_value.__enter__ = lambda s: None
                    ctx.return_value.__exit__ = lambda s, *a: None
                    resp = OwnerFlashSaleOptInView.as_view()(req, fs_id=3)
        return resp, optin

    def test_expired_new_optin_refused_and_row_removed(self):
        fs = _fs(start_delta=timedelta(days=-7),
                 end_delta=timedelta(days=-1))
        resp, optin = self._post(fs, created=True)
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data.get("code"), "flash_sale_expired")
        optin.delete.assert_called_once_with()

    def test_cap_exhausted_new_optin_refused(self):
        fs = _fs(start_delta=timedelta(days=-1),
                 end_delta=timedelta(days=7),
                 max_redemptions=10, redemption_count=10)
        resp, optin = self._post(fs, created=True)
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data.get("code"),
                         "flash_sale_cap_exhausted")
        optin.delete.assert_called_once_with()

    def test_future_and_live_optin_still_pass(self):
        for fs in (_fs(start_delta=timedelta(days=1),
                       end_delta=timedelta(days=7)),
                   _fs(start_delta=timedelta(days=-1),
                       end_delta=timedelta(days=7),
                       max_redemptions=10, redemption_count=9)):
            resp, optin = self._post(fs, created=True)
            self.assertEqual(resp.status_code, 201, resp.data)
            optin.delete.assert_not_called()

    def test_existing_optin_retry_stays_idempotent(self):
        fs = _fs(start_delta=timedelta(days=-7),
                 end_delta=timedelta(days=-1))
        resp, optin = self._post(fs, created=False)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertTrue(resp.data["opted_in"])
        optin.delete.assert_not_called()
