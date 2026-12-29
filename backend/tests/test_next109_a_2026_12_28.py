"""Kepoli next109 Track A: billing/signup/settings-import.

Residual leads verified on base: the tenant header domains
list had no count cap (provisioning creates exactly one
primary domain; an export list is a handful at most), and
slug/schema_name could start with "-" / "_" (slugify output
never does -- it strips both; the droppable-schema house
regex starts alphanumeric; schema_name is the slug at
provisioning). Fresh sibling: a reserved slug/schema
(public/admin/api/menu/pg_* -- provisioning's
RESERVED_SLUGS, never a real tenant) and a "-"/"_"
plan_code start also imported. Empty plan_name/plan_code
pin kept. Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TransactionTestCase


def _noop_ctx(*a, **k):
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=None)
    cm.__exit__ = MagicMock(return_value=False)
    return cm


class Next109ATenantHeaderStartReservedCapTests(TransactionTestCase):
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

    def test_start_reserved_and_domains_cap_refused_before_wipe(self):
        bad_blocks = (
            {"slug": "-chez"}, {"slug": "_chez"},
            {"schema_name": "-chez"}, {"schema_name": "_chez"},
            {"plan_code": "-pro"}, {"plan_code": "_pro"},
            {"slug": "public"}, {"slug": "admin"},
            {"slug": "www"}, {"slug": "api"}, {"slug": "app"},
            {"slug": "menu"}, {"slug": "static"},
            {"slug": "media"}, {"slug": "mail"},
            {"slug": "information_schema"},
            {"slug": "pg_catalog"}, {"slug": "pg_toast"},
            {"slug": "pg_anything"},
            {"schema_name": "public"},
            {"schema_name": "pg_catalog"},
            {"schema_name": "pg_anything"},
            {"schema_name": "admin"},
            {"domains": [f"d{i}.example.com" for i in range(21)]},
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

    def test_sound_header_and_pins_still_pass(self):
        # Digit start (slugify of "9 Chez"), trailing "-"/"_"
        # (50-char truncation shape), near-reserved names,
        # exactly 20 domains, empty plan fields pin kept.
        for block in (
                {"slug": "9chez", "schema_name": "9chez",
                 "plan_code": "pro-2",
                 "domains": [f"d{i}.example.com"
                             for i in range(20)]},
                {"slug": "chez-", "schema_name": "chez_"},
                {"slug": "public-2", "schema_name": "public2"},
                {"slug": "pg", "schema_name": "pga"},
                {"slug": "admin-chez", "schema_name": "menu2"},
                {"plan_code": "", "plan_name": ""},
                {},
        ):
            with self.subTest(block=repr(block)[:80]):
                summary, error, _patches = self._import(
                    {"tenant": block, "categories": []})
                self.assertIsNone(error)
                self.assertEqual(summary["categories"], 0)
