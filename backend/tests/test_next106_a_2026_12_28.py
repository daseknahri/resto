"""Kepoli next106 Track A: billing/signup/settings-import.

Residuals (next105 A) verified on base: settings-import _money
canonicalised leading-zero money text ("007.00" -> 7.00, "-0.00"
-> 0.00) while _int refuses the same respelling (next105 A) and
export money strings are exact; exported_at strip-canonicalised
a padded stamp and fromisoformat accepted respellings no export
writes (date-only, space separator, naive no-offset, lowercase
z, colon-less offset) before the menu wipe. Lead notes control
lane is multiline deliberate, kept. Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TransactionTestCase


def _noop_ctx(*a, **k):
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=None)
    cm.__exit__ = MagicMock(return_value=False)
    return cm


class Next106AImportMoneyLeadingZeroTests(TransactionTestCase):
    def _validate(self, categories=None, tables=None):
        from sales.views import (
            _validate_settings_import_payload as validate)

        return validate(categories, tables)

    def test_leading_zero_money_refused_pre_wipe(self):
        for price in ("007.00", "00.50", "01", "-0.00", "+007.00"):
            with self.subTest(price=price):
                with self.assertRaises(ValueError):
                    self._validate([{"name": "Mains", "dishes": [
                        {"name": "Tagine", "price": price}]}])
        for delta in ("-007.00", "00.00", "-0.00", "+00.50"):
            with self.subTest(delta=delta):
                with self.assertRaises(ValueError):
                    self._validate([{"name": "Mains", "dishes": [
                        {"name": "Tagine", "price": "45.00",
                         "options": [{"name": "Extra",
                                      "price_delta": delta}]}]}])

    def test_exact_money_shapes_pass(self):
        # Export-exact money, zero, and the carried plain forms
        # (+99 sign lane) keep today's shape.
        for price in ("0.00", "0.50", "7.00", "10.00", "0", "+5.00"):
            with self.subTest(price=price):
                self._validate([{"name": "Mains", "dishes": [
                    {"name": "Tagine", "price": price,
                     "options": [{"name": "Extra",
                                  "price_delta": "-5.00"}]}]}])


class Next106AExportedAtExactTests(TransactionTestCase):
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

    def test_respelled_exported_at_refused_before_wipe(self):
        for stamp in (
                " 2026-12-24T00:00:00Z",
                "2026-12-24T00:00:00Z ",
                "2026-12-24",
                "2026-12-24 00:00:00+00:00",
                "2026-12-24T00:00:00",
                "2026-12-24T00:00:00z",
                "2026-12-24T00:00:00+0000",
                "2026-12-24T00:00+00:00",
                "2026-2-24T00:00:00Z",
                "2026-12-24T00:00:00.123Z"):
            with self.subTest(stamp=stamp):
                summary, error, patches = self._import(
                    {"exported_at": stamp, "categories": []})
                self.assertIsNotNone(error)
                self.assertIn("exported_at", str(error))
                self.assertIsNone(summary)
                patches["Category"].objects.all.return_value.delete \
                    .assert_not_called()

    def test_exact_export_stamps_pass(self):
        # timezone.now().isoformat() shape, the pinned Z shape
        # (next46), fractional microseconds, non-UTC offset.
        for stamp in ("2026-12-24T00:00:00+00:00",
                      "2026-12-24T00:00:00Z",
                      "2026-12-24T00:00:00.123456+00:00",
                      "2026-12-24T01:00:00+01:00"):
            with self.subTest(stamp=stamp):
                summary, error, _patches = self._import(
                    {"exported_at": stamp, "categories": []})
                self.assertIsNone(error)
                self.assertEqual(summary["categories"], 0)
