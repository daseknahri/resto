"""Kepoli next135 Track A: billing/signup/settings-import.

Residual leads verified on base: stored table/section
identity was belted in picker/section/floor-section lanes
(next133/134) but the waiter-call serializer, the floor
table_id/capacity/floor_state lanes, the guest floor_state
and the session payload head/participants still served
stored values verbatim (a garbage created_at/opened_at
crashed .isoformat). Plain write shape only now; garbage
reads unconfigured ("", 0, None unassigned, empty label
kept). Sound table/session pins kept. Wallet OFF.
"""
import itertools
from datetime import datetime, timezone as dt_tz
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase
from rest_framework.test import (
    APIRequestFactory, force_authenticate)

_ip_seq = itertools.count(1)


def _unique_ip():
    n = next(_ip_seq)
    return "10.135.%d.%d" % (n // 250, n % 250 + 1)


class Next135AWaiterCallSerializeTests(SimpleTestCase):
    def _call(self, **over):
        from menu.waiter_views import _serialize

        fields = dict(
            id=7, table_label="Table 1",
            table_slug="table-1", note="Bill",
            status="pending",
            created_at=datetime(
                2026, 6, 1, tzinfo=dt_tz.utc))
        fields.update(over)
        return _serialize(SimpleNamespace(**fields))

    def test_garbage_call_identity_unconfigured(self):
        row = self._call(
            id="7", table_label="Table\u202e1",
            table_slug="../evil", note=" Bill ",
            status="banana", created_at="2026-06-01")
        self.assertEqual(row["id"], 0)
        self.assertEqual(row["table_label"], "")
        self.assertEqual(row["table_slug"], "")
        self.assertEqual(row["note"], "")
        self.assertEqual(row["status"], "")
        self.assertEqual(row["created_at"], "")
        for note in ("x" * 201, "Bad\x00note", 123,
                     ["Bill"], None):
            with self.subTest(note=repr(note)[:24]):
                self.assertEqual(
                    self._call(note=note)["note"], "")
        for status in ("Pending", " pending", "", None, 1):
            with self.subTest(status=repr(status)):
                self.assertEqual(
                    self._call(status=status)["status"], "")

    def test_sound_call_kept(self):
        row = self._call()
        self.assertEqual(row["id"], 7)
        self.assertEqual(row["table_label"], "Table 1")
        self.assertEqual(row["table_slug"], "table-1")
        self.assertEqual(row["note"], "Bill")
        self.assertEqual(row["status"], "pending")
        self.assertTrue(
            row["created_at"].startswith("2026-06-01"))
        row = self._call(note="", status="acknowledged")
        self.assertEqual(row["note"], "")
        self.assertEqual(row["status"], "acknowledged")


class Next135ASessionPayloadTests(SimpleTestCase):
    def _payload(self, **over):
        from menu import table_session_service as svc

        participant = SimpleNamespace(
            guest_label="Guest 1", customer_id=None, seat=1)
        fields = dict(
            pk=5, table_id=3, display_name="Table 1",
            table=SimpleNamespace(slug="table-1"),
            status="dining", covers=2,
            assigned_waiter_user_id=9,
            waiter_verified_at=datetime(
                2026, 6, 1, tzinfo=dt_tz.utc),
            version=3,
            created_at=datetime(
                2026, 6, 1, tzinfo=dt_tz.utc),
            participants=SimpleNamespace(
                all=lambda: [participant]))
        fields.update(over)
        session = SimpleNamespace(**fields)
        bill = {
            "rounds": [], "billable_rounds": [],
            "pending_rounds": [],
            "collected_by_round": {},
            "pending_total": 0, "total": 0,
            "paid": 0, "balance": 0, "overpaid": 0}
        with patch.object(svc, "bill", return_value=bill):
            return svc.session_payload(
                session, include_rounds=False)

    def test_garbage_session_head_unconfigured(self):
        row = self._payload(
            pk="5", table_id=True, status="banana",
            covers="2", assigned_waiter_user_id="9",
            waiter_verified_at="yes", version="3",
            created_at="2026-06-01")
        self.assertEqual(row["id"], 0)
        self.assertEqual(row["table_id"], 0)
        self.assertEqual(row["status"], "")
        self.assertEqual(row["covers"], 0)
        self.assertIsNone(row["assigned_waiter_user_id"])
        self.assertFalse(row["waiter_verified"])
        self.assertEqual(row["version"], 0)
        self.assertIsNone(row["opened_at"])
        for covers in (-1, True, 2.5, None, 100000):
            with self.subTest(covers=repr(covers)):
                self.assertEqual(
                    self._payload(covers=covers)["covers"],
                    0)

    def test_garbage_participant_unconfigured(self):
        participant = SimpleNamespace(
            guest_label="Guest\u202e1",
            customer_id="42", seat="1")
        row = self._payload(participants=SimpleNamespace(
            all=lambda: [participant]))
        self.assertEqual(
            row["participants"],
            [{"label": "", "signed": False, "seat": 0}])
        participant = SimpleNamespace(
            guest_label="", customer_id=42, seat=0)
        row = self._payload(participants=SimpleNamespace(
            all=lambda: [participant]))
        self.assertEqual(
            row["participants"],
            [{"label": "", "signed": True, "seat": 0}])

    def test_sound_session_kept(self):
        row = self._payload()
        self.assertEqual(row["id"], 5)
        self.assertEqual(row["table_id"], 3)
        self.assertEqual(row["status"], "dining")
        self.assertEqual(row["covers"], 2)
        self.assertEqual(row["assigned_waiter_user_id"], 9)
        self.assertTrue(row["waiter_verified"])
        self.assertEqual(row["version"], 3)
        self.assertTrue(
            row["opened_at"].startswith("2026-06-01"))
        self.assertEqual(
            row["participants"],
            [{"label": "Guest 1", "signed": False,
              "seat": 1}])
        row = self._payload(
            assigned_waiter_user_id=None,
            waiter_verified_at=None, covers=0)
        self.assertIsNone(row["assigned_waiter_user_id"])
        self.assertFalse(row["waiter_verified"])
        self.assertEqual(row["covers"], 0)


class Next135AFloorGuestStateTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()

    def _floor(self, table, session):
        from menu.table_session_views import (
            StaffTableSessionFloorView)

        req = self.factory.get(
            "/api/staff/table-sessions/",
            REMOTE_ADDR=_unique_ip())
        force_authenticate(
            req, user=SimpleNamespace(
                id=1, is_authenticated=True))
        with patch(
                "menu.table_session_views._staff_gate",
                return_value=None), patch(
                "menu.table_session_views._branch_denied",
                return_value=None), patch(
                "menu.table_session_views._section_denied",
                return_value=None), patch(
                "menu.table_session_views.svc"
                ".session_payload",
                return_value={"id": 5}), patch(
                "menu.table_session_views.TableSession"
                ".objects") as sessions, patch(
                "menu.table_session_views.TableLink"
                ".objects") as tables:
            sessions.filter.return_value \
                .select_related.return_value = (
                    [session] if session else [])
            tables.filter.return_value \
                .select_related.return_value = [table]
            return StaffTableSessionFloorView.as_view()(req)

    def _table(self, **over):
        fields = dict(
            pk=1, slug="table-1", label="Table 1",
            status="open", capacity=4,
            section=None, section_id=None, is_active=True)
        fields.update(over)
        return SimpleNamespace(**fields)

    def test_garbage_floor_identity_unconfigured(self):
        session = SimpleNamespace(
            pk=5, table_id=1, status="banana")
        resp = self._floor(
            self._table(capacity="4"), session)
        self.assertEqual(resp.status_code, 200, resp.data)
        row = resp.data[0]
        self.assertEqual(row["table_id"], 1)
        self.assertEqual(row["capacity"], 0)
        self.assertEqual(row["floor_state"], "")
        row = self._floor(
            self._table(pk="1"), None).data[0]
        self.assertEqual(row["table_id"], 0)
        for capacity in (0, -1, True, 4.5, None, 100000):
            with self.subTest(capacity=repr(capacity)):
                row = self._floor(
                    self._table(capacity=capacity),
                    None).data[0]
                self.assertEqual(row["capacity"], 0)
                self.assertEqual(row["floor_state"], "empty")

    def test_sound_floor_kept(self):
        session = SimpleNamespace(
            pk=5, table_id=1, status="dining")
        row = self._floor(self._table(), session).data[0]
        self.assertEqual(row["table_id"], 1)
        self.assertEqual(row["capacity"], 4)
        self.assertEqual(row["floor_state"], "dining")
