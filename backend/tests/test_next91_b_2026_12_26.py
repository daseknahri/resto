"""Kepoli next91 Track B: staff chat + table-session + throttle.

Residual (next90 B): staff chat body str()-coerced/truncated
[:1000]; table-session reason/note/method/split_key str()-
coerce lanes (a list reason/note stored as "['x']", overlong
note/split_key truncated or DB-overflow); waiter throttle
cache key str()-coerced the slug (garbage 123 shared the real
table "123" bucket). Real text within cap only now, refused
before mutation; garbage throttle lanes fall back to IP.
Absent/fitting unchanged. Wallet OFF.
"""
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TransactionTestCase

from menu.chat_views import StaffChatView
from menu.table_session_views import (
    GuestTableSessionActionView,
    StaffRoundConfirmView,
    StaffTableSessionActionView,
    StaffTableSessionPayView,
)
from menu.throttles import WaiterCallThrottle


class Next91BChatTests(TransactionTestCase):
    def _post(self, data):
        req = SimpleNamespace(
            data=data,
            user=SimpleNamespace(
                id=5, get_full_name=lambda: "Amina",
                first_name="Amina", email="amina@example.com"))
        msg = SimpleNamespace(
            id=1, author_name="Amina", body="x" * 1000,
            created_at=datetime(2026, 12, 26, tzinfo=timezone.utc))
        with patch("menu.chat_views.StaffMessage") as mock_msg, \
                patch("menu.chat_views.broadcast"):
            mock_msg.objects.create.return_value = msg
            return StaffChatView().post(req)

    def test_body_overlong_or_nonstring_refused(self):
        for value in ("x" * 1001, 123, True, ["hello"]):
            with self.subTest(value=repr(value)[:20]):
                resp = self._post({"body": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), "bad_body")

    def test_body_fitting_proceeds(self):
        resp = self._post({"body": "x" * 1000})
        self.assertEqual(resp.status_code, 201, resp.data)


class Next91BTableSessionTests(TransactionTestCase):
    def _reject(self, data):
        req = SimpleNamespace(
            data=data, user=SimpleNamespace(id=5), tenant=None)
        order = MagicMock(table_slug="t1", status="cancelled",
                          confirm_state="rejected", session_id=7)
        order.pk = 11
        view = StaffRoundConfirmView()
        view.action = "reject"
        with patch("menu.table_session_views._staff_gate",
                   return_value=None), \
                patch("menu.table_session_views.Order") as mock_o, \
                patch("menu.table_session_views._section_denied",
                      return_value=None), \
                patch("menu.table_session_views._is_owner_safe",
                      return_value=True), \
                patch("menu.table_session_views.svc") as mock_svc:
            mock_o.objects.filter.return_value.first \
                .return_value = order
            return view.post(req, 11), mock_svc

    def test_reject_reason_overlong_or_nonstring_refused(self):
        for value in ("x" * 301, 123, ["prank"]):
            with self.subTest(value=repr(value)[:20]):
                resp, mock_svc = self._reject({"reason": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), "bad_reason")
                mock_svc.reject_round.assert_not_called()

    def test_reject_reason_fitting_proceeds(self):
        resp, mock_svc = self._reject({"reason": "x" * 300})
        self.assertEqual(resp.status_code, 200, resp.data)
        mock_svc.reject_round.assert_called_once()

    def _force_close(self, data):
        req = SimpleNamespace(
            data=data, tenant=None,
            user=SimpleNamespace(
                id=5, is_superuser=False, is_platform_admin=False,
                role="tenant_owner", perm_void=False))
        session = MagicMock(table=SimpleNamespace())
        with patch("menu.table_session_views._staff_gate",
                   return_value=None), \
                patch("menu.table_session_views._get_session",
                      return_value=session), \
                patch("menu.table_session_views._table_denied",
                      return_value=None), \
                patch("menu.table_session_views.svc") as mock_svc:
            mock_svc.force_close.return_value = session
            mock_svc.session_payload.return_value = {"id": 7}
            return (StaffTableSessionActionView()
                    .post(req, 7, "force-close")), mock_svc

    def test_force_close_text_refused(self):
        cases = (({"reason": ["void"], "note": "walked"},
                  "bad_reason"),
                 ({"reason": "void", "note": "x" * 301},
                  "bad_note"),
                 ({"reason": "void", "note": ["walked"]},
                  "bad_note"))
        for data, code in cases:
            with self.subTest(code=code):
                resp, mock_svc = self._force_close(data)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), code)
                mock_svc.force_close.assert_not_called()

    def test_force_close_fitting_proceeds(self):
        resp, mock_svc = self._force_close(
            {"reason": "void", "note": "x" * 300})
        self.assertEqual(resp.status_code, 200, resp.data)
        mock_svc.force_close.assert_called_once()

    def _staff_pay(self, data):
        req = SimpleNamespace(
            data=data, tenant=None,
            user=SimpleNamespace(id=5, name="Amina"))
        session = MagicMock(table=SimpleNamespace())
        session.pk = 7
        with patch("menu.table_session_views._staff_gate",
                   return_value=None), \
                patch("menu.table_session_views._get_session",
                      return_value=session), \
                patch("menu.table_session_views._table_denied",
                      return_value=None), \
                patch("menu.table_session_views.svc") as mock_svc:
            mock_svc.pay_session.return_value = (
                SimpleNamespace(pk=3), {})
            mock_svc.session_payload.return_value = {"id": 7}
            return StaffTableSessionPayView().post(req, 7), mock_svc

    def test_staff_pay_text_lanes_refused(self):
        cases = (({"method": 123}, "bad_method"),
                 ({"method": "cash", "split_mode": ["seat"]},
                  "bad_split_mode"),
                 ({"method": "cash", "split_key": ["seat:1"]},
                  "bad_split_key"),
                 ({"method": "cash", "split_key": "x" * 81},
                  "bad_split_key"),
                 ({"method": "cash", "note": ["paid"]},
                  "bad_note"),
                 ({"method": "cash", "note": "x" * 121},
                  "bad_note"))
        for data, code in cases:
            with self.subTest(code=code, data=repr(data)[:30]):
                resp, mock_svc = self._staff_pay(data)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), code)
                mock_svc.pay_session.assert_not_called()

    def test_staff_pay_fitting_proceeds(self):
        resp, mock_svc = self._staff_pay(
            {"method": "cash", "split_mode": "seat",
             "split_key": "x" * 80, "note": "x" * 120})
        self.assertEqual(resp.status_code, 201, resp.data)
        mock_svc.pay_session.assert_called_once()

    def test_guest_pay_text_lanes_refused(self):
        cases = (({"split_mode": ["seat"]}, "bad_split_mode"),
                 ({"split_key": ["seat:1"]}, "bad_split_key"),
                 ({"split_key": "x" * 81}, "bad_split_key"))
        for data, code in cases:
            with self.subTest(code=code):
                req = SimpleNamespace(data=data, headers={})
                resp = GuestTableSessionActionView().post(
                    req, "t1", "pay-wallet")
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), code)


class Next91BThrottleTests(TransactionTestCase):
    def _key(self, data):
        throttle = WaiterCallThrottle()
        req = SimpleNamespace(data=data, META={})
        with patch("menu.throttles.connection") as mock_conn, \
                patch("menu.throttles._trusted_ident",
                      return_value="1.2.3.4"):
            mock_conn.tenant.schema_name = "tenant_a"
            return throttle.get_cache_key(req, None)

    def test_real_text_slug_keys_table_bucket(self):
        key = self._key({"table": "123"})
        self.assertIn("tbl:tenant_a:123", key)

    def test_garbage_slug_falls_back_to_ip(self):
        for value in (123, True, ["123"]):
            with self.subTest(value=repr(value)):
                key = self._key({"table": value})
                self.assertNotIn("tbl:", key)
                self.assertIn("1.2.3.4", key)
