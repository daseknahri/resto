"""Kepoli next47 Track A: duplicate normalised i18n locale refused.

Fresh (next46 family): settings-import i18n dicts normalise locale
keys (strip/lower/underscore->hyphen) but a duplicate after
normalisation -- {"EN": ..., "en": ...} or {"en_US": ...,
"en-us": ...} -- silently overwrote the first translation, so the
menu wipe imported with one translation lost and no refusal, the
silent-loss shape the unknown-key/duplicate-slug refusals exist to
prevent. A duplicate normalised locale carrying two real texts now
refuses pre-wipe; an empty side (dropped anyway) and distinct
locales still pass. Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TransactionTestCase


def _noop_ctx(*a, **k):
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=None)
    cm.__exit__ = MagicMock(return_value=False)
    return cm


class Next47ATests(TransactionTestCase):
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

    def test_duplicate_normalised_locale_refused_before_wipe(self):
        bad_i18n = (
            {"EN": "Mains", "en": "Other"},
            {"en": "Mains", " en ": "Other"},
            {"en_US": "Mains", "en-us": "Other"},
            {"fr": "Plats", "FR": "Autres"},
            {"ar-ma": "x", "ar_MA": "y"},
        )
        for i18n in bad_i18n:
            with self.subTest(i18n=i18n):
                summary, error, patches = self._import({"categories": [
                    {"name": "Mains", "slug": "mains",
                     "name_i18n": i18n, "dishes": []}]})
                self.assertIsNotNone(error)
                self.assertIn("name_i18n", str(error))
                self.assertIsNone(summary)
                patches["Category"].objects.all.return_value.delete \
                    .assert_not_called()

    def test_duplicate_locale_on_dish_and_option_refused(self):
        payloads = (
            {"categories": [{"name": "Mains", "slug": "mains",
                             "dishes": [{
                                 "name": "Tagine", "slug": "tagine",
                                 "description_i18n": {
                                     "FR": "x", "fr": "y"}}]}]},
            {"categories": [{"name": "Mains", "slug": "mains",
                             "dishes": [{
                                 "name": "Tagine", "slug": "tagine",
                                 "options": [{
                                     "name": "Spicy",
                                     "name_i18n": {
                                         "en_US": "x",
                                         "en-us": "y"}}]}]}]},
        )
        for payload in payloads:
            with self.subTest(payload=payload):
                summary, error, _patches = self._import(payload)
                self.assertIsNotNone(error)
                self.assertIsNone(summary)

    def test_distinct_and_empty_side_locales_still_pass(self):
        for i18n in ({"en": "Mains", "fr": "Plats", "ar-ma": "x"},
                     {"EN": "", "en": "Mains"},
                     {"en": "Mains", "EN": "  "},
                     {"en_US": "Mains"},
                     {}):
            with self.subTest(i18n=i18n):
                summary, error, _patches = self._import({"categories": [
                    {"name": "Mains", "slug": "mains",
                     "name_i18n": i18n, "dishes": []}]})
                self.assertIsNone(error)
                self.assertEqual(summary["categories"], 1)
