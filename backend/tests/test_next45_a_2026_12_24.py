"""Kepoli next45 Track A: settings-import unknown top-level keys.

Carried (next44 residual): unknown keys at the top level of a tenant
settings import (and beside the mode/payload wrapper) were silently
ignored -- a typo'd ``categorie`` beside a valid ``profile`` imported
the profile only and reported success, the menu never replaced.
Unknown top-level / wrapper keys now refuse before any wipe; the
export shape (version/exported_at/tenant/profile/categories/
table_links) and the bare-body ``mode`` fallback still pass.
Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TransactionTestCase


def _noop_ctx(*a, **k):
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=None)
    cm.__exit__ = MagicMock(return_value=False)
    return cm


class Next45ATests(TransactionTestCase):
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

    def test_unknown_top_level_keys_refused_before_wipe(self):
        bad_payloads = (
            # Typo'd section beside a valid one: profile-only import
            # used to report success with the menu untouched.
            {"profile": {}, "categorie": [{"name": "Mains"}]},
            {"categories": [], "table_link": [{"label": "T1"}]},
            {"categories": [], "profle": {}},
            {"categories": [], 1: "x"},
        )
        for payload in bad_payloads:
            with self.subTest(payload=payload):
                summary, error, patches = self._import(payload)
                self.assertIsNotNone(error)
                self.assertIn("unknown keys", str(error))
                self.assertIsNone(summary)
                patches["Category"].objects.all.return_value.delete \
                    .assert_not_called()

    def test_unknown_wrapper_keys_refused(self):
        from sales.views import AdminTenantSettingsImportView

        for body in (
                {"mode": "dry_run", "payload": {"categories": []},
                 "categorie": [{"name": "Mains"}]},
                {"mode": "dry_run", "payload": {"categories": []},
                 "table_links": [{"label": "T1"}]}):
            with self.subTest(body=body):
                resp = AdminTenantSettingsImportView().post(
                    SimpleNamespace(data=body, user=None), tenant_id=999999)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), "bad_body")

    def test_export_shape_and_bare_mode_still_pass(self):
        summary, error, _patches = self._import({
            "version": 2,
            "exported_at": "2026-12-24T00:00:00+00:00",
            "tenant": {"id": 7, "slug": "demo"},
            "categories": [{"name": "Mains", "slug": "mains",
                            "dishes": []}],
            "table_links": [{"label": "T1", "slug": "t1"}],
        })
        self.assertIsNone(error)
        self.assertEqual(summary["categories"], 1)
        self.assertEqual(summary["table_links"], 1)
        # Bare-body fallback: mode rides inside the payload.
        summary, error, _patches = self._import(
            {"mode": "dry_run", "categories": []})
        self.assertIsNone(error)
        self.assertEqual(summary["categories"], 0)
