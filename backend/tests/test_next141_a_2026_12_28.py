"""Kepoli next141 Track A: billing/signup/settings-import.

Residual lead verified on base (next140 A): the QR
download filename tenant slug was belted, but the
orders / Z-report / reservations download filenames
still served the stored tenant slug verbatim -- a
padded/uppercase/quote/CRLF/overlong/non-text slug
was respelled into the Content-Disposition filename
(header injection shape) instead of reading
unconfigured. Plain write shape only now (the QR
rule): plain stored slug, else a slugified plain
tenant name, else the lane fallback. Sound slugs
kept. Wallet OFF.
"""
from types import SimpleNamespace

from django.test import SimpleTestCase

from menu.views import _plain_download_tenant_slug


class Next141ADownloadTenantSlugTests(SimpleTestCase):
    def test_garbage_slug_reads_unconfigured(self):
        for slug in ("Demo Shop", " demo ", 'demo"x',
                     "demo\r\nx", "DEMO", "demo--shop",
                     "-demo", "demo-", "d" * 51, 123,
                     ["demo"], None, ""):
            with self.subTest(slug=repr(slug)[:24]):
                tenant = SimpleNamespace(
                    slug=slug, name="Demo Shop")
                self.assertEqual(
                    _plain_download_tenant_slug(
                        tenant, "export"),
                    "demo-shop")
                tenant = SimpleNamespace(
                    slug=slug, name="!!!")
                self.assertEqual(
                    _plain_download_tenant_slug(
                        tenant, "export"),
                    "export")
                self.assertEqual(
                    _plain_download_tenant_slug(
                        tenant, "report"),
                    "report")
                self.assertEqual(
                    _plain_download_tenant_slug(
                        tenant, "tenant"),
                    "tenant")

    def test_garbage_name_never_respells(self):
        for name in (" Demo Shop ", "Demo\x01Shop",
                     "Demo\u202eShop", "D" * 201, 123,
                     ["Demo"], None, ""):
            with self.subTest(name=repr(name)[:24]):
                tenant = SimpleNamespace(
                    slug="DEMO", name=name)
                self.assertEqual(
                    _plain_download_tenant_slug(
                        tenant, "export"),
                    "export")

    def test_sound_identity_and_pins_kept(self):
        tenant = SimpleNamespace(
            slug="demo-shop", name="Demo Shop")
        self.assertEqual(
            _plain_download_tenant_slug(tenant, "export"),
            "demo-shop")
        tenant = SimpleNamespace(
            slug="demo_shop-2", name="Other")
        self.assertEqual(
            _plain_download_tenant_slug(tenant, "report"),
            "demo_shop-2")
        # Slug absent: slugified plain name pin (QR rule).
        self.assertEqual(
            _plain_download_tenant_slug(
                SimpleNamespace(name="Demo Shop"),
                "tenant"),
            "demo-shop")
        # Neither: lane fallback pin.
        self.assertEqual(
            _plain_download_tenant_slug(
                SimpleNamespace(), "export"), "export")
        self.assertEqual(
            _plain_download_tenant_slug(None, "report"),
            "report")
        # Plain non-ASCII name: no ASCII token, fallback.
        self.assertEqual(
            _plain_download_tenant_slug(
                SimpleNamespace(name="\u0633\u0644\u0627\u0645"),
                "tenant"),
            "tenant")
