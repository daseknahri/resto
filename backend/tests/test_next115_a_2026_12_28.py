"""Kepoli next115 Track A: billing/signup/settings-import.

Fresh sibling verified on base: settings-import image_url
authority judged (next114), but the path/query percent shape
was never judged -- a garbage percent escape ("%zz", "%2"),
an encoded traversal ("/media/%2e%2e/secret", "%2e%2e%2f"),
or an encoded control character ("%0a", "%00") stored
verbatim pre-wipe and rendered as an <img> src no export
writes. Present image URLs now judge exact percent shape:
every "%" is a hex escape, no decoded control characters,
no decoded "." / ".." path segment; sound escapes, query
strings, /media/ and blank lanes keep their pinned shapes.
Wallet OFF.
"""
from django.test import TransactionTestCase


def _cat(**dish_kw):
    dish = {"name": "Tagine", "price": "45.00"}
    dish.update(dish_kw)
    return [{"name": "Mains", "dishes": [dish]}]


class Next115AImageUrlPercentShapeTests(TransactionTestCase):
    def test_garbage_percent_image_url_refused(self):
        from sales.views import _validate_settings_import_payload as validate

        for bad in (
                "https://example.com/%zz.jpg",
                "https://example.com/x%2.jpg",
                "https://example.com/x%.jpg",
                "https://example.com/x.jpg?w=%zz",
                "https://example.com/%2e%2e/secret.jpg",
                "https://example.com/%2E%2E%2Fsecret.jpg",
                "https://example.com/dishes/%2e/x.jpg",
                "https://example.com/x%0a.jpg",
                "https://example.com/x%00.jpg",
                "https://example.com/x%1f.jpg",
                "https://example.com/x%7f.jpg",
                "/media/%2e%2e/secret.jpg",
                "/media/dishes/%2e%2e%2fsecret.jpg",
                "/media/dishes/x%zz.jpg",
                "/media/dishes/x%0d.jpg",
        ):
            with self.subTest(dish_image_url=bad):
                with self.assertRaises(ValueError):
                    validate(_cat(image_url=bad), None)
            with self.subTest(category_image_url=bad):
                with self.assertRaises(ValueError):
                    validate([{"name": "Mains", "image_url": bad}], None)

    def test_sound_percent_image_urls_and_pins_still_pass(self):
        from sales.views import _validate_settings_import_payload as validate

        for good in (
                "https://example.com/x.jpg",
                "https://cdn.example.co.ma/dishes/x%20y.jpg?w=800",
                "https://example.com/dishes/caf%C3%A9.jpg",
                "https://example.com/x.jpg?next=%2Fmenu%3Fq%3D1",
                "https://example.com/a%2Fb.jpg",
                "http://localhost:8000/media/x.jpg",
                "/media/dishes/x.jpg",
                "/media/dishes/x%20y.jpg?v=2",
                "", None,
        ):
            with self.subTest(image_url=good):
                validate(_cat(image_url=good), None)
                validate([{"name": "Mains", "image_url": good}], None)
