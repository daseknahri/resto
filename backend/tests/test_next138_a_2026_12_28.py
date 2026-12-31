"""Kepoli next138 Track A: billing/signup/settings-import.

Residual lead verified on base (table/settings family):
the QR slug (next132) and printed label/tenant (next133)
were belted, but the QR export manifest still served the
stored label verbatim through _csv_safe str()-coercion
(padded/overlong/control/non-text) and a garbage truthy
stored is_active ("yes"/1) read as active everywhere --
manifest "true", a QR PNG in the zip, a PDF card, and a
single qr-image download for a dead code. Plain write
shape only now: garbage label reads blank in the
manifest, exact True only is active (garbage reads
inactive/manifest-only, qr-image 404s), sound active/
inactive rows and the inactive manifest-only pin kept.
Wallet OFF.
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
    return "10.138.%d.%d" % (n // 250, n % 250 + 1)


class _FakeQuerySet(list):
    def filter(self, **kwargs):
        rows = list(self)
        if "is_active" in kwargs:
            rows = [row for row in rows
                    if bool(getattr(row, "is_active", False))
                    == bool(kwargs["is_active"])]
        return _FakeQuerySet(rows)


class _DummyViewSet(TableLinkViewSet):
    permission_classes = [AllowAny]
    test_rows = []
    test_object = None

    def get_queryset(self):
        return _FakeQuerySet(self.__class__.test_rows)

    def get_object(self):
        return self.__class__.test_object


def _table(**over):
    fields = dict(id=1, label="Table 1", slug="table-1",
                  is_active=True)
    fields.update(over)
    return SimpleNamespace(**fields)


class Next138AQrExportServedTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        _DummyViewSet.test_rows = []
        _DummyViewSet.test_object = None

    def _export(self, rows, query="include_disabled=true"):
        _DummyViewSet.test_rows = rows
        req = self.factory.get(
            "/api/tables/qr-export/?%s"
            "&menu_base_url=https://demo.example.com"
            % query,
            REMOTE_ADDR=_unique_ip())
        req.tenant = SimpleNamespace(
            slug="demo", name="Demo Restaurant")
        return _DummyViewSet.as_view(
            {"get": "qr_export"})(req)

    def _manifest(self, rows):
        response = self._export(rows)
        self.assertEqual(response.status_code, 200)
        archive = zipfile.ZipFile(
            BytesIO(response.content))
        return (set(archive.namelist()),
                archive.read("manifest.csv").decode())

    def test_garbage_active_reads_inactive(self):
        for active in ("yes", 1, [True], "true"):
            with self.subTest(is_active=repr(active)):
                names, manifest = self._manifest(
                    [_table(is_active=active)])
                self.assertNotIn("qr/table-1.png", names)
                self.assertIn("table-1", manifest)
                self.assertIn("false", manifest)
                self.assertNotIn("true", manifest)
                _DummyViewSet.test_object = _table(
                    is_active=active)
                req = self.factory.get(
                    "/api/tables/1/qr-image/"
                    "?menu_base_url="
                    "https://demo.example.com",
                    REMOTE_ADDR=_unique_ip())
                req.tenant = SimpleNamespace(slug="demo")
                response = _DummyViewSet.as_view(
                    {"get": "qr_image"})(req, pk=1)
                self.assertEqual(response.status_code, 404)
                self.assertEqual(
                    response.data["code"],
                    "table_unavailable")

    def test_garbage_label_blank_in_manifest(self):
        for label in (" Table 9 ", "T" * 41,
                      "Table\u202e9", "Table\x019", 123,
                      ["Table"], ""):
            with self.subTest(label=repr(label)[:24]):
                names, manifest = self._manifest(
                    [_table(label=label)])
                self.assertIn("qr/table-1.png", names)
                self.assertNotIn("Table 9", manifest)
                self.assertNotIn("T" * 41, manifest)
                self.assertNotIn("123", manifest)
                self.assertNotIn("['Table']", manifest)
                row = manifest.strip().splitlines()[-1]
                self.assertTrue(
                    row.startswith(",table-1,"), row)

    def test_sound_rows_and_pins_kept(self):
        names, manifest = self._manifest([
            _table(),
            _table(id=2, label="Table 2",
                   slug="table-2", is_active=False),
            _table(id=3, label="Table\u200c3",
                   slug="table-3"),
        ])
        self.assertIn("qr/table-1.png", names)
        self.assertNotIn("qr/table-2.png", names)
        self.assertIn("qr/table-3.png", names)
        self.assertIn("Table 1,table-1", manifest)
        self.assertIn("Table 2,table-2", manifest)
        self.assertIn("true", manifest)
        self.assertIn("false", manifest)
        # PDF cards: exact-True rows only.
        with patch(
                "menu.views.TableLinkViewSet"
                "._qr_pdf_bytes",
                return_value=b"%PDF-fake") as mock_pdf:
            response = self._export(
                [_table(),
                 _table(id=2, slug="table-2",
                        is_active="yes"),
                 _table(id=3, slug="table-3",
                        is_active=False)],
                query="include_disabled=true"
                      "&export_format=pdf")
        self.assertEqual(response.status_code, 200)
        rows = mock_pdf.call_args.kwargs["rows"]
        self.assertEqual([t.slug for t in rows],
                         ["table-1"])
        # Single qr-image for a sound active table.
        _DummyViewSet.test_object = _table()
        req = self.factory.get(
            "/api/tables/1/qr-image/"
            "?menu_base_url=https://demo.example.com",
            REMOTE_ADDR=_unique_ip())
        req.tenant = SimpleNamespace(slug="demo")
        response = _DummyViewSet.as_view(
            {"get": "qr_image"})(req, pk=1)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"],
                         "image/png")
