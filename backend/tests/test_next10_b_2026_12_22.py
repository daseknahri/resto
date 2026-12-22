"""Kepoli next10 Track B: bulk-price strict inputs (next9-B residual + fresh).

Bulk-price truncated float category_id/round_to/offset (1.9 -> 1,
repricing the wrong category / page), accepted bool value/category/
offset, silently ignored garbage/negative round_to, and a huge
round_to (or 100% decrease + round_to) rounded the price to 0.00 --
the one-cent floor ran BEFORE rounding. dry_run="false" (string)
previewed instead of applying. Strict parsing, clean 400s, floor
re-applied after rounding. Wallet OFF.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory

from accounts.models import User
from menu.views import DishBulkPriceUpdateView


def _owner():
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_active = True
    u.pk = 10
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_OWNER
    u.tenant_id = 1
    u.effective_perm_edit_menu.return_value = True
    u.Roles = User.Roles
    return u


class BulkPriceStrictTests(SimpleTestCase):
    def _patch(self, body, price="50.00"):
        factory = APIRequestFactory()
        req = factory.patch("/api/owner/dishes/bulk-price/", body, format="json")
        req.user = _owner()
        req.tenant = SimpleNamespace(id=1, slug="demo")
        dish = MagicMock()
        dish.id = 1
        dish.pk = 1
        dish.name = "Tagine"
        dish.price = Decimal(price)
        with patch("menu.views.Dish.objects") as mock_qs:
            chain = mock_qs.filter.return_value.select_related.return_value
            chain.order_by.return_value.__getitem__ = MagicMock(return_value=[dish])
            chain.filter.return_value.order_by.return_value.__getitem__ = \
                MagicMock(return_value=[dish])
            resp = DishBulkPriceUpdateView.as_view()(req)
            return resp, mock_qs, dish

    def test_float_bool_category_refused(self):
        for raw in (1.9, 1.0, True, [1], {"id": 1}):
            with self.subTest(raw=raw):
                resp, mock_qs, _ = self._patch(
                    {"action": "increase_percent", "value": 10, "category_id": raw})
                self.assertEqual(resp.status_code, 400)
                mock_qs.bulk_update.assert_not_called()

    def test_float_bool_garbage_round_to_refused(self):
        for raw in (50.9, True, "abc", -50, 999999, 25):
            with self.subTest(raw=raw):
                resp, mock_qs, _ = self._patch(
                    {"action": "increase_percent", "value": 10, "round_to": raw})
                self.assertEqual(resp.status_code, 400)
                mock_qs.bulk_update.assert_not_called()

    def test_float_bool_offset_refused(self):
        for raw in (0.9, True, [0]):
            with self.subTest(raw=raw):
                resp, mock_qs, _ = self._patch(
                    {"action": "increase_percent", "value": 10, "offset": raw})
                self.assertEqual(resp.status_code, 400)
                mock_qs.bulk_update.assert_not_called()

    def test_bool_value_refused(self):
        resp, mock_qs, _ = self._patch({"action": "increase_flat", "value": True})
        self.assertEqual(resp.status_code, 400)
        mock_qs.bulk_update.assert_not_called()

    def test_non_bool_dry_run_refused(self):
        for raw in ("false", "true", 1, 0):
            with self.subTest(raw=raw):
                resp, mock_qs, _ = self._patch(
                    {"action": "increase_percent", "value": 10, "dry_run": raw})
                self.assertEqual(resp.status_code, 400)
                mock_qs.bulk_update.assert_not_called()

    def test_rounding_never_zeroes_price(self):
        # 100% decrease floors at 0.01, then round_to=500 (5.00) used
        # to round that to 0.00 and persist a free dish.
        resp, _, dish = self._patch(
            {"action": "decrease_percent", "value": 100, "round_to": 500},
            price="50.00")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["items"][0]["new_price"], "0.01")

    def test_valid_shapes_still_work(self):
        resp, _, _ = self._patch(
            {"action": "increase_percent", "value": 10, "category_id": "2",
             "round_to": "50", "offset": "0", "dry_run": True})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["items"][0]["new_price"], "55.00")
