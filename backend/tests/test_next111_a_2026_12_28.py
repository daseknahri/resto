"""Kepoli next111 Track A: billing/signup/settings-import.

Fresh sibling verified on base: tenant header domains judged
IP/numeric-TLD shapes (next110) but a single-label domain
other than the pinned localhost dev domain, and a dotted
domain whose TLD is one letter or alphanumeric (example.c,
example.a1, example.1a -- no such TLD; provisioning writes
slug.<suffix> and real TLDs are alpha >=2 or xn-- punycode),
still imported pre-wipe. All refused pre-wipe; localhost,
chez.localhost, punycode TLD, and sound dotted domains still
pass. Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TransactionTestCase


def _noop_ctx(*a, **k):
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=None)
    cm.__exit__ = MagicMock(return_value=False)
    return cm


class Next111ATenantDomainTldTests(TransactionTestCase):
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

    def test_single_label_and_bad_tld_refused_before_wipe(self):
        bad_domains = (
            ["chez"],
            ["intranet"],
            ["chez-karim"],
            ["example.c"],
            ["example.a1"],
            ["example.1a"],
            ["chez.example.x"],
            ["demo.example.com", "chez"],
            ["demo.example.com", "example.a1"],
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

    def test_sound_domains_and_localhost_pin_still_pass(self):
        good_domains = (
            ["localhost"],
            ["LOCALHOST"],
            ["chez.localhost"],
            ["demo.example.com", "menu.chez.co.ma"],
            ["chez.example"],
            ["example.xn--p1ai"],
            ["123.example.com"],
            [],
        )
        for domains in good_domains:
            with self.subTest(domains=domains):
                payload = {"categories": [],
                           "tenant": {"domains": domains}}
                summary, error, _patches = self._import(payload)
                self.assertIsNone(error)
                self.assertEqual(summary["categories"], 0)
