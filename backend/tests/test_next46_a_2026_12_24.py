"""Kepoli next46 Track A: settings-import header values validated.

Carried (next45 residual): import ``version`` / ``tenant`` block
values were not validated -- a future-format export (version 999),
a garbage tenant block, or a non-date ``exported_at`` imported
silently and wiped the menu, exactly the mis-import the unknown-key
refusals (next44/45) exist to prevent. Header values now refuse
pre-wipe when malformed; a foreign-tenant export still imports
(clone lane), old version 1 and current version 2 pass, and a bare
payload with no header still passes. Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TransactionTestCase


def _noop_ctx(*a, **k):
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=None)
    cm.__exit__ = MagicMock(return_value=False)
    return cm


class Next46ATests(TransactionTestCase):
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

    def test_bad_version_refused_before_wipe(self):
        # Heavy34 union: version 3 is the current export version
        # (heavy33-C shop fields); 4+ is the future-format refusal.
        for version in (999, 4, 0, -1, "2", True, 2.0, [2], None):
            with self.subTest(version=version):
                summary, error, patches = self._import(
                    {"version": version, "categories": []})
                self.assertIsNotNone(error)
                self.assertIn("version", str(error))
                self.assertIsNone(summary)
                patches["Category"].objects.all.return_value.delete \
                    .assert_not_called()

    def test_bad_exported_at_and_tenant_block_refused(self):
        bad_payloads = (
            {"exported_at": "not-a-date", "categories": []},
            {"exported_at": 123, "categories": []},
            {"exported_at": ["2026-12-24"], "categories": []},
            {"exported_at": "", "categories": []},
            {"tenant": "demo", "categories": []},
            {"tenant": ["demo"], "categories": []},
            {"tenant": {"unknown_key": 1}, "categories": []},
            {"tenant": {"id": "7"}, "categories": []},
            {"tenant": {"id": True}, "categories": []},
            {"tenant": {"name": 123}, "categories": []},
            {"tenant": {"slug": 123}, "categories": []},
            {"tenant": {"is_active": "yes"}, "categories": []},
            {"tenant": {"domains": "demo.example"}, "categories": []},
            {"tenant": {"domains": [123]}, "categories": []},
        )
        for payload in bad_payloads:
            with self.subTest(payload=payload):
                summary, error, patches = self._import(payload)
                self.assertIsNotNone(error)
                self.assertIsNone(summary)
                patches["Category"].objects.all.return_value.delete \
                    .assert_not_called()

    def test_export_header_and_clone_still_pass(self):
        # Current + old export versions, full header, foreign tenant
        # (clone lane: values differ from the target, shape is sound).
        for version in (1, 2):
            with self.subTest(version=version):
                summary, error, _patches = self._import({
                    "version": version,
                    "exported_at": "2026-12-24T00:00:00Z",
                    "tenant": {
                        "id": 99, "name": "Other", "slug": "other",
                        "schema_name": "other", "is_active": True,
                        "lifecycle_status": "active",
                        "plan_code": "p1", "plan_name": "Menu",
                        "domains": ["other.example"],
                    },
                    "categories": [{"name": "Mains", "slug": "mains",
                                    "dishes": []}],
                    "table_links": [{"label": "T1", "slug": "t1"}],
                })
                self.assertIsNone(error)
                self.assertEqual(summary["categories"], 1)
        # No header at all / partial tenant block still pass.
        for payload in ({"categories": []},
                        {"tenant": {}, "categories": []},
                        {"tenant": {"slug": "demo"}, "categories": []},
                        {"mode": "dry_run", "categories": []}):
            with self.subTest(payload=payload):
                summary, error, _patches = self._import(payload)
                self.assertIsNone(error)
                self.assertEqual(summary["categories"], 0)
