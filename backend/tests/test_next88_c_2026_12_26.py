"""Kepoli next88 Track C: driver cash/reason strictness.

Fresh hunt (next87 C residuals were pinned deliberate splits,
not re-litigated): DriverJobStatusUpdate cash_collected was
Decimal(str(...)) + quantize -- respelled text ("1_0"/"1e1")
and sub-cent amounts (10.015 -> 10.02) recorded cash the
driver never typed, feeding the short-cash/PAID settlement.
The audited reason notes (failure_note / return_reason /
reason / cash_short_reason) and the admin reject/suspend
reason truncated [:300] instead of refusing. Plain exact-2dp
cash and real text within cap only now, refused before the
row lock / any mutation; fitting/absent unchanged, FE sends
plain cash text. Wallet OFF.
"""
from types import SimpleNamespace

from django.test import TransactionTestCase

from accounts.models import Customer
from accounts.views import (
    AdminDriverApprovalView,
    DriverJobStatusUpdateView,
)


class Next88CDriverStatusTests(TransactionTestCase):
    def _patch(self, data):
        req = SimpleNamespace(
            data=data, FILES={},
            user=Customer(id=5, is_driver=True))
        return DriverJobStatusUpdateView().patch(req, 999999)

    def test_cash_collected_respelled_or_subcent_refused(self):
        for value in ("1_0", "1e1", "10.015", "١٠", 10.015):
            with self.subTest(value=repr(value)):
                resp = self._patch(
                    {"status": "delivered",
                     "cash_collected": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_cash_collected")

    def test_cash_collected_plain_proceeds(self):
        for value in ("85", "85.00", 85, "0"):
            with self.subTest(value=repr(value)):
                resp = self._patch(
                    {"status": "delivered",
                     "cash_collected": value})
                # Past the cash belt: unknown job refuses.
                self.assertEqual(resp.status_code, 404, resp.data)

    def test_reason_notes_overlong_refused(self):
        for key in ("failure_note", "return_reason", "reason",
                    "cash_short_reason"):
            with self.subTest(key=key):
                resp = self._patch(
                    {"status": "failed", key: "x" * 301})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 f"bad_{key}")

    def test_reason_notes_exact_cap_proceeds(self):
        resp = self._patch(
            {"status": "failed", "failure_note": "x" * 300})
        self.assertEqual(resp.status_code, 404, resp.data)


class Next88CAdminApprovalTests(TransactionTestCase):
    def test_reject_reason_overlong_refused(self):
        req = SimpleNamespace(
            data={"reason": "x" * 301},
            path="/api/admin/drivers/999999/reject/",
            user=SimpleNamespace(id=5))
        resp = AdminDriverApprovalView().post(req, 999999)
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data.get("code"), "bad_reason")

    def test_reject_reason_fitting_proceeds(self):
        req = SimpleNamespace(
            data={"reason": "x" * 300},
            path="/api/admin/drivers/999999/reject/",
            user=SimpleNamespace(id=5))
        resp = AdminDriverApprovalView().post(req, 999999)
        self.assertEqual(resp.status_code, 404, resp.data)
