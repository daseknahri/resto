"""Kepoli next43 Track A: settings-import duplicate slugs + profile keys.

Carried (next42 residual): duplicate slugs in a settings import were
silently uniquified (``mains`` -> ``mains-2``) after the menu wipe, so
the imported menu's URLs differed from the payload with no refusal;
and unknown profile keys were silently ignored by the serializer lane
(a typo'd key imported as a no-op profile update). Both refuse in
validation, before any wipe. Export-shaped payloads (including the
read-only profile keys an export carries) pass unchanged. Wallet OFF.
"""
from django.test import TransactionTestCase


class Next43ATests(TransactionTestCase):
    def test_settings_import_duplicate_slugs_refused(self):
        from sales.views import _validate_settings_import_payload as validate

        cases = [
            # Explicit duplicate category slugs.
            ([{"name": "Mains", "slug": "mains"},
              {"name": "Other", "slug": "mains"}], None),
            # Derived duplicate: same name, no slug either time.
            ([{"name": "Mains"}, {"name": "Mains"}], None),
            # Explicit slug collides with a derived slug.
            ([{"name": "Mains", "slug": "specials"},
              {"name": "Specials"}], None),
            # Duplicate dish slugs across categories (dish slugs are
            # one namespace in the import).
            ([{"name": "Mains",
               "dishes": [{"name": "Tagine", "slug": "tagine",
                           "price": "45.00"}]},
              {"name": "Grills",
               "dishes": [{"name": "Tagine 2", "slug": "tagine",
                           "price": "50.00"}]}], None),
            # Derived duplicate dish slugs in one category.
            ([{"name": "Mains",
               "dishes": [{"name": "Tagine", "price": "45.00"},
                          {"name": "Tagine", "price": "50.00"}]}], None),
            # Duplicate table slugs, explicit and derived.
            (None, [{"label": "T1", "slug": "t1"},
                    {"label": "T2", "slug": "t1"}]),
            (None, [{"label": "Terrace"}, {"label": "Terrace"}]),
        ]
        for categories, tables in cases:
            with self.subTest(categories=categories, tables=tables):
                with self.assertRaises(ValueError):
                    validate(categories, tables)
        # Distinct slugs pass; the same slug in different namespaces
        # (category vs dish vs table) is not a duplicate.
        validate(
            [{"name": "Mains", "slug": "mains",
              "dishes": [{"name": "Mains", "slug": "mains",
                          "price": "45.00"}]},
             {"name": "Grills", "slug": "grills",
              "dishes": [{"name": "Kefta", "slug": "kefta",
                          "price": "50.00"}]}],
            [{"label": "Mains", "slug": "mains"}])

    def test_settings_import_unknown_profile_keys_refused(self):
        from sales.views import _validate_settings_import_payload as validate

        for profile in ({"name": "Chez Test"},
                        {"tagline": "Hi", "bogus_key": 1},
                        {"whatsapp_number": "+212600000000"},
                        {1: "x"}):
            with self.subTest(profile=profile):
                with self.assertRaises(ValueError):
                    validate(None, None, profile)
        # Known keys pass, including the read-only keys an export
        # carries (capabilities / is_open_now / published_at /
        # prep_eta_* / menu_only_mode / delivery pricing).
        validate(None, None, {
            "tagline": "Hi", "language": "fr", "is_open": True,
            "capabilities": {}, "is_open_now": True,
            "published_at": None, "prep_eta_min": 10,
            "prep_eta_max": 20, "menu_only_mode": False,
            "delivery_base_fee": "5.00",
        })
        validate(None, None, {})
        validate(None, None, None)
