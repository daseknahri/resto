"""Kepoli next83 Track B: staff/owner idempotency truncation belt.

Fresh (next82 B residual): checkout keys refuse non-string/overlong
hard, but the staff append / staff pay / owner mark-paid doors
truncated the client key to 128 chars and the owner-status cache
marker truncated to 64 before lookup/store -- distinct keys sharing
the truncated prefix collapsed into one replay lane, and every door
str()-coerced 123 / ["k"] into a key never typed as text. Non-string
or overlong keys are a hard 400 bad_idempotency_key before any
replay lookup/create now, on all four doors. Plain keys at/under
the cap, empty and absent are unchanged. Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from menu.views import (
    OwnerOrderMarkPaidView,
    OwnerOrderStatusUpdateView,
    StaffAppendOrderItemsView,
    StaffOrderPaymentView,
)

BAD_128 = ("k" * 129, "x" * 128 + "y", 123, ["k"], {"k": 1}, True)
BAD_64 = ("k" * 65, "x" * 64 + "y", 123, ["k"], {"k": 1}, True)


def _req(data):
    return SimpleNamespace(data=data)


def _atomic():
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=None)
    cm.__exit__ = MagicMock(return_value=False)
    return cm


class Next83BAppendTests(SimpleTestCase):
    def _post(self, data):
        view = StaffAppendOrderItemsView()
        order = SimpleNamespace(
            fulfillment_type="table",
            status=next(iter(view._OPEN_STATUSES)),
            payment_status="unpaid")
        with patch("menu.views._can_edit_tenant_order",
                   return_value=True), \
                patch("menu.views._staff_clocked_in",
                      return_value=True), \
                patch("menu.views._pending_confirm_response",
                      return_value=None), \
                patch("menu.views._access_denied_response",
                      return_value=None), \
                patch("menu.views.Order") as mock_order:
            mock_order.FulfillmentType.TABLE = "table"
            mock_order.PaymentStatus.PAID = "paid"
            mock_order.objects.prefetch_related.return_value \
                .filter.return_value.first.return_value = order
            resp = view.post(_req(data), 7)
        return resp

    def test_bad_key_refused(self):
        for key in BAD_128:
            with self.subTest(key=repr(key)[:40]):
                resp = self._post({"idempotency_key": key})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_idempotency_key")

    def test_plain_key_still_proceeds(self):
        for data in ({"idempotency_key": "k" * 128},
                     {"idempotency_key": ""}, {}):
            with self.subTest(data=repr(data)[:40]):
                resp = self._post(data)
                # Reaches items validation -- not refused at belt.
                self.assertEqual(resp.data.get("code"),
                                 "invalid_items")


class Next83BPayTests(SimpleTestCase):
    def _post(self, data):
        with patch("menu.views._can_edit_tenant_order",
                   return_value=True), \
                patch("menu.views._staff_clocked_in",
                      return_value=True), \
                patch("menu.views.transaction") as mock_tx, \
                patch("menu.views.Order") as mock_order:
            mock_tx.atomic.return_value = _atomic()
            mock_order.objects.select_for_update.return_value \
                .prefetch_related.return_value.filter.return_value \
                .first.return_value = None
            resp = StaffOrderPaymentView().post(
                _req({"method": "cash", **data}), 7)
        return resp, mock_order

    def test_bad_key_refused_before_lookup(self):
        for key in BAD_128:
            with self.subTest(key=repr(key)[:40]):
                resp, mock_order = self._post(
                    {"idempotency_key": key})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_idempotency_key")
                mock_order.objects.select_for_update.assert_not_called()

    def test_plain_key_still_proceeds(self):
        for data in ({"idempotency_key": "k" * 128},
                     {"idempotency_key": ""}, {}):
            with self.subTest(data=repr(data)[:40]):
                resp, _mock = self._post(data)
                self.assertEqual(resp.status_code, 404, resp.data)


class Next83BMarkPaidTests(SimpleTestCase):
    def _post(self, data):
        with patch("menu.views._can_edit_tenant_order",
                   return_value=True), \
                patch("menu.views._staff_clocked_in",
                      return_value=True), \
                patch("menu.views._cross_branch_response_for_order_id",
                      return_value=None), \
                patch("menu.views.cache") as mock_cache, \
                patch("menu.views.transaction") as mock_tx, \
                patch("menu.views.Order") as mock_order:
            mock_cache.get.return_value = False
            mock_tx.atomic.return_value = _atomic()
            mock_order.objects.select_for_update.return_value \
                .filter.return_value.first.return_value = None
            resp = OwnerOrderMarkPaidView().post(_req(data), 7)
        return resp, mock_order

    def test_bad_key_refused_before_lookup(self):
        for key in BAD_128:
            with self.subTest(key=repr(key)[:40]):
                resp, mock_order = self._post(
                    {"idempotency_key": key})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_idempotency_key")
                mock_order.objects.select_for_update.assert_not_called()

    def test_plain_key_still_proceeds(self):
        for data in ({"idempotency_key": "k" * 128},
                     {"idempotency_key": ""}, {}):
            with self.subTest(data=repr(data)[:40]):
                resp, _mock = self._post(data)
                self.assertEqual(resp.status_code, 404, resp.data)


class Next83BStatusTests(SimpleTestCase):
    def _patch(self, data):
        with patch("menu.views._can_kitchen", return_value=True), \
                patch("menu.views._is_kitchen_only",
                      return_value=False), \
                patch("menu.views._staff_clocked_in",
                      return_value=True), \
                patch("menu.views._cross_branch_response_for_order_id",
                      return_value=None), \
                patch("menu.views.cache") as mock_cache, \
                patch("menu.views.transaction") as mock_tx, \
                patch("menu.views.Order") as mock_order:
            mock_cache.get.return_value = None
            mock_tx.atomic.return_value = _atomic()
            mock_order.objects.select_for_update.return_value \
                .select_related.return_value.filter.return_value \
                .first.return_value = None
            resp = OwnerOrderStatusUpdateView().patch(
                _req({"status": "confirmed", **data}), 7)
        return resp, mock_order

    def test_bad_key_refused_before_lookup(self):
        for key in BAD_64:
            with self.subTest(key=repr(key)[:40]):
                resp, mock_order = self._patch(
                    {"idempotency_key": key})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_idempotency_key")
                mock_order.objects.select_for_update.assert_not_called()

    def test_plain_key_still_proceeds(self):
        for data in ({"idempotency_key": "k" * 64},
                     {"idempotency_key": ""}, {}):
            with self.subTest(data=repr(data)[:40]):
                resp, _mock = self._patch(data)
                self.assertEqual(resp.status_code, 404, resp.data)
