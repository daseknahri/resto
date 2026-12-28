"""Kepoli next107 Track A: billing/signup/settings-import.

Residual (next106 A) verified on base: tenant header block
values beyond shape imported silently before the menu wipe --
negative/zero/huge tenant.id, control text in tenant
name/slug/schema_name/lifecycle_status/plan fields, a garbage
lifecycle_status no export writes, whitespace in slug-like
fields, and empty/whitespace/duplicate domains. Header values
are never applied (clone lane stays: a foreign tenant header
with sound shape still imports), but a header no export could
write is a mis-import and refuses pre-wipe. Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TransactionTestCase


def _noop_ctx(*a, **k):
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=None)
    cm.__exit__ = MagicMock(return_value=False)
    return cm


class Next107ATenantHeaderValuesTests(TransactionTestCase):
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

    def test_garbage_tenant_header_refused_before_wipe(self):
        bad_blocks = (
            {"id": -1}, {"id": 0}, {"id": 2 ** 63},
            {"name": "Chez\nKarim"}, {"name": "Chez\x00Karim"},
            {"slug": "my slug"}, {"slug": " demo"},
            {"slug": "demo\x7f"},
            {"schema_name": "my schema"},
            {"schema_name": "demo\t"},
            {"lifecycle_status": "garbage"},
            {"lifecycle_status": "ACTIVE"},
            {"lifecycle_status": "active "},
            {"plan_code": "pro plan"}, {"plan_code": "pro\n"},
            {"plan_name": "Full\x00POS"},
            {"domains": [""]}, {"domains": ["  "]},
            {"domains": ["a.example", "a.example"]},
            {"domains": ["a example.com"]},
            {"domains": ["a.example\n"]},
        )
        for block in bad_blocks:
            with self.subTest(block=block):
                summary, error, patches = self._import(
                    {"tenant": block, "categories": []})
                self.assertIsNotNone(error)
                self.assertIn("tenant", str(error))
                self.assertIsNone(summary)
                patches["Category"].objects.all.return_value.delete \
                    .assert_not_called()

    def test_sound_foreign_header_and_clone_still_pass(self):
        # Clone lane: foreign values, sound shape. Empty
        # lifecycle/plan fields are export-possible (getattr
        # defaults / no plan); empty domains list too.
        for block in (
                {"id": 99, "name": "Other Place", "slug": "other",
                 "schema_name": "other", "is_active": False,
                 "lifecycle_status": "suspended",
                 "plan_code": "pro", "plan_name": "Pro",
                 "domains": ["other.example", "www.other.example"]},
                {"id": 1, "name": "Chez Karim", "slug": "chez-karim",
                 "schema_name": "chez_karim", "is_active": True,
                 "lifecycle_status": "", "plan_code": "",
                 "plan_name": "", "domains": []},
                {"lifecycle_status": "canceled"},
                {"lifecycle_status": "active"},
                {},
        ):
            with self.subTest(block=block):
                summary, error, _patches = self._import(
                    {"tenant": block, "categories": []})
                self.assertIsNone(error)
                self.assertEqual(summary["categories"], 0)
