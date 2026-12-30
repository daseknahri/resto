"""Kepoli next134 Track A: billing/signup/settings-import.

Residual leads verified on base: stored table slug/label/
status were belted in serializer/TableContext/floor/guest
lanes (next133) but the waiter table picker
(StaffTableListView), the owner section serializer
(_serialize_section: section name/color/position/is_active
plus its tables label/slug and server name/email), the
table-session floor section name and the order-list
section_name lanes still served stored text verbatim.
Plain write shape only now; garbage reads unconfigured
("", section None when unassigned, capacity/position 0,
is_active False). Sound section/table pins kept. Wallet OFF.
"""
import itertools
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework.test import (
    APIRequestFactory, force_authenticate)

_ip_seq = itertools.count(1)


def _unique_ip():
    n = next(_ip_seq)
    return "10.134.%d.%d" % (n // 250, n % 250 + 1)


class Next134ASectionSerializeTests(SimpleTestCase):
    def _section(self, **over):
        from menu.views import _serialize_section

        table = SimpleNamespace(
            id=3, label="T3", slug="t3", position=0)
        server = SimpleNamespace(user_id=9)
        fields = dict(
            id=1, name="Terrace", color="#f59e0b",
            position=1, is_active=True)
        fields.update(over)
        section = SimpleNamespace(**fields)
        section.tables = SimpleNamespace(
            all=lambda: [table])
        section.servers = SimpleNamespace(
            all=lambda: [server])
        server_map = over.pop(
            "_server_map",
            {9: {"id": 9, "name": "Karim",
                 "email": "karim@example.com"}})
        return _serialize_section(section, server_map)

    def test_garbage_section_identity_unconfigured(self):
        for name in ("", " ", " Terrace", "Terrace ",
                     "x" * 61, "Terrace\u202e", "Ter\x00race",
                     "Ter\u200brace", None, 123, ["Terrace"]):
            with self.subTest(name=repr(name)[:24]):
                self.assertEqual(
                    self._section(name=name)["name"], "")
        for color in (" #f59e0b", "#f59e0b ", "#123456789",
                      "#12\u202e45", "#12\x0045", None, 123,
                      ["#fff"]):
            with self.subTest(color=repr(color)[:24]):
                self.assertEqual(
                    self._section(color=color)["color"], "")
        for position in (-1, 10001, True, "1", 1.5, None):
            with self.subTest(position=repr(position)):
                self.assertEqual(
                    self._section(position=position)
                    ["position"], 0)
        for is_active in ("true", 1, None, "false"):
            with self.subTest(is_active=repr(is_active)):
                self.assertIs(
                    self._section(is_active=is_active)
                    ["is_active"], False)

    def test_garbage_section_tables_servers_unconfigured(self):
        from menu.views import _serialize_section

        table = SimpleNamespace(
            id=3, label="T\u202e3", slug="../evil",
            position=0)
        section = SimpleNamespace(
            id=1, name="Terrace", color="", position=0,
            is_active=True)
        section.tables = SimpleNamespace(all=lambda: [table])
        section.servers = SimpleNamespace(
            all=lambda: [SimpleNamespace(user_id=9)])
        data = _serialize_section(section, {9: {
            "id": "9", "name": "Kar\u202eim",
            "email": "not-an-email"}})
        self.assertEqual(data["tables"][0]["label"], "")
        self.assertEqual(data["tables"][0]["slug"], "")
        self.assertEqual(data["servers"][0]["id"], 0)
        self.assertEqual(data["servers"][0]["name"], "")
        self.assertEqual(data["servers"][0]["email"], "")

    def test_sound_section_kept(self):
        data = self._section()
        self.assertEqual(data["name"], "Terrace")
        self.assertEqual(data["color"], "#f59e0b")
        self.assertEqual(data["position"], 1)
        self.assertIs(data["is_active"], True)
        self.assertEqual(data["tables"][0]["slug"], "t3")
        self.assertEqual(data["servers"][0]["name"], "Karim")
        # Write-shape colour pin: any plain text <=9 the
        # create door accepts keeps serving (next87).
        self.assertEqual(
            self._section(color="#12345678")["color"],
            "#12345678")
        self.assertEqual(
            self._section(name="Terrace\u200d",
                          color="")["name"], "Terrace\u200d")


class Next134AStaffTableListTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()

    def _get(self, table):
        from menu.views import StaffTableListView

        req = self.factory.get(
            "/api/staff/tables/", REMOTE_ADDR=_unique_ip())
        force_authenticate(
            req, user=SimpleNamespace(
                id=1, is_authenticated=True))
        qs = MagicMock()
        qs.filter.return_value.order_by.return_value = [table]
        with patch(
                "menu.views._can_edit_tenant_order",
                return_value=True), patch(
                "menu.views._today_table_reservations",
                return_value={"../evil": [{"id": 5}],
                              "table-1": [{"id": 6}]}), patch(
                "menu.views.TableLink.objects") as objs:
            objs.select_related.return_value = qs
            return StaffTableListView.as_view()(req)

    def _table(self, **over):
        fields = dict(
            id=1, slug="table-1", label="Table 1",
            section=SimpleNamespace(name="Terrace"),
            section_id=2, status="open", capacity=4)
        fields.update(over)
        return SimpleNamespace(**fields)

    def test_garbage_picker_identity_unconfigured(self):
        resp = self._get(self._table(
            slug="../evil", label="Table\u202e1",
            section=SimpleNamespace(name="Ter\u202erace"),
            status="banana", capacity="4"))
        self.assertEqual(resp.status_code, 200, resp.data)
        row = resp.data[0]
        self.assertEqual(row["slug"], "")
        self.assertEqual(row["label"], "")
        self.assertEqual(row["section"], "")
        self.assertEqual(row["status"], "")
        self.assertEqual(row["capacity"], 0)
        self.assertEqual(row["reservations"], [])
        for capacity in (0, -1, True, 4.5, None, 100000):
            with self.subTest(capacity=repr(capacity)):
                row = self._get(self._table(
                    capacity=capacity)).data[0]
                self.assertEqual(row["capacity"], 0)

    def test_sound_picker_kept(self):
        row = self._get(self._table()).data[0]
        self.assertEqual(row["slug"], "table-1")
        self.assertEqual(row["label"], "Table 1")
        self.assertEqual(row["section"], "Terrace")
        self.assertEqual(row["status"], "open")
        self.assertEqual(row["capacity"], 4)
        self.assertEqual(row["reservations"], [{"id": 6}])
        row = self._get(self._table(
            section=None, section_id=None)).data[0]
        self.assertIsNone(row["section"])


class Next134AFloorSectionNameTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()

    def test_floor_garbage_section_unconfigured(self):
        from menu.table_session_views import (
            StaffTableSessionFloorView)

        table = SimpleNamespace(
            pk=1, slug="table-1", label="Table 1",
            status="open", capacity=4,
            section=SimpleNamespace(name="Ter\u202erace"),
            section_id=2, is_active=True)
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
                "menu.table_session_views.TableSession.objects"
        ) as sessions, patch(
                "menu.table_session_views.TableLink.objects"
        ) as tables:
            sessions.filter.return_value \
                .select_related.return_value = []
            tables.filter.return_value \
                .select_related.return_value = [table]
            resp = StaffTableSessionFloorView.as_view()(req)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data[0]["section"], "")
        self.assertEqual(resp.data[0]["slug"], "table-1")
