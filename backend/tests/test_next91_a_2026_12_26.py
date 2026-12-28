"""Kepoli next91 Track A: cancel/owner note + drawer + waitlist.

Residual (next90 A): owner cancel_note str()-coerced/truncated
[:300], drawer pay-in/out reason truncated [:200], public
waitlist name/phone/email/notes str()-coerced/truncated and
party_size int() fallback/clamp (True read as 1, 4.9 as 4,
"1_0" as 10, garbage silently 1, 999999 clamped 100). Fresh
same status door: owner_note str()-coerced/truncated [:500].
Real text within cap / plain party_size only now, refused
before any lookup/mutation; absent/fitting unchanged.
Wallet OFF.
"""
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TransactionTestCase
from django.utils import timezone

from menu.views import (
    DrawerTransactionView,
    OwnerOrderStatusUpdateView,
    WaitlistJoinView,
)


class Next91AStatusNoteTests(TransactionTestCase):
    def _patch(self, data):
        req = SimpleNamespace(
            data=data, user=SimpleNamespace(id=5), tenant=None)
        with patch("menu.views._can_kitchen", return_value=True), \
                patch("menu.views._is_kitchen_only",
                      return_value=False), \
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
            return OwnerOrderStatusUpdateView().patch(req, 999999)

    def test_cancel_note_overlong_or_nonstring_refused(self):
        for value in ("x" * 301, 123, True, ["late"]):
            with self.subTest(value=repr(value)[:20]):
                resp = self._patch(
                    {"status": "cancelled", "cancel_note": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_cancel_note")

    def test_owner_note_overlong_or_nonstring_refused(self):
        for value in ("x" * 501, 123, True, ["vip"]):
            with self.subTest(value=repr(value)[:20]):
                resp = self._patch({"owner_note": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_owner_note")

    def test_fitting_notes_proceed(self):
        resp = self._patch({"cancel_note": "x" * 300,
                            "owner_note": "x" * 500})
        self.assertEqual(resp.status_code, 404, resp.data)


class Next91ADrawerTests(TransactionTestCase):
    def _post(self, data):
        req = SimpleNamespace(
            data=data, user=SimpleNamespace(id=5))
        with patch("menu.views.DrawerSession") as mock_session:
            mock_session.objects.filter.return_value \
                .order_by.return_value.first.return_value = None
            mock_session.Status.OPEN = "open"
            return DrawerTransactionView().post(req)

    def test_reason_overlong_refused(self):
        resp = self._post({"kind": "pay_out", "amount": "10.00",
                           "reason": "x" * 201})
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data.get("code"), "bad_reason")

    def test_reason_fitting_proceeds(self):
        resp = self._post({"kind": "pay_out", "amount": "10.00",
                           "reason": "x" * 200})
        self.assertEqual(resp.status_code, 404, resp.data)
        self.assertEqual(resp.data.get("code"), "no_open_session")


def _future():
    return (timezone.now() + timedelta(days=1)).isoformat()


class Next91AWaitlistTests(TransactionTestCase):
    def _post(self, data):
        base = {"name": "Alice", "phone": "0612345678",
                "booked_for": _future()}
        base.update(data)
        req = SimpleNamespace(data=base)
        with patch("menu.views.WaitlistEntry") as mock_we:
            mock_we.objects.create.return_value = MagicMock(id=3)
            return WaitlistJoinView().post(req)

    def test_text_overlong_or_nonstring_refused(self):
        cases = (("name", "x" * 151), ("name", ["Alice"]),
                 ("phone", "0" * 51), ("phone", 612345678),
                 ("email", "a" * 243 + "@example.com"),
                 ("email", ["a@example.com"]),
                 ("notes", "x" * 1001), ("notes", ["window"]))
        for field, value in cases:
            with self.subTest(field=field, value=repr(value)[:20]):
                resp = self._post({field: value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 f"bad_{field}")

    def test_party_size_garbage_refused(self):
        for value in ("not-a-number", True, 4.9, "1_0", "+4",
                      "٤", 0, -2, 101, 999999, [4]):
            with self.subTest(value=repr(value)):
                resp = self._post({"party_size": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_party_size")

    def test_booked_for_nonstring_refused(self):
        for value in (123, True, ["tomorrow"]):
            with self.subTest(value=repr(value)):
                resp = self._post({"booked_for": value})
                self.assertEqual(resp.status_code, 400, resp.data)

    def test_fitting_waitlist_proceeds(self):
        resp = self._post({"name": "x" * 150, "phone": "0" * 50,
                           "notes": "x" * 1000, "party_size": 100})
        self.assertEqual(resp.status_code, 201, resp.data)
        resp = self._post({"party_size": "4"})
        self.assertEqual(resp.status_code, 201, resp.data)
        resp = self._post({})
        self.assertEqual(resp.status_code, 201, resp.data)
