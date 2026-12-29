"""Kepoli next117 Track A: billing/signup/settings-import.

Fresh sibling verified on base: settings-import image_url
encoded/literal traversal refused (next115/116) and literal
C0/space refused, but a literal DEL/C1 control character
(\\x7f, \\x80-\\x9f) or an encoded C1 control (%c2%80,
%c2%85, %c2%9f) in an image_url stored verbatim pre-wipe.
Present image URLs now refuse DEL/C1 controls literal or
decoded; sound escapes, non-ASCII letters, /media/ and
blank lanes keep their pinned shapes. Wallet OFF.
"""
from django.test import TransactionTestCase


def _cat(**dish_kw):
    dish = {"name": "Tagine", "price": "45.00"}
    dish.update(dish_kw)
    return [{"name": "Mains", "dishes": [dish]}]


class Next117AImageUrlDelC1ControlTests(TransactionTestCase):
    def test_del_c1_control_image_url_refused(self):
        from sales.views import _validate_settings_import_payload as validate

        for bad in (
                "https://example.com/x\x7f.jpg",
                "https://example.com/x\x80y.jpg",
                "https://example.com/x\x9fy.jpg",
                "https://example.com/x.jpg?w=\x7f800",
                "/media/x\x7f.jpg",
                "/media/dishes/x\x84y.jpg",
                "https://example.com/x%c2%80y.jpg",
                "https://example.com/x%c2%85y.jpg",
                "https://example.com/x%c2%9fy.jpg",
                "/media/x%c2%80y.jpg",
        ):
            with self.subTest(dish_image_url=repr(bad)):
                with self.assertRaises(ValueError):
                    validate(_cat(image_url=bad), None)
            with self.subTest(category_image_url=repr(bad)):
                with self.assertRaises(ValueError):
                    validate([{"name": "Mains", "image_url": bad}], None)

    def test_sound_image_urls_and_pins_still_pass(self):
        from sales.views import _validate_settings_import_payload as validate

        for good in (
                "https://example.com/x.jpg",
                "https://example.com/dishes/caf\xe9.jpg",
                "https://example.com/dishes/caf%C3%A9.jpg?w=800",
                "https://cdn.example.co.ma/dishes/x%20y.jpg?w=800",
                "http://localhost:8000/media/x.jpg",
                "/media/dishes/x.jpg",
                "/media/dishes/x..jpg?v=2",
                "", None,
        ):
            with self.subTest(image_url=repr(good)):
                validate(_cat(image_url=good), None)
                validate([{"name": "Mains", "image_url": good}], None)
