"""Heavy42 B: platform flash-sale text lanes (next61-B residual).

Promo name/description/code refuse over-length (heavy41-B/next61-B),
but the platform flash-sale sibling had no length/blank/null guard:
name max_length=100 / description max_length=300 reached the
varchar columns unchecked (DataError 500 on Postgres), a
whitespace-only name created a blank-named platform discount, an
explicit null description hit the NOT NULL column, and a PATCH
null active_from/active_until crashed parse_datetime (500).
"""
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory

from accounts.models import User
from accounts.views import AdminFlashSaleDetailView, AdminFlashSaleListCreateView


def _admin():
    u = MagicMock()
    u.__class__ = User
    u.is_authenticated = True
    u.is_platform_admin = True
    u.is_superuser = True
    u.is_staff = True
    u.role = User.Roles.TENANT_OWNER
    u.Roles = User.Roles
    u.tenant_id = None
    return u


def _make_fs():
    fs = MagicMock()
    fs.id = 7
    fs.name = "Summer Sale"
    fs.description = "old"
    fs.discount_value = Decimal("15.00")
    fs.active_from.isoformat.return_value = "2026-06-01T00:00:00+00:00"
    fs.active_until.isoformat.return_value = "2026-06-30T23:59:59+00:00"
    fs.is_active = True
    fs.max_redemptions = None
    fs.redemption_count = 0
    fs.created_at.isoformat.return_value = "2026-05-01T00:00:00+00:00"
    fs.is_live.return_value = True
    return fs


def _ctx(mock_ctx):
    mock_ctx.return_value.__enter__ = lambda s: None
    mock_ctx.return_value.__exit__ = lambda s, *a: None


BASE = {
    "name": "Sale",
    "discount_value": "10",
    "active_from": "2026-06-01T00:00:00Z",
    "active_until": "2026-06-30T23:59:59Z",
}


class FlashSaleTextLaneTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()

    def _post(self, data):
        req = self.factory.post("/api/admin/flash-sales/", data, format="json")
        req.user = _admin()
        with patch("accounts.models.PlatformFlashSale") as mock_fs, patch(
            "django_tenants.utils.schema_context"
        ) as mock_ctx:
            _ctx(mock_ctx)
            mock_fs.objects.create.return_value = _make_fs()
            resp = AdminFlashSaleListCreateView.as_view()(req)
        return resp, mock_fs

    def _patch(self, data):
        fs = _make_fs()
        req = self.factory.patch("/api/admin/flash-sales/7/", data, format="json")
        req.user = _admin()
        with patch("accounts.models.PlatformFlashSale") as mock_fs, patch(
            "django_tenants.utils.schema_context"
        ) as mock_ctx, patch("accounts.views.log_admin_action"):
            _ctx(mock_ctx)
            mock_fs.objects.get.return_value = fs
            resp = AdminFlashSaleDetailView.as_view()(req, fs_id=7)
        return resp, fs

    def test_post_overlong_name_or_description_refused(self):
        for field, value in (("name", "x" * 101), ("description", "y" * 301)):
            with self.subTest(field=field):
                resp, mock_fs = self._post({**BASE, field: value})
                self.assertEqual(resp.status_code, 400)
                self.assertEqual(resp.data.get("code"), "text_too_long")
                mock_fs.objects.create.assert_not_called()

    def test_post_blank_name_refused(self):
        resp, mock_fs = self._post({**BASE, "name": "   "})
        self.assertEqual(resp.status_code, 400)
        mock_fs.objects.create.assert_not_called()

    def test_post_null_description_normalised_and_exact_length_stripped(self):
        resp, mock_fs = self._post(
            {**BASE, "name": "  " + "x" * 100 + "  ",
             "description": "  " + "y" * 300 + "  "}
        )
        self.assertEqual(resp.status_code, 201)
        kwargs = mock_fs.objects.create.call_args.kwargs
        self.assertEqual(kwargs["name"], "x" * 100)
        self.assertEqual(kwargs["description"], "y" * 300)

        resp, mock_fs = self._post({**BASE, "description": None})
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(
            mock_fs.objects.create.call_args.kwargs["description"], "")

    def test_patch_overlong_or_blank_text_refused_saves_nothing(self):
        for data in ({"name": "x" * 101}, {"description": "y" * 301},
                     {"name": "   "}, {"name": None}, {"name": ""}):
            with self.subTest(data=list(data)):
                resp, fs = self._patch(data)
                self.assertEqual(resp.status_code, 400)
                fs.save.assert_not_called()
                self.assertEqual(fs.name, "Summer Sale")
                self.assertEqual(fs.description, "old")

    def test_patch_null_description_clears_and_exact_name_stripped(self):
        resp, fs = self._patch({"description": None})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(fs.description, "")

        resp, fs = self._patch({"name": "  " + "x" * 100 + "  "})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(fs.name, "x" * 100)

    def test_patch_null_window_refused_not_500(self):
        for field in ("active_from", "active_until"):
            with self.subTest(field=field):
                resp, fs = self._patch({field: None})
                self.assertEqual(resp.status_code, 400)
                fs.save.assert_not_called()
