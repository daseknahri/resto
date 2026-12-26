"""Kepoli next92 Track B: split-preview mode + merge/move pk.

Residual (next91 B): split-preview mode str()-coerced
(falsy garbage silently read as "seat"); merge
target_session_id / move table_id raw pk lanes (True merged
into session 1, "1_0" into 10, garbage text/list 500d in the
pk lookup). Fresh same service: _valid_int int() respelling
(shares/item_ids/customer_id/covers -- "1_0" read as 10,
Arabic-Indic digits, float ids). Real text mode / plain pk
only now, refused before lookup/mutation; absent/null/empty
keeps the seat default / 404. Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TransactionTestCase

from menu.table_session_service import _valid_int
from menu.table_session_views import (
    StaffTableSessionActionView,
    StaffTableSessionSplitView,
)


class Next92BValidIntTests(TransactionTestCase):
    def test_respelled_refused(self):
        for value in ("1_0", "+4", "٤", 4.0, 4.9, True, [4]):
            with self.subTest(value=repr(value)):
                self.assertIsNone(_valid_int(value, 1, 50))

    def test_plain_proceeds(self):
        self.assertEqual(_valid_int(4, 1, 50), 4)
        self.assertEqual(_valid_int("4", 1, 50), 4)
        self.assertEqual(_valid_int(" 4 ", 1, 50), 4)
        self.assertIsNone(_valid_int(0, 1, 50))
        self.assertIsNone(_valid_int(51, 1, 50))


class Next92BSplitPreviewTests(TransactionTestCase):
    def _preview(self, data):
        req = SimpleNamespace(
            data=data, user=SimpleNamespace(id=5), tenant=None)
        session = MagicMock(table=SimpleNamespace())
        with patch("menu.table_session_views._staff_gate",
                   return_value=None), \
                patch("menu.table_session_views._get_session",
                      return_value=session), \
                patch("menu.table_session_views._table_denied",
                      return_value=None), \
                patch("menu.table_session_views.svc") as mock_svc:
            mock_svc.split_preview.return_value = {"mode": "seat"}
            return (StaffTableSessionSplitView()
                    .post(req, 7)), mock_svc

    def test_mode_nonstring_refused(self):
        for value in (["seat"], 123, True, 0, False):
            with self.subTest(value=repr(value)):
                resp, mock_svc = self._preview({"mode": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), "bad_mode")
                mock_svc.split_preview.assert_not_called()

    def test_mode_fitting_proceeds(self):
        for data in ({}, {"mode": None}, {"mode": ""},
                     {"mode": "seat"}, {"mode": "equal",
                                         "shares": 3}):
            with self.subTest(data=repr(data)):
                resp, mock_svc = self._preview(data)
                self.assertEqual(resp.status_code, 200, resp.data)
                mock_svc.split_preview.assert_called_once()


class Next92BMergeMoveTests(TransactionTestCase):
    def _action(self, action, data):
        req = SimpleNamespace(
            data=data, tenant=None,
            user=SimpleNamespace(id=5))
        session = MagicMock(table=SimpleNamespace())
        target = MagicMock(table=SimpleNamespace())
        with patch("menu.table_session_views._staff_gate",
                   return_value=None), \
                patch("menu.table_session_views._get_session",
                      side_effect=[session, target]) as mock_get, \
                patch("menu.table_session_views._table_denied",
                      return_value=None), \
                patch("menu.table_session_views.TableLink") as mock_t, \
                patch("menu.table_session_views.svc") as mock_svc:
            mock_t.objects.filter.return_value \
                .select_related.return_value.first \
                .return_value = target
            mock_svc.merge_sessions.return_value = session
            mock_svc.move_session.return_value = session
            mock_svc.session_payload.return_value = {"id": 7}
            resp = StaffTableSessionActionView().post(
                req, 7, action)
            return resp, mock_svc, mock_get, mock_t

    def test_merge_target_garbage_refused(self):
        for value in (True, 1.0, "1_0", "+8", "٨", "abc",
                      [8], 0, -8):
            with self.subTest(value=repr(value)):
                resp, mock_svc, _, _ = self._action(
                    "merge", {"target_session_id": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(
                    resp.data.get("code"),
                    "bad_target_session_id")
                mock_svc.merge_sessions.assert_not_called()

    def test_merge_target_fitting_proceeds(self):
        for value in (8, "8"):
            with self.subTest(value=repr(value)):
                resp, mock_svc, mock_get, _ = self._action(
                    "merge", {"target_session_id": value})
                self.assertEqual(resp.status_code, 200, resp.data)
                mock_svc.merge_sessions.assert_called_once()
                self.assertEqual(mock_get.call_args_list[1].args,
                                 (8,))

    def test_merge_target_absent_404(self):
        resp, mock_svc, _, _ = self._action("merge", {})
        self.assertEqual(resp.status_code, 404, resp.data)
        mock_svc.merge_sessions.assert_not_called()

    def test_move_table_garbage_refused(self):
        for value in (True, 1.0, "1_0", "+3", "٣", "abc",
                      [3], 0, -3):
            with self.subTest(value=repr(value)):
                resp, mock_svc, _, _ = self._action(
                    "move", {"table_id": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_table_id")
                mock_svc.move_session.assert_not_called()

    def test_move_table_fitting_proceeds(self):
        for value in (3, "3"):
            with self.subTest(value=repr(value)):
                resp, mock_svc, _, mock_t = self._action(
                    "move", {"table_id": value})
                self.assertEqual(resp.status_code, 200, resp.data)
                mock_svc.move_session.assert_called_once()
                self.assertEqual(
                    mock_t.objects.filter.call_args.kwargs,
                    {"pk": 3, "is_active": True})

    def test_move_table_absent_404(self):
        resp, mock_svc, _, _ = self._action("move", {})
        self.assertEqual(resp.status_code, 404, resp.data)
        mock_svc.move_session.assert_not_called()
