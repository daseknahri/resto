"""Kepoli next139 Track C: driver/payout/P1.

Residual lead verified on base (statement family): the
statement rows/PDF/header were belted (next128-138)
but the statement view's tenant identity lanes still
served stored garbage -- _tenant_slug strip()-coerced
a garbage stored slug verbatim into the PDF download
filename (uppercase/padded/quote/CRLF/overlong, and a
non-text slug/name crashed .strip()), and
_tenant_display_name strip()-coerced a padded/garbage
name into the PDF header instead of falling back.
Plain write shape only now: a plain tenant slug in the
filename (else a slugified plain name, else "tenant")
and a plain display name (else the plain slug, else
blank). Sound tenant identity kept; the frozen
tip_amount line column stays a migration eye decision,
not taken. Wallet OFF.
"""
from types import SimpleNamespace

from django.test import SimpleTestCase

from menu.views import OwnerCommissionStatementView


def _request(**tenant):
    return SimpleNamespace(
        tenant=SimpleNamespace(**tenant))


class Next139CStatementTenantIdentityTests(SimpleTestCase):
    def setUp(self):
        self.view = OwnerCommissionStatementView()

    def test_garbage_slug_reads_unconfigured(self):
        for slug in ("Demo Shop", " demo ", 'demo"x',
                     "demo\r\nx", "DEMO", "demo--shop",
                     "-demo", "demo-", "d" * 51, 123,
                     ["demo"], None, ""):
            with self.subTest(slug=repr(slug)[:24]):
                self.assertEqual(
                    self.view._tenant_slug(
                        _request(slug=slug,
                                 name="Demo Shop")),
                    "demo-shop")
                self.assertEqual(
                    self.view._tenant_slug(
                        _request(slug=slug, name="!!!")),
                    "tenant")

    def test_garbage_name_falls_back(self):
        for name in (" Demo Shop ", "Demo\u202eShop",
                     "Demo\x01Shop", "D" * 201, 123,
                     ["Demo"], None, ""):
            with self.subTest(name=repr(name)[:24]):
                self.assertEqual(
                    self.view._tenant_display_name(
                        _request(slug="demo",
                                 name=name)),
                    "demo")
                self.assertEqual(
                    self.view._tenant_display_name(
                        _request(slug="DEMO", name=name)),
                    "")

    def test_sound_identity_and_pins_kept(self):
        req = _request(slug="demo-shop",
                       name="Demo Shop")
        self.assertEqual(
            self.view._tenant_slug(req), "demo-shop")
        self.assertEqual(
            self.view._tenant_display_name(req),
            "Demo Shop")
        # Slug absent: slugified plain name (D-06 pin).
        self.assertEqual(
            self.view._tenant_slug(
                _request(name="Demo Shop")),
            "demo-shop")
        # Name absent: plain slug is the display pin.
        self.assertEqual(
            self.view._tenant_display_name(
                _request(slug="demo")),
            "demo")
        # Neither: filename fallback, blank header.
        self.assertEqual(
            self.view._tenant_slug(_request()), "tenant")
        self.assertEqual(
            self.view._tenant_display_name(_request()),
            "")
        # ZWNJ name kept.
        self.assertEqual(
            self.view._tenant_display_name(
                _request(slug="demo",
                         name="Demo\u200cShop")),
            "Demo\u200cShop")
