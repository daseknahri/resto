"""Kepoli next133 Track A: billing/signup/settings-import.

Residual leads verified on base: the stored table slug was
belted in the QR lanes (next132) but still served verbatim
in TableLinkSerializer, TableContext, the staff floor list,
the guest table-session payload and the session payloads --
a garbage stored slug/label/status (../evil, uppercase,
control/bidi, overlong, non-text) was served as identity.
The PDF card str()-coerced and truncated a garbage label /
tenant_name into print. Plain write shape only now: garbage
slug/label/status reads unconfigured (""), TableContext
404s a garbage stored slug like an unavailable table, and
the PDF prints no garbage label/tenant name. Sound table
pins and layout truncation of sound text kept. Wallet OFF.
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
    return "10.133.%d.%d" % (n // 250, n % 250 + 1)


_GARBAGE_SLUGS = (
    "../evil", "a/b", "a?x=1", "ABC", "Table-1", "-table",
    "table-", "a--b", "", " ", None, 123, True,
    ["table-1"], "t" * 56, "table\u202e1", "table\x001",
    " table-1", "table-1 ", "table.1",
)


class Next133ASerializerShapeTests(SimpleTestCase):
    def _data(self, **over):
        from menu.models import TableLink
        from menu.serializers import TableLinkSerializer

        fields = dict(
            label="Table 1", slug="table-1", position=0,
            is_active=True, status="open")
        fields.update(over)
        return TableLinkSerializer(TableLink(**fields)).data

    def test_garbage_slug_label_status_unconfigured(self):
        for slug in _GARBAGE_SLUGS:
            with self.subTest(slug=repr(slug)[:24]):
                self.assertEqual(self._data(slug=slug)["slug"], "")
        for label in ("", " ", " Table 1", "Table 1 ",
                      "x" * 41, "Table\u202e1", "Table\x001",
                      "Table\u200b1"):
            with self.subTest(label=repr(label)[:24]):
                self.assertEqual(
                    self._data(label=label)["label"], "")
        for status_value in ("banana", "OPEN", " open", "",
                             None, 123):
            with self.subTest(status=repr(status_value)):
                self.assertEqual(
                    self._data(status=status_value)["status"],
                    "")

    def test_sound_serializer_kept(self):
        data = self._data(
            label="VIP Table", slug="vip_table",
            status="occupied")
        self.assertEqual(data["slug"], "vip_table")
        self.assertEqual(data["label"], "VIP Table")
        self.assertEqual(data["status"], "occupied")
        data = self._data(label="Table\u200d1", slug="t" * 55)
        self.assertEqual(data["label"], "Table\u200d1")
        self.assertEqual(data["slug"], "t" * 55)


class Next133ATableContextShapeTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()

    def _get(self, table):
        from menu.views import TableContextView

        class Dummy(TableContextView):
            def _enforce_public_menu_policy(self):
                return None

        req = self.factory.get(
            "/api/table-context/table-1/",
            REMOTE_ADDR=_unique_ip())
        req.tenant = SimpleNamespace(id=1, name="Demo")
        with patch("menu.views.TableLink.objects") as objs:
            objs.filter.return_value.first.return_value = table
            return Dummy.as_view()(req, table_slug="table-1")

    def test_garbage_stored_slug_unavailable(self):
        for slug in ("../evil", "ABC", "a--b", "", None,
                     "table\u202e1", "t" * 56):
            with self.subTest(slug=repr(slug)[:24]):
                resp = self._get(SimpleNamespace(
                    slug=slug, label="Table 1",
                    is_active=True))
                self.assertEqual(resp.status_code, 404)
                self.assertEqual(
                    resp.data["code"], "table_unavailable")

    def test_sound_context_and_garbage_label(self):
        resp = self._get(SimpleNamespace(
            slug="table-1", label="Table 1", is_active=True))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["slug"], "table-1")
        self.assertEqual(resp.data["label"], "Table 1")
        resp = self._get(SimpleNamespace(
            slug="table-1", label="Table\u202e1",
            is_active=True))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["label"], "")


class Next133ATableSessionShapeTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()

    def test_guest_payload_garbage_unconfigured(self):
        from menu.table_session_views import (
            GuestTableSessionView)

        table = SimpleNamespace(
            pk=1, slug="../evil", label="Table\u202e1",
            is_active=True)
        req = self.factory.get(
            "/api/table-session/x/", REMOTE_ADDR=_unique_ip())
        with patch(
                "menu.table_session_views.TableLink.objects"
        ) as objs, patch(
                "menu.table_session_views.svc"
                ".live_session_for_table",
                return_value=None), patch(
                "menu.table_session_views.customer_or_none",
                return_value=None):
            objs.filter.return_value.first.return_value = table
            resp = GuestTableSessionView.as_view()(
                req, table_slug="x")
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["table_slug"], "")
        self.assertEqual(resp.data["table_label"], "")

    def test_floor_payload_garbage_unconfigured(self):
        from menu.table_session_views import (
            StaffTableSessionFloorView)

        table = SimpleNamespace(
            pk=1, slug="ABC", label="x" * 41,
            status="banana", capacity=4, section=None,
            section_id=None, is_active=True)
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
        self.assertEqual(resp.data[0]["slug"], "")
        self.assertEqual(resp.data[0]["label"], "")
        self.assertEqual(resp.data[0]["table_status"], "")

    def test_session_payload_helpers_plain(self):
        from menu import table_session_service as svc

        self.assertEqual(svc._plain_table_slug("table-1"),
                         "table-1")
        for slug in _GARBAGE_SLUGS:
            with self.subTest(slug=repr(slug)[:24]):
                self.assertEqual(
                    svc._plain_table_slug(slug), "")
        self.assertEqual(svc._plain_table_label("Table 1"),
                         "Table 1")
        for label in ("", " Table 1", "x" * 41,
                      "Table\u202e1", None, 123, ["Table 1"]):
            with self.subTest(label=repr(label)[:24]):
                self.assertEqual(
                    svc._plain_table_label(label), "")


class Next133APdfLabelShapeTests(SimpleTestCase):
    def _drawn(self, label, tenant_name):
        from menu.views import TableLinkViewSet

        drawn = []
        fake_doc = MagicMock()
        fake_doc.drawString.side_effect = (
            lambda x, y, text: drawn.append(text))
        table = SimpleNamespace(
            id=1, label=label, slug="table-1",
            is_active=True)
        with patch("menu.views.canvas.Canvas",
                   return_value=fake_doc):
            TableLinkViewSet()._qr_pdf_bytes(
                rows=[table],
                base_url="https://demo.example.com",
                tenant_name=tenant_name)
        return drawn

    def test_garbage_label_tenant_not_printed(self):
        for label in (123, ["Table 1"], "Table\u202e1",
                      "x" * 41):
            with self.subTest(label=repr(label)[:24]):
                drawn = self._drawn(label, "Demo")
                self.assertNotIn(str(label)[:26], drawn)
                self.assertIn("Demo", drawn)
        for tenant in (123, ["Demo"],
                       "Demo\u202eRestaurant", None):
            with self.subTest(tenant=repr(tenant)[:24]):
                drawn = self._drawn("Table 1", tenant)
                if tenant is not None:
                    self.assertNotIn(
                        str(tenant)[:42], drawn)
                self.assertIn("Table 1", drawn)

    def test_sound_pdf_text_kept(self):
        drawn = self._drawn("Table 1", "Demo Restaurant")
        self.assertIn("Table 1", drawn)
        self.assertIn("Demo Restaurant", drawn)
        # Layout truncation of sound long text kept.
        drawn = self._drawn("Table 1", "D" * 60)
        self.assertIn("D" * 42, drawn)
