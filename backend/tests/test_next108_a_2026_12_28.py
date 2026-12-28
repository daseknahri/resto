"""Kepoli next108 Track A: billing/signup/settings-import.

Residual (next107 A) verified on base: tenant header overlong
text, unknown plan_code shape, slug charset beyond whitespace,
domain shape beyond whitespace/duplicate, and empty
name/slug/schema_name imported silently pre-wipe. Export writes
name<=200, slug slugify-output<=50, schema_name<=63, plan_code
external lowercase slug shape (unknown future codes keep the
clone lane), plan_name<=100, domains hostname-shaped. A header
no export could write refuses pre-wipe. Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TransactionTestCase


def _noop_ctx(*a, **k):
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=None)
    cm.__exit__ = MagicMock(return_value=False)
    return cm


class Next108ATenantHeaderShapeTests(TransactionTestCase):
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
            {"name": ""}, {"name": "   "}, {"name": "x" * 201},
            {"slug": ""}, {"slug": "Chez-Karim"},
            {"slug": "chez.karim"}, {"slug": "chez!karim"},
            {"slug": "a" * 51},
            {"schema_name": ""}, {"schema_name": "Chez_Karim"},
            {"schema_name": "chez.karim"},
            {"schema_name": "a" * 64},
            {"plan_code": "PRO"}, {"plan_code": "pro!"},
            {"plan_code": "a" * 51},
            {"plan_name": "x" * 101},
            {"domains": ["https://a.example"]},
            {"domains": ["a.example:8000"]},
            {"domains": ["a.example/path"]},
            {"domains": ["-a.example"]},
            {"domains": ["a-.example"]},
            {"domains": ["a..example"]},
            {"domains": [".a.example"]},
            {"domains": ["a.example."]},
            {"domains": ["a_example.com"]},
            {"domains": ["a" * 64 + ".example"]},
            {"domains": ["a" * 250 + ".example"]},
            {"domains": ["A.example", "a.example"]},
        )
        for block in bad_blocks:
            with self.subTest(block=repr(block)[:80]):
                summary, error, patches = self._import(
                    {"tenant": block, "categories": []})
                self.assertIsNotNone(error)
                self.assertIn("tenant", str(error))
                self.assertIsNone(summary)
                patches["Category"].objects.all.return_value.delete \
                    .assert_not_called()

    def test_sound_foreign_header_and_clone_still_pass(self):
        # Clone/future lane: unknown lowercase plan_code and a
        # stored uppercase domain (DNS case-insensitive) pass;
        # exact column bounds pass.
        for block in (
                {"name": "x" * 200, "slug": "a" * 50,
                 "schema_name": "a" * 63,
                 "plan_code": "enterprise",
                 "plan_name": "x" * 100,
                 "domains": ["chez-karim.example.com",
                             "localhost", "A.example",
                             "a" * 63 + ".example"]},
                {"name": "Chez Karim", "slug": "chez_karim-2",
                 "schema_name": "chez_karim-2",
                 "plan_code": "basic", "plan_name": "Basic",
                 "domains": []},
                {"plan_code": "", "plan_name": ""},
                {},
        ):
            with self.subTest(block=repr(block)[:80]):
                summary, error, _patches = self._import(
                    {"tenant": block, "categories": []})
                self.assertIsNone(error)
                self.assertEqual(summary["categories"], 0)
