"""Kepoli next132 Track A: billing/signup/settings-import.

Residual lead verified on base: the stored table slug was
served verbatim into the QR short URL (_table_short_url),
the zip manifest slug column and the printed PDF card -- a
garbage stored slug (../evil, a/b, a?x=1, control/bidi,
uppercase/respelled, overlong, non-text) encoded a dead or
forged link into printed QRs. Plain slug only now (the
slugify write shape: lowercase alnum with single -/_
separators, <=55): garbage reads unconfigured -- the
single QR 404s table_unavailable like an inactive table,
the zip manifest carries no slug/URL/PNG for it and the
PDF omits its card. Sound table pins kept. Wallet OFF.
"""
import itertools
import zipfile
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase
from rest_framework.permissions import AllowAny
from rest_framework.test import APIRequestFactory

from menu.views import TableLinkViewSet

_ip_seq = itertools.count(1)


def _unique_ip():
    n = next(_ip_seq)
    return "10.132.%d.%d" % (n // 250, n % 250 + 1)


class FakeQuerySet(list):
    def filter(self, **kwargs):
        rows = list(self)
        if "is_active" in kwargs:
            rows = [row for row in rows
                    if bool(getattr(row, "is_active", False))
                    == bool(kwargs["is_active"])]
        return FakeQuerySet(rows)


class DummyTableLinkViewSet(TableLinkViewSet):
    permission_classes = [AllowAny]
    test_rows = []
    test_object = None

    def get_queryset(self):
        return FakeQuerySet(self.__class__.test_rows)

    def get_object(self):
        return self.__class__.test_object


def _table(slug, is_active=True, label="Table 1"):
    return SimpleNamespace(
        id=1, label=label, slug=slug, is_active=is_active)


class Next132ATableSlugShapeTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        DummyTableLinkViewSet.test_rows = []
        DummyTableLinkViewSet.test_object = None

    def test_garbage_slug_reads_unconfigured(self):
        view = TableLinkViewSet()
        for slug in (
                "../evil", "a/b", "a?x=1", "a#frag", "a b",
                "a%2fb", "ABC", "Table-1", "-table", "table-",
                "_table", "table_", "a--b", "a__b", "a-_b",
                "", " ", None, 123, True, ["table-1"],
                {"slug": "table-1"}, "t" * 56,
                "caf\u00e9", "table\u202e1", "table\x001",
                "table\u200b1", "=cmd", "javascript:alert",
                "//evil.com", "table.1", "table+1",
                " table-1", "table-1 ",
        ):
            with self.subTest(slug=repr(slug)[:32]):
                self.assertEqual(
                    view._table_short_url(
                        _table(slug),
                        "https://menu.example.com"),
                    "")

    def test_sound_slug_kept(self):
        view = TableLinkViewSet()
        for slug in ("table-1", "vip-table", "t1",
                     "table-42", "vip_table", "a", "1",
                     "a1-b2_c3", "t" * 55):
            with self.subTest(slug=slug):
                self.assertEqual(
                    view._table_short_url(
                        _table(slug),
                        "https://menu.example.com"),
                    "https://menu.example.com/t/" + slug)

    def _qr_image(self, table):
        DummyTableLinkViewSet.test_object = table
        req = self.factory.get(
            "/api/tables/1/qr-image/"
            "?menu_base_url=https://demo.example.com",
            REMOTE_ADDR=_unique_ip())
        req.tenant = SimpleNamespace(slug="demo")
        return DummyTableLinkViewSet.as_view(
            {"get": "qr_image"})(req, pk=1)

    def test_qr_image_garbage_slug_unavailable(self):
        for slug in ("../evil", "ABC", "", None,
                     "table\u202e1"):
            with self.subTest(slug=repr(slug)[:24]):
                resp = self._qr_image(_table(slug))
                self.assertEqual(resp.status_code, 404)
                self.assertEqual(
                    resp.data["code"], "table_unavailable")
        resp = self._qr_image(_table("table-1"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "image/png")

    def test_qr_export_zip_omits_garbage_slug(self):
        DummyTableLinkViewSet.test_rows = [
            _table("table-1"),
            _table("../evil", label="Table 2"),
            _table("=cmd", label="Table 3"),
            _table("table-2", is_active=False,
                   label="Table 4"),
        ]
        req = self.factory.get(
            "/api/tables/qr-export/?include_disabled=true"
            "&menu_base_url=https://demo.example.com",
            REMOTE_ADDR=_unique_ip())
        req.tenant = SimpleNamespace(slug="demo")
        resp = DummyTableLinkViewSet.as_view(
            {"get": "qr_export"})(req)
        self.assertEqual(resp.status_code, 200)
        archive = zipfile.ZipFile(BytesIO(resp.content))
        self.assertEqual(
            set(archive.namelist()),
            {"manifest.csv", "qr/table-1.png"})
        manifest = archive.read(
            "manifest.csv").decode("utf-8")
        self.assertIn(
            "https://demo.example.com/t/table-1", manifest)
        self.assertNotIn("../evil", manifest)
        self.assertNotIn("=cmd", manifest)
        # Inactive sound slug stays manifest-only (R8-30).
        self.assertIn("table-2", manifest)

    def test_qr_export_pdf_omits_garbage_slug_card(self):
        DummyTableLinkViewSet.test_rows = [
            _table("table-1"),
            _table("../evil", label="Table 2"),
            _table("table-2", is_active=False,
                   label="Table 3"),
        ]
        req = self.factory.get(
            "/api/tables/qr-export/?include_disabled=true"
            "&export_format=pdf"
            "&menu_base_url=https://demo.example.com",
            REMOTE_ADDR=_unique_ip())
        req.tenant = SimpleNamespace(
            slug="demo", name="Demo Restaurant")
        with patch(
                "menu.views.TableLinkViewSet._qr_pdf_bytes",
                return_value=b"%PDF-fake") as mock_pdf:
            resp = DummyTableLinkViewSet.as_view(
                {"get": "qr_export"})(req)
        self.assertEqual(resp.status_code, 200)
        rows = mock_pdf.call_args.kwargs["rows"]
        self.assertEqual([t.slug for t in rows], ["table-1"])
