"""Kepoli next84 Track B: table-session idempotency truncation belt.

Fresh (next83 B residual): checkout/staff/owner keys refuse
non-string/overlong hard, but both table-session pay doors (staff
pay + guest pay-wallet) truncated the client key to 96 chars and
str()-coerced 123 / ["k"] before pay_session lookup/store --
distinct keys sharing a 96-char prefix collapsed into one replay
lane on a money door. Non-string or overlong keys are a hard 400
bad_idempotency_key before pay_session now, on both doors. Plain
keys at/under the cap, empty and absent are unchanged. Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from menu.table_session_views import (
    GuestTableSessionActionView,
    StaffTableSessionPayView,
)

BAD = ("k" * 97, "x" * 96 + "y", 123, ["k"], {"k": 1}, True)


class Next84BStaffPayTests(SimpleTestCase):
    def _post(self, data):
        session = SimpleNamespace(
            table=SimpleNamespace(), refresh_from_db=MagicMock())
        req = SimpleNamespace(
            data={"method": "cash", **data},
            user=SimpleNamespace(id=5, name="Waiter"), tenant=None)
        with patch("menu.table_session_views._staff_gate",
                   return_value=None), \
                patch("menu.table_session_views._get_session",
                      return_value=session), \
                patch("menu.table_session_views._table_denied",
                      return_value=None), \
                patch("menu.table_session_views.svc.pay_session",
                      return_value=(SimpleNamespace(pk=1), None)) \
                as mock_pay, \
                patch("menu.table_session_views.svc.session_payload",
                      return_value={}):
            resp = StaffTableSessionPayView().post(req, 7)
        return resp, mock_pay

    def test_bad_key_refused_before_pay(self):
        for key in BAD:
            with self.subTest(key=repr(key)[:40]):
                resp, mock_pay = self._post(
                    {"idempotency_key": key})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_idempotency_key")
                mock_pay.assert_not_called()

    def test_plain_key_still_proceeds(self):
        for data, expect in (({"idempotency_key": "k" * 96},
                              "k" * 96),
                             ({"idempotency_key": ""}, None),
                             ({}, None)):
            with self.subTest(data=repr(data)[:40]):
                resp, mock_pay = self._post(data)
                self.assertEqual(resp.status_code, 201, resp.data)
                self.assertEqual(
                    mock_pay.call_args.kwargs["idempotency_key"],
                    expect)


class Next84BGuestPayTests(SimpleTestCase):
    def _post(self, data):
        session = SimpleNamespace(refresh_from_db=MagicMock())
        req = SimpleNamespace(data=data, tenant=None)
        with patch("menu.table_session_views.TableLink") \
                as mock_table, \
                patch("menu.table_session_views.svc"
                      ".live_session_for_table",
                      return_value=session), \
                patch("menu.table_session_views.customer_or_none",
                      return_value=SimpleNamespace(pk=9)), \
                patch("menu.table_session_views._guest_participant",
                      return_value=SimpleNamespace()), \
                patch("menu.table_session_views.svc.pay_session",
                      return_value=(SimpleNamespace(pk=2), None)) \
                as mock_pay, \
                patch("menu.table_session_views.svc"
                      ".guest_session_payload", return_value={}):
            mock_table.objects.filter.return_value.first \
                .return_value = SimpleNamespace(pk=3)
            resp = GuestTableSessionActionView().post(
                req, "table-1", "pay-wallet")
        return resp, mock_pay

    def test_bad_key_refused_before_pay(self):
        for key in BAD:
            with self.subTest(key=repr(key)[:40]):
                resp, mock_pay = self._post(
                    {"idempotency_key": key})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_idempotency_key")
                mock_pay.assert_not_called()

    def test_plain_key_still_proceeds(self):
        for data, expect in (({"idempotency_key": "k" * 96},
                              "k" * 96),
                             ({"idempotency_key": ""}, None),
                             ({}, None)):
            with self.subTest(data=repr(data)[:40]):
                resp, mock_pay = self._post(data)
                self.assertEqual(resp.status_code, 201, resp.data)
                self.assertEqual(
                    mock_pay.call_args.kwargs["idempotency_key"],
                    expect)
