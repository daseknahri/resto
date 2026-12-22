"""Kepoli next14 Track B: flash-sale strictness + transfer/merge ids.

Fresh: AdminFlashSale create/patch bool()-coerced is_active
("false" put a platform-wide discount LIVE), stored list
name/description as "['x']", and parse_datetime(non-string) 500'd.
Strict bool/text/datetime-text, 400 before any create/save.
Carried (merge/transfer lane): StaffMergeOrdersView /
StaffTransferItemsView int()-truncated src/dest/item ids
(1.9/True merged/transferred order/item 1 -- the wrong tab's food
and discounts moved). Strict positive-int ids (digit strings still
parse), 400 before any lock/query.
Wallet OFF.
"""
from datetime import datetime, timezone as dt_timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory, force_authenticate


def _admin():
    return SimpleNamespace(
        is_authenticated=True, is_superuser=True, is_staff=True,
        is_platform_admin=True, id=1, pk=1)


def _noop_ctx(*a, **k):
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=None)
    cm.__exit__ = MagicMock(return_value=False)
    return cm


def _fs():
    now = datetime(2026, 12, 22, tzinfo=dt_timezone.utc)
    return SimpleNamespace(
        id=3, name="Sale", description="", discount_value=Decimal("20"),
        active_from=now, active_until=now, is_active=True,
        is_live=lambda: True, max_redemptions=None, redemption_count=0,
        created_at=now, save=MagicMock())


class FlashSaleStrictTests(SimpleTestCase):
    _BASE = {"name": "Sale", "discount_value": "20",
             "active_from": "2026-12-22T00:00:00Z",
             "active_until": "2026-12-29T00:00:00Z"}

    def _post(self, data):
        from accounts.views import AdminFlashSaleListCreateView

        req = APIRequestFactory().post(
            "/api/admin/flash-sales/", data, format="json")
        force_authenticate(req, user=_admin())
        with patch("accounts.models.PlatformFlashSale") as fs_m, \
                patch("django_tenants.utils.schema_context", _noop_ctx), \
                patch("accounts.views.log_admin_action"), \
                patch("accounts.views._bust_public_list_cache"):
            fs_m.objects.create.return_value = _fs()
            resp = AdminFlashSaleListCreateView.as_view()(req)
        return resp, fs_m

    def test_create_coercions_400_no_create(self):
        for extra in (
            {"is_active": "false"},
            {"is_active": 0},
            {"name": ["Sale"]},
            {"description": ["x"]},
            {"active_from": 123},
            {"active_until": ["2026-12-29"]},
        ):
            with self.subTest(extra=extra):
                resp, fs_m = self._post({**self._BASE, **extra})
                self.assertEqual(resp.status_code, 400)
                fs_m.objects.create.assert_not_called()

    def test_create_valid_still_works(self):
        resp, fs_m = self._post({**self._BASE, "is_active": False})
        self.assertEqual(resp.status_code, 201)
        self.assertFalse(fs_m.objects.create.call_args.kwargs["is_active"])

    def _patch(self, data):
        from accounts.views import AdminFlashSaleDetailView

        fs = _fs()
        req = APIRequestFactory().patch(
            "/api/admin/flash-sales/3/", data, format="json")
        force_authenticate(req, user=_admin())
        with patch("accounts.models.PlatformFlashSale") as fs_m, \
                patch("django_tenants.utils.schema_context", _noop_ctx), \
                patch("accounts.views.log_admin_action"), \
                patch("accounts.views._bust_public_list_cache"):
            fs_m.objects.get.return_value = fs
            resp = AdminFlashSaleDetailView.as_view()(req, fs_id=3)
        return resp, fs

    def test_patch_coercions_400_no_save(self):
        for data in (
            {"is_active": "false"},
            {"is_active": 1},
            {"name": ["Sale"]},
            {"description": ["x"]},
            {"active_from": 123},
        ):
            with self.subTest(data=data):
                resp, fs = self._patch(data)
                self.assertEqual(resp.status_code, 400)
                fs.save.assert_not_called()
                self.assertTrue(fs.is_active)

    def test_patch_valid_still_works(self):
        resp, fs = self._patch({"is_active": False, "name": "New"})
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(fs.is_active)
        self.assertEqual(fs.name, "New")


class TransferMergeIdStrictTests(SimpleTestCase):
    def _staff(self):
        return SimpleNamespace(
            is_authenticated=True, is_superuser=False, is_staff=True,
            is_platform_admin=False, id=2, pk=2)

    def _merge(self, data):
        from menu.views import StaffMergeOrdersView

        req = APIRequestFactory().post(
            "/api/staff/orders/2/merge/", data, format="json")
        force_authenticate(req, user=self._staff())
        with patch("menu.views._can_edit_tenant_order",
                   return_value=True), \
                patch("menu.views._staff_clocked_in", return_value=True), \
                patch("menu.views.Order.objects") as om, \
                patch("django.db.transaction.atomic", _noop_ctx):
            om.select_for_update.return_value.prefetch_related \
                .return_value.filter.return_value.order_by.return_value = []
            resp = StaffMergeOrdersView.as_view()(req, dest_order_id=2)
        return resp, om

    def _transfer(self, data):
        from menu.views import StaffTransferItemsView

        req = APIRequestFactory().post(
            "/api/staff/orders/1/transfer-items/", data, format="json")
        force_authenticate(req, user=self._staff())
        with patch("menu.views._can_edit_tenant_order",
                   return_value=True), \
                patch("menu.views._staff_clocked_in", return_value=True), \
                patch("menu.views.Order.objects") as om, \
                patch("django.db.transaction.atomic", _noop_ctx):
            om.select_for_update.return_value.prefetch_related \
                .return_value.filter.return_value.order_by.return_value = []
            resp = StaffTransferItemsView.as_view()(req, src_order_id=1)
        return resp, om

    def test_merge_truncated_src_id_400_no_lock(self):
        for bad in (1.9, True, "1.9", [1], -1):
            with self.subTest(bad=bad):
                resp, om = self._merge({"src_order_id": bad})
                self.assertEqual(resp.status_code, 400)
                om.select_for_update.assert_not_called()

    def test_transfer_truncated_ids_400_no_lock(self):
        for data in (
            {"item_ids": [10], "dest_order_id": 1.9},
            {"item_ids": [10], "dest_order_id": True},
            {"item_ids": [1.9], "dest_order_id": 2},
            {"item_ids": [True], "dest_order_id": 2},
            {"item_ids": ["1.9"], "dest_order_id": 2},
        ):
            with self.subTest(data=data):
                resp, om = self._transfer(data)
                self.assertEqual(resp.status_code, 400)
                om.select_for_update.assert_not_called()

    def test_digit_string_ids_still_parse(self):
        # Valid ids reach the lock query (404: mocked empty lock set).
        resp, om = self._merge({"src_order_id": "1"})
        self.assertEqual(resp.status_code, 404)
        om.select_for_update.assert_called()
        resp, om = self._transfer(
            {"item_ids": ["10"], "dest_order_id": "2"})
        self.assertEqual(resp.status_code, 404)
        om.select_for_update.assert_called()
