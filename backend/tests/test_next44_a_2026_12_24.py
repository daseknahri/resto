"""Kepoli next44 Track A: settings-import unknown row keys.

Carried (next43 residual): unknown keys inside category / dish /
option / table rows were silently ignored -- a typo'd key (``prce``
for ``price``, ``is_publishd``) imported after the menu wipe with
the default value instead of refusing. Unknown row keys now refuse
in validation, before any wipe; export-shaped rows (exactly the
keys the export writes) pass unchanged. Wallet OFF.
"""
from django.test import TransactionTestCase


class Next44ATests(TransactionTestCase):
    def test_settings_import_unknown_row_keys_refused(self):
        from sales.views import _validate_settings_import_payload as validate

        cases = [
            # Unknown category key (typo of is_published).
            ([{"name": "Mains", "is_publishd": False}], None),
            # Unknown dish key (typo of price: dish would import at 0).
            ([{"name": "Mains",
               "dishes": [{"name": "Tagine", "prce": "45.00"}]}], None),
            # Unknown option key (typo of price_delta).
            ([{"name": "Mains",
               "dishes": [{"name": "Tagine", "price": "45.00",
                           "options": [{"name": "Extra",
                                        "price_delt": "5.00"}]}]}], None),
            # Unknown table key (typo of is_active).
            (None, [{"label": "T1", "is_activ": False}]),
            # Non-string keys are unknown too.
            ([{"name": "Mains", 1: "x"}], None),
            (None, [{"label": "T1", 2: "x"}]),
        ]
        for categories, tables in cases:
            with self.subTest(categories=categories, tables=tables):
                with self.assertRaises(ValueError):
                    validate(categories, tables)

    def test_settings_import_export_shaped_rows_pass(self):
        from sales.views import _validate_settings_import_payload as validate

        # Exactly the keys _build_tenant_settings_export_payload writes.
        validate(
            [{"super_category": "food", "name": "Mains",
              "name_i18n": {"fr": "Plats"}, "slug": "mains",
              "description": "Main dishes",
              "description_i18n": {"fr": "Plats principaux"},
              "image_url": "https://example.com/mains.jpg",
              "position": 0, "is_published": True,
              "dishes": [{"name": "Tagine",
                          "name_i18n": {"fr": "Tajine"},
                          "slug": "tagine", "description": "Slow cooked",
                          "description_i18n": {},
                          "price": "45.00", "currency": "MAD",
                          "image_url": "/media/tagine.jpg",
                          "position": 0, "is_published": True,
                          "options": [{"name": "Extra olives",
                                       "name_i18n": {},
                                       "price_delta": "5.00",
                                       "is_required": False,
                                       "max_select": 1}]}]}],
            [{"label": "T1", "slug": "t1", "position": 0,
              "is_active": True}])
        validate([], [])
        validate(None, None)
