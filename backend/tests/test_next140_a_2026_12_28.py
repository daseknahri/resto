"""Kepoli next140 Track A: billing/signup/settings-import.

Residual lead verified on base (table/settings family):
the QR slug/label/active lanes were belted
(next132/133/138) and the table serializer served lanes
next139, but the QR download filename token still
str()-coerced and slugified stored garbage -- a padded/
control/overlong/non-text table label and a garbage
stored tenant slug (uppercase/padded/quote/CRLF/
overlong/non-text) were respelled into the single-QR
and QR-export download filenames instead of reading
unconfigured. Plain write shape only now: a plain
stored label token (else "table") and a plain tenant
slug (else a slugified plain tenant name, else
"tenant"). Sound labels/slugs kept. Wallet OFF.
"""
from types import SimpleNamespace

from django.test import SimpleTestCase

from menu.views import TableLinkViewSet


def _table(**over):
    fields = dict(label="Table 1", slug="table-1")
    fields.update(over)
    return SimpleNamespace(**fields)


class Next140AQrFilenameTokenTests(SimpleTestCase):
    def setUp(self):
        self.view = TableLinkViewSet()

    def test_garbage_label_reads_unconfigured(self):
        for label in (" Table 9 ", "Table\x01Nine",
                      "Table\u202eNine", "T" * 41, 123,
                      ["Table"], None, "", "!!!"):
            with self.subTest(label=repr(label)[:24]):
                self.assertEqual(
                    self.view._table_qr_filename(
                        _table(label=label)),
                    "table-qr.png")

    def test_garbage_tenant_slug_reads_unconfigured(self):
        for slug in ("Demo Shop", " demo ", 'demo"x',
                     "demo\r\nx", "DEMO", "demo--shop",
                     "-demo", "demo-", "d" * 51, 123,
                     ["demo"], None, ""):
            with self.subTest(slug=repr(slug)[:24]):
                tenant = SimpleNamespace(
                    slug=slug, name="Demo Shop")
                self.assertEqual(
                    self.view._qr_tenant_slug(tenant),
                    "demo-shop")
                tenant = SimpleNamespace(
                    slug=slug, name="!!!")
                self.assertEqual(
                    self.view._qr_tenant_slug(tenant),
                    "tenant")

    def test_sound_identity_and_pins_kept(self):
        self.assertEqual(
            self.view._table_qr_filename(_table()),
            "table-1-qr.png")
        self.assertEqual(
            self.view._table_qr_filename(
                _table(label="Terrasse")),
            "terrasse-qr.png")
        # Plain non-ASCII label: no ASCII token, the
        # fallback pin kept (never a respelled name).
        self.assertEqual(
            self.view._table_qr_filename(
                _table(label="Table\u200c3")),
            "table-3-qr.png")
        tenant = SimpleNamespace(
            slug="demo-shop", name="Demo Shop")
        self.assertEqual(
            self.view._qr_tenant_slug(tenant), "demo-shop")
        # Slug absent: slugified plain name pin.
        self.assertEqual(
            self.view._qr_tenant_slug(
                SimpleNamespace(name="Demo Shop")),
            "demo-shop")
        # Neither: filename fallback pin.
        self.assertEqual(
            self.view._qr_tenant_slug(SimpleNamespace()),
            "tenant")
        self.assertEqual(
            self.view._qr_tenant_slug(None), "tenant")
