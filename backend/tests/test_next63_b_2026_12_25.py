"""Kepoli next63 Track B: flash-sale window strictness.

Fresh (next62 B residual): active_from/active_until were parsed
with parse_datetime, which accepts naive datetimes and bare
dates (midnight, no offset) -- Django then interprets them in
the server timezone, so a window typed as local time silently
shifts -- and truncates >6 fractional digits. A platform-wide
discount window must carry its offset. Refuse naive/date-only/
over-precise text at create and PATCH; aware ISO still passes.
Wallet OFF.
"""
from datetime import datetime, timezone
from unittest.mock import MagicMock

from django.test import TransactionTestCase


class Next63BTests(TransactionTestCase):
    def test_window_text_strict(self):
        from accounts.views import _strict_flash_sale_datetime

        for bad in ("2026-06-01T00:00:00", "2026-06-01",
                    "2026-06-01 00:00:00+00:00",
                    "2026-06-01T00:00:00.1234567Z",
                    "2026-13-01T00:00:00Z",
                    "2026-06-01T25:00:00Z",
                    "2026-06-01T00:00:00+24:00",
                    "", "tomorrow", None, 123, ["x"], True):
            with self.subTest(value=str(bad)[:32]):
                self.assertIsNone(_strict_flash_sale_datetime(bad))
        self.assertEqual(
            _strict_flash_sale_datetime("2026-06-01T00:00:00Z"),
            datetime(2026, 6, 1, tzinfo=timezone.utc))
        parsed = _strict_flash_sale_datetime(
            "2026-06-01T12:30:00.123456+01:00")
        self.assertIsNotNone(parsed)
        self.assertIsNotNone(parsed.tzinfo)

    def test_create_naive_window_refused_400(self):
        from rest_framework.test import APIRequestFactory

        from accounts.models import User
        from accounts.views import AdminFlashSaleListCreateView

        user = MagicMock()
        user.__class__ = User
        user.is_authenticated = True
        user.is_platform_admin = True
        user.is_superuser = True
        user.is_staff = True
        user.role = User.Roles.TENANT_OWNER
        user.Roles = User.Roles
        user.tenant_id = None
        factory = APIRequestFactory()
        view = AdminFlashSaleListCreateView.as_view()
        for window in ({"active_from": "2026-06-01T00:00:00",
                        "active_until": "2026-06-30T23:59:59Z"},
                       {"active_from": "2026-06-01",
                        "active_until": "2026-06-30"}):
            with self.subTest(window=window):
                req = factory.post(
                    "/api/admin/flash-sales/",
                    {"name": "Sale", "discount_value": "10",
                     **window},
                    format="json")
                req.user = user
                resp = view(req)
                self.assertEqual(resp.status_code, 400, resp.data)
