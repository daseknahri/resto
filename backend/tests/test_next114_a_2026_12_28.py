"""Kepoli next114 Track A: billing/signup/settings-import.

Fresh sibling verified on base: settings-import image_url
scheme/padding judged (next42/105), but the URL authority was
never judged -- a userinfo URL ("https://example.com@evil.com
/x.jpg", renders the evil host), a garbage/out-of-range port,
a backslash authority, a fragment, or a garbage host
(underscore / hyphen-edged / empty label) stored verbatim
pre-wipe. Present image URLs now judge exact authority shape:
http(s) on a plain dotted host or localhost, optional valid
port, no userinfo/backslash/fragment; /media/ and blank lanes
keep their pinned shapes. Wallet OFF.
"""
from django.test import TransactionTestCase


def _cat(**dish_kw):
    dish = {"name": "Tagine", "price": "45.00"}
    dish.update(dish_kw)
    return [{"name": "Mains", "dishes": [dish]}]


class Next114AImageUrlAuthorityTests(TransactionTestCase):
    def test_garbage_image_url_authority_refused(self):
        from sales.views import _validate_settings_import_payload as validate

        for bad in (
                "https://example.com@evil.com/x.jpg",
                "https://user:pass@example.com/x.jpg",
                "https://@example.com/x.jpg",
                "https://example.com:99999/x.jpg",
                "https://example.com:0/x.jpg",
                "https://example.com:abc/x.jpg",
                "https://example.com:/x.jpg",
                "https://example.com\\@evil.com/x.jpg",
                "https://example.com\\x.jpg",
                "https://example.com/x.jpg#frag",
                "https://exa_mple.com/x.jpg",
                "https://-example.com/x.jpg",
                "https://example-.com/x.jpg",
                "https://.example.com/x.jpg",
                "https://example..com/x.jpg",
                "https://example.com./x.jpg",
                "https://%65xample.com/x.jpg",
                "https://exam ple.com/x.jpg",
                "/media/dishes/x.jpg#frag",
                "/media\\dishes\\x.jpg",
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
                "http://example.com/x.jpg",
                "https://cdn.example.co.ma/dishes/x.jpg?w=800",
                "https://example.com:8443/x.jpg",
                "http://localhost:8000/media/x.jpg",
                "https://xn--bcher-kva.example.com/x.jpg",
                "/media/dishes/x.jpg",
                "/media/dishes/x.jpg?v=2",
                "", None,
        ):
            with self.subTest(image_url=good):
                validate(_cat(image_url=good), None)
                validate([{"name": "Mains", "image_url": good}], None)
