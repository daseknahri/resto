"""Kepoli next110 Track A: billing/signup/settings-import.

Fresh-eyes residual verified on base: tenant header domains
could be IP/numeric-TLD shapes (provisioning writes
slug.<suffix>; a single-label "localhost" dev domain is the
next108 pin, kept and re-pinned here), name/plan_name could be padded or whitespace-only
respellings (empty plan_name pin kept), and exported_at could
be far-future (export stamps timezone.now()). All refused
pre-wipe; dotted dev domains (chez.localhost), empty plan
fields, and past/now stamps still pass. Wallet OFF.
"""
from datetime import datetime, timedelta, timezone as dt_tz
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TransactionTestCase


def _noop_ctx(*a, **k):
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=None)
    cm.__exit__ = MagicMock(return_value=False)
    return cm


class Next110ATenantHeaderDomainNameStampTests(TransactionTestCase):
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

    def test_ip_padded_future_refused_before_wipe(self):
        future = (datetime.now(dt_tz.utc)
                  + timedelta(days=30)).isoformat()
        bad_payloads = (
            {"tenant": {"domains": ["1.2.3.4"]}},
            {"tenant": {"domains": ["example.123"]}},
            {"tenant": {"domains": ["chez.example.com", "10.0.0.1"]}},
            {"tenant": {"name": " Chez Demo"}},
            {"tenant": {"name": "Chez Demo "}},
            {"tenant": {"plan_name": " Pro"}},
            {"tenant": {"plan_name": "Pro "}},
            {"tenant": {"plan_name": "   "}},
            {"exported_at": future},
            {"exported_at": "9999-12-31T00:00:00+00:00"},
        )
        for extra in bad_payloads:
            with self.subTest(extra=repr(extra)[:80]):
                payload = {"categories": []}
                payload.update(extra)
                summary, error, patches = self._import(payload)
                self.assertIsNotNone(error)
                self.assertIsNone(summary)
                patches["Category"].objects.all.return_value.delete \
                    .assert_not_called()

    def test_sound_header_and_pins_still_pass(self):
        now_stamp = datetime.now(dt_tz.utc).isoformat()
        good_payloads = (
            {"tenant": {"domains": ["chez.localhost"]}},
            {"tenant": {"domains": ["localhost"]}},
            {"tenant": {"domains": ["demo.example.com",
                                     "menu.chez.co.ma"]}},
            {"tenant": {"name": "Chez Demo", "plan_name": "Pro"}},
            {"tenant": {"plan_code": "", "plan_name": ""}},
            {"tenant": {}},
            {"exported_at": "2026-12-24T00:00:00+00:00"},
            {"exported_at": now_stamp},
        )
        for extra in good_payloads:
            with self.subTest(extra=repr(extra)[:80]):
                payload = {"categories": []}
                payload.update(extra)
                summary, error, _patches = self._import(payload)
                self.assertIsNone(error)
                self.assertEqual(summary["categories"], 0)
