"""Kepoli next11 Track B: bulk strict ids/flags (fresh sibling of
next10 bulk-price) + duplicate accounting.

OwnerOrderBulkStatus int()-truncated order_ids (1.9 confirms order 1,
True confirms order 1) and 500'd on a non-string status;
DishBulkResetAvailability truncated dish_ids the same way;
DishBulkAvailabilityReset bool("false") clear_stock wiped ALL stock
tracking. Strict positive-int ids (digit strings still parse),
non-boolean clear_stock / non-string status clean 400s, duplicate
ids deduped so requested/skipped counts are honest. Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory

from accounts.models import User


def _owner():
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_active = True
    u.pk = 10
    u.id = 10
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_OWNER
    u.tenant_id = 1
    u.effective_perm_edit_menu.return_value = True
    u.Roles = User.Roles
    return u


def _req(path, body):
    req = APIRequestFactory().post(path, body, format="json")
    req.user = _owner()
    req.tenant = SimpleNamespace(id=1, slug="demo")
    return req


class BulkStatusStrictTests(SimpleTestCase):
    def _post(self, body):
        from menu.views import OwnerOrderBulkStatusView

        with patch("menu.views.Order.objects") as orders, \
                patch("menu.views.transaction") as tx:
            tx.atomic.return_value.__enter__ = MagicMock(return_value=None)
            tx.atomic.return_value.__exit__ = MagicMock(return_value=False)
            resp = OwnerOrderBulkStatusView.as_view()(
                _req("/api/owner/orders/bulk-status/", body))
            return resp, orders

    def test_float_bool_ids_and_list_status_400_no_query(self):
        for body in ({"order_ids": [1.9], "status": "confirmed"},
                     {"order_ids": [True], "status": "confirmed"},
                     {"order_ids": ["1.5"], "status": "confirmed"},
                     {"order_ids": [0], "status": "confirmed"},
                     {"order_ids": [-3], "status": "confirmed"},
                     {"order_ids": [1], "status": ["confirmed"]}):
            with self.subTest(body=body):
                resp, orders = self._post(body)
                self.assertEqual(resp.status_code, 400)
                orders.select_for_update.assert_not_called()


class DishBulkStrictTests(SimpleTestCase):
    def test_reset_availability_float_bool_dish_ids_400(self):
        from menu.views import DishBulkResetAvailabilityView

        for ids in ([1.9], [True], ["x"], [0]):
            with self.subTest(ids=ids):
                with patch("menu.views.Dish.objects") as dishes:
                    resp = DishBulkResetAvailabilityView.as_view()(_req(
                        "/api/owner/dishes/bulk-reset-availability/",
                        {"dish_ids": ids}))
                self.assertEqual(resp.status_code, 400)
                dishes.filter.assert_not_called()

    def test_duplicate_dish_ids_requested_counted_once(self):
        from menu.views import DishBulkResetAvailabilityView

        with patch("menu.views.Dish.objects") as dishes:
            dishes.filter.return_value.update.return_value = 1
            resp = DishBulkResetAvailabilityView.as_view()(_req(
                "/api/owner/dishes/bulk-reset-availability/",
                {"dish_ids": [5, 5, "5"]}))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["requested"], 1)

    def test_clear_stock_string_false_400_no_wipe(self):
        from menu.views import DishBulkAvailabilityResetView

        for raw in ("false", "true", 1, [True]):
            with self.subTest(raw=raw):
                with patch("menu.views.Dish.objects") as dishes:
                    resp = DishBulkAvailabilityResetView.as_view()(_req(
                        "/api/owner/dishes/reset-availability/",
                        {"clear_stock": raw}))
                self.assertEqual(resp.status_code, 400)
                dishes.filter.assert_not_called()
