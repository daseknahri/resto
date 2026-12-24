"""Kepoli next42 Track A: settings-import image/slug/text bounds.

Carried (next41 residual): settings-import image_url scheme and slug
garbage were not swept -- a javascript:/data:/protocol-relative image
URL and a slug like "!!!" / "a b" were stored (slug silently rewritten
to the fallback) after the menu wipe. Fresh: overlong name/description/
label text was silently truncated at create. All refuse in validation,
before any wipe. Wallet OFF.
"""
from django.test import TransactionTestCase


def _cat(**dish_kw):
    dish = {"name": "Tagine", "price": "45.00"}
    dish.update(dish_kw)
    return [{"name": "Mains", "dishes": [dish]}]


class Next42ATests(TransactionTestCase):
    def test_settings_import_image_url_scheme_refused(self):
        from sales.views import _validate_settings_import_payload as validate

        for bad in ("javascript:alert(1)", "data:image/png;base64,AAAA",
                    "//evil.example/x.jpg", "ftp://example.com/x.jpg",
                    "https://", "not a url", "/etc/passwd",
                    "https://exa mple.com/x.jpg"):
            with self.subTest(dish_image_url=bad):
                with self.assertRaises(ValueError):
                    validate(_cat(image_url=bad), None)
            with self.subTest(category_image_url=bad):
                with self.assertRaises(ValueError):
                    validate([{"name": "Mains", "image_url": bad}], None)
        for good in ("https://example.com/x.jpg",
                     "http://example.com/x.jpg",
                     "/media/dishes/x.jpg", "", None):
            with self.subTest(image_url=good):
                validate(_cat(image_url=good), None)

    def test_settings_import_slug_garbage_refused(self):
        from sales.views import _validate_settings_import_payload as validate

        for bad in ("!!!", "a b", "a/b", "-abc", "abc-", "ABC",
                    "a" * 161):
            with self.subTest(category_slug=bad):
                with self.assertRaises(ValueError):
                    validate([{"name": "Mains", "slug": bad}], None)
            with self.subTest(super_category=bad):
                with self.assertRaises(ValueError):
                    validate([{"name": "Mains", "super_category": bad}],
                             None)
        for bad in ("!!!", "a b", "a" * 211):
            with self.subTest(dish_slug=bad):
                with self.assertRaises(ValueError):
                    validate(_cat(slug=bad), None)
        for bad in ("!!!", "a b", "a" * 56):
            with self.subTest(table_slug=bad):
                with self.assertRaises(ValueError):
                    validate(None, [{"label": "T1", "slug": bad}])
        validate([{"name": "Mains", "slug": "mains",
                   "super_category": "food-1",
                   "dishes": [{"name": "Tagine", "slug": "tagine-2",
                               "price": "45.00"}]}],
                 [{"label": "T1", "slug": "t1"}])
        validate(_cat(slug=""), None)

    def test_settings_import_overlong_text_refused(self):
        from sales.views import _validate_settings_import_payload as validate

        cases = [
            ([{"name": "x" * 151}], None),
            ([{"name": "Mains", "description": "x" * 1001}], None),
            (_cat(name="x" * 201), None),
            (_cat(description="x" * 1501), None),
            (_cat(options=[{"name": "x" * 151}]), None),
            (None, [{"label": "x" * 41}]),
        ]
        for categories, tables in cases:
            with self.subTest(categories=categories, tables=tables):
                with self.assertRaises(ValueError):
                    validate(categories, tables)
        validate([{"name": "x" * 150, "description": "x" * 1000,
                   "dishes": [{"name": "x" * 200,
                               "description": "x" * 1500,
                               "price": "1.00",
                               "options": [{"name": "x" * 150}]}]}],
                 [{"label": "x" * 40}])
