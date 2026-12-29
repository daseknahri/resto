"""Kepoli next118 Track A: billing/signup/settings-import.

Fresh sibling verified on base: settings-import image_url
authority/host shape judged (next114) and DEL/C1 controls
refused (next117), but a fake punycode label in the image
host (xn--a, xn--abc, xn---a -- not real IDNA punycode,
the tenant-domain rule next112/113 and tokeninfo hd/picture
rule next117) stored verbatim pre-wipe. Present image URLs
now refuse an xn-- host label that does not IDNA-decode to
non-ASCII text and round-trip; sound punycode, localhost,
/media/ and blank lanes keep their pinned shapes. Wallet OFF.
"""
from django.test import TransactionTestCase


def _cat(**dish_kw):
    dish = {"name": "Tagine", "price": "45.00"}
    dish.update(dish_kw)
    return [{"name": "Mains", "dishes": [dish]}]


class Next118AImageUrlFakePunycodeHostTests(TransactionTestCase):
    def test_fake_punycode_image_host_refused(self):
        from sales.views import _validate_settings_import_payload as validate

        for bad in (
                "https://xn--a.example.com/x.jpg",
                "https://xn--abc.example.com/x.jpg",
                "https://xn---a.example.com/x.jpg",
                "https://example.xn--a1/x.jpg",
                "http://cdn.xn--abc.co.ma/x.jpg?w=800",
        ):
            with self.subTest(dish_image_url=bad):
                with self.assertRaises(ValueError):
                    validate(_cat(image_url=bad), None)
            with self.subTest(category_image_url=bad):
                with self.assertRaises(ValueError):
                    validate([{"name": "Mains", "image_url": bad}], None)

    def test_sound_punycode_and_pins_still_pass(self):
        from sales.views import _validate_settings_import_payload as validate

        for good in (
                "https://example.com/x.jpg",
                "https://xn--bcher-kva.example.com/x.jpg",
                "https://XN--BCHER-KVA.example.com/x.jpg",
                "https://cdn.example.co.ma/dishes/x%20y.jpg?w=800",
                "http://localhost:8000/media/x.jpg",
                "/media/dishes/x.jpg",
                "", None,
        ):
            with self.subTest(image_url=repr(good)):
                validate(_cat(image_url=good), None)
                validate([{"name": "Mains", "image_url": good}], None)
