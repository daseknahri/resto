"""Kepoli next112 Track A: billing/signup/settings-import.

Fresh sibling verified on base: tenant header domains judged
TLD shape (next111, xn-- punycode TLD allowed) but a garbage
punycode label anywhere else -- "xn--.example.com",
"xn--a-.example.com", "xn---a.example.com" -- and a
hyphen-edged punycode TLD ("example.xn--a-") still imported
pre-wipe; no export writes an xn-- label that is not real
punycode (xn-- plus alnum groups joined by single hyphens).
All refused pre-wipe; sound punycode labels/TLD, localhost
pin, and plain domains still pass. Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TransactionTestCase


def _noop_ctx(*a, **k):
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=None)
    cm.__exit__ = MagicMock(return_value=False)
    return cm


class Next112ATenantDomainPunycodeTests(TransactionTestCase):
    def _import(self, payload):
        from sales.views import _apply_tenant_settings_import

        patches = {}
        for name in ("Category", "ComboComponent", "Dish",
                     "DishOption", "TableLink", "SuperCategory"):
            patcher = patch(f"sales.views.{name}")
            patches[name] = patcher.start()
            self.addCleanup(patcher.stop)
        patches["SuperCategory"].objects.all.return_value = []
        tenant = SimpleNamespace(id=7, slug="demo", schema_name="demo")
        with patch("sales.views.transaction"), \
                patch("sales.views.schema_context", _noop_ctx), \
                patch("sales.views.get_or_create_default_super_category",
                      return_value=SimpleNamespace(id=1, slug="menu")):
            try:
                summary = _apply_tenant_settings_import(
                    tenant=tenant, payload=payload)
                error = None
            except ValueError as exc:
                summary, error = None, exc
        return summary, error, patches

    def test_garbage_punycode_labels_refused_before_wipe(self):
        bad_domains = (
            ["xn--.example.com"],
            ["xn--a-.example.com"],
            ["xn---a.example.com"],
            ["xn--a--.example.com"],
            ["chez.xn--.com"],
            ["example.xn--a-"],
            ["example.xn---a"],
            ["XN--A-.example.com"],
            ["xn---bcher.example.com"],
            ["xn--a--b.example.com"],
            ["xn----a.example.com"],
            ["chez.example.xn---com"],
            ["demo.example.com", "xn--.example.com"],
            ["demo.example.com", "xn---a.example.com"],
        )
        for domains in bad_domains:
            with self.subTest(domains=domains):
                payload = {"categories": [],
                           "tenant": {"domains": domains}}
                summary, error, patches = self._import(payload)
                self.assertIsNotNone(error)
                self.assertIsNone(summary)
                patches["Category"].objects.all.return_value.delete \
                    .assert_not_called()

    def test_sound_punycode_and_pins_still_pass(self):
        good_domains = (
            ["xn--bcher-kva.example.com"],
            ["xn--p1ai.example.com"],
            ["example.xn--p1ai"],
            ["chez.xn--bcher-kva.ch"],
            ["localhost"],
            ["chez.localhost"],
            ["demo.example.com", "menu.chez.co.ma"],
            [],
        )
        for domains in good_domains:
            with self.subTest(domains=domains):
                payload = {"categories": [],
                           "tenant": {"domains": domains}}
                summary, error, _patches = self._import(payload)
                self.assertIsNone(error)
                self.assertEqual(summary["categories"], 0)
