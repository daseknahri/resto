"""Kepoli next116 Track A: billing/signup/settings-import.

Recorded lead verified on base: settings-import image_url
encoded traversal refused (next115), but a literal unencoded
"." / ".." path segment in an absolute image_url without "%"
("https://example.com/../secret.jpg", "/media/./x.jpg")
stored verbatim pre-wipe and rendered as an <img> src no
export writes. Present image URLs now judge literal dot
segments in the path; dotted filenames, query strings,
/media/ and blank lanes keep their pinned shapes.
Wallet OFF.
"""
from django.test import TransactionTestCase


def _cat(**dish_kw):
    dish = {"name": "Tagine", "price": "45.00"}
    dish.update(dish_kw)
    return [{"name": "Mains", "dishes": [dish]}]


class Next116AImageUrlLiteralDotSegmentTests(TransactionTestCase):
    def test_literal_dot_segment_image_url_refused(self):
        from sales.views import _validate_settings_import_payload as validate

        for bad in (
                "https://example.com/../secret.jpg",
                "https://example.com/./x.jpg",
                "https://example.com/dishes/../secret.jpg",
                "https://example.com/dishes/./x.jpg",
                "https://example.com/dishes/..",
                "https://example.com/dishes/.",
                "https://example.com/../x.jpg?w=800",
                "http://localhost:8000/media/../secret.jpg",
                "/media/./x.jpg",
                "/media/dishes/./x.jpg",
                "/media/dishes/../secret.jpg",
                "/media/..",
        ):
            with self.subTest(dish_image_url=bad):
                with self.assertRaises(ValueError):
                    validate(_cat(image_url=bad), None)
            with self.subTest(category_image_url=bad):
                with self.assertRaises(ValueError):
                    validate([{"name": "Mains", "image_url": bad}], None)

    def test_sound_image_urls_and_pins_still_pass(self):
        from sales.views import _validate_settings_import_payload as validate

        for good in (
                "https://example.com/x.jpg",
                "https://example.com/dishes/x..jpg",
                "https://example.com/dishes/.hidden.jpg",
                "https://example.com/dishes/.../x.jpg",
                "https://example.com/x.jpg?next=../menu",
                "https://example.com/x.jpg?next=/./menu",
                "https://cdn.example.co.ma/dishes/x%20y.jpg?w=800",
                "http://localhost:8000/media/x.jpg",
                "/media/dishes/x.jpg",
                "/media/dishes/x..jpg?v=2",
                "", None,
        ):
            with self.subTest(image_url=good):
                validate(_cat(image_url=good), None)
                validate([{"name": "Mains", "image_url": good}], None)
