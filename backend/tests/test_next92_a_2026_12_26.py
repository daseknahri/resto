"""Kepoli next92 Track A: ETA + reschedule belts.

Residual (next91 A): estimated_ready_minutes int() fallback/
clamp on the owner status door (True read as 1, 4.9 as 4,
"1_0" as 10, garbage/negative silently cleared the ETA, huge
values overflowed the ready-by anchor) and reschedule
scheduled_for str()-coerce. Fresh same door: non-string
status crashed .strip() (kitchen-only + reschedule combo
check) as a 500. Plain ETA 0..180 (FE max) / real text
scheduled_for only now, refused before any lookup/mutation;
absent/null/empty ETA keeps clear/unchanged semantics.
Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TransactionTestCase

from menu.views import OwnerOrderStatusUpdateView


class Next92AStatusTests(TransactionTestCase):
    def _patch(self, data, kitchen_only=False):
        req = SimpleNamespace(
            data=data, user=SimpleNamespace(id=5), tenant=None)
        with patch("menu.views._can_kitchen", return_value=True), \
                patch("menu.views._is_kitchen_only",
                      return_value=kitchen_only), \
                patch("menu.views._staff_clocked_in",
                      return_value=True), \
                patch("menu.views._cross_branch_response_for_order_id",
                      return_value=None), \
                patch("menu.views.transaction") as mock_tx, \
                patch("menu.views.Order") as mock_order:
            mock_tx.atomic.return_value.__enter__.return_value = None
            mock_tx.atomic.return_value.__exit__.return_value = False
            mock_order.objects.select_for_update.return_value \
                .select_related.return_value.filter.return_value \
                .first.return_value = None
            mock_order.objects.select_for_update.return_value \
                .filter.return_value.first.return_value = None
            return OwnerOrderStatusUpdateView().patch(req, 999999)

    def test_eta_garbage_refused(self):
        for value in ("not-a-number", True, 4.9, "1_0", "+15",
                      "١٥", -5, 181, 999999, [15], {"m": 15}):
            with self.subTest(value=repr(value)):
                resp = self._patch(
                    {"estimated_ready_minutes": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(
                    resp.data.get("code"),
                    "bad_estimated_ready_minutes")

    def test_eta_fitting_proceeds(self):
        for value in (0, 15, 180, "30", "", None):
            with self.subTest(value=repr(value)):
                resp = self._patch(
                    {"estimated_ready_minutes": value})
                self.assertEqual(resp.status_code, 404, resp.data)

    def test_reschedule_scheduled_for_nonstring_refused(self):
        for value in (123, True, ["2027-01-01T10:00:00+00:00"],
                      {"at": "2027-01-01"}):
            with self.subTest(value=repr(value)):
                resp = self._patch({"scheduled_for": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_request")

    def test_reschedule_fitting_proceeds(self):
        resp = self._patch(
            {"scheduled_for": "2027-01-01T10:00:00+00:00"})
        self.assertEqual(resp.status_code, 404, resp.data)

    def test_nonstring_status_no_500(self):
        resp = self._patch(
            {"status": 123,
             "scheduled_for": "2027-01-01T10:00:00+00:00"})
        self.assertEqual(resp.status_code, 404, resp.data)
        resp = self._patch({"status": 123}, kitchen_only=True)
        self.assertEqual(resp.status_code, 403, resp.data)
        self.assertEqual(resp.data.get("code"),
                         "kitchen_forbidden_transition")
