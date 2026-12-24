"""Kepoli next48 Track A: overlong i18n text refused pre-wipe.

Carried (next47 residual): settings-import main text overlong
refuses pre-wipe (next42), but an overlong i18n translation was
silently truncated at the same bound -- the wipe imported with a
cut translation and no refusal, the silent-loss shape the other
refusals exist to prevent. Overlong i18n text (after strip, the
stored form) now refuses naming the field, on category / dish /
option alike; exact bounds and whitespace-padded exact bounds
still pass. Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TransactionTestCase


def _noop_ctx(*a, **k):
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=None)
    cm.__exit__ = MagicMock(return_value=False)
    return cm


class Next48ATests(TransactionTestCase):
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

    def test_overlong_i18n_refused_before_wipe(self):
        payloads = (
            {"categories": [{"name": "Mains", "slug": "mains",
                             "name_i18n": {"fr": "x" * 151},
                             "dishes": []}]},
            {"categories": [{"name": "Mains", "slug": "mains",
                             "description_i18n": {"fr": "x" * 1001},
                             "dishes": []}]},
            {"categories": [{"name": "Mains", "slug": "mains",
                             "dishes": [{
                                 "name": "Tagine", "slug": "tagine",
                                 "name_i18n": {"ar": "x" * 201}}]}]},
            {"categories": [{"name": "Mains", "slug": "mains",
                             "dishes": [{
                                 "name": "Tagine", "slug": "tagine",
                                 "description_i18n": {
                                     "ar": "x" * 1501}}]}]},
            {"categories": [{"name": "Mains", "slug": "mains",
                             "dishes": [{
                                 "name": "Tagine", "slug": "tagine",
                                 "options": [{
                                     "name": "Spicy",
                                     "name_i18n": {
                                         "fr": "x" * 151}}]}]}]},
        )
        for payload in payloads:
            with self.subTest(payload=str(payload)[:60]):
                summary, error, patches = self._import(payload)
                self.assertIsNotNone(error)
                self.assertIn("_i18n", str(error))
                self.assertIsNone(summary)
                patches["Category"].objects.all.return_value.delete \
                    .assert_not_called()

    def test_exact_bound_i18n_passes(self):
        from sales.views import _coerce_i18n_dict

        self.assertEqual(
            _coerce_i18n_dict({"fr": "x" * 150},
                              field_name="name_i18n", max_length=150),
            {"fr": "x" * 150})
        # Whitespace padding is stripped before storage, so a padded
        # exact-bound text is not overlong.
        self.assertEqual(
            _coerce_i18n_dict({"fr": "  " + "x" * 150 + "  "},
                              field_name="name_i18n", max_length=150),
            {"fr": "x" * 150})
        with self.assertRaises(ValueError):
            _coerce_i18n_dict({"fr": "x" * 151},
                              field_name="name_i18n", max_length=150)
