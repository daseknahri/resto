"""Kepoli next119 Track A: billing/signup/settings-import.

Fresh sibling verified on base: settings-import image_url
authority/host shape judged (next114) and fake punycode
refused (next118), but the image host TLD/length was never
judged -- a numeric/one-letter/alphanumeric TLD
(example.123, example.c, example.a1), a garbage IP-like
host (999.999.999.999, 1.2.3.4.5, leading-zero octets
browsers read as octal) or a host past the 253-char DNS
cap stored verbatim pre-wipe, while the tenant-domain
rule (next110/111) refuses all three. Present image URLs
now refuse those hosts; sound dotted hosts, sound
punycode, localhost, a plain valid IPv4 literal, /media/
and blank lanes keep their pinned shapes. Wallet OFF.
"""
from django.test import TransactionTestCase


def _cat(**dish_kw):
    dish = {"name": "Tagine", "price": "45.00"}
    dish.update(dish_kw)
    return [{"name": "Mains", "dishes": [dish]}]


class Next119AImageUrlHostTldTests(TransactionTestCase):
    def test_garbage_image_host_tld_refused(self):
        from sales.views import _validate_settings_import_payload as validate

        overlong_host = ".".join(["a" * 63, "b" * 63, "c" * 63,
                                  "d" * 63, "com"])
        for bad in (
                "https://example.123/x.jpg",
                "https://example.c/x.jpg",
                "https://example.a1/x.jpg",
                "https://example.1a/x.jpg",
                "https://999.999.999.999/x.jpg",
                "https://256.1.1.1/x.jpg",
                "https://1.2.3.4.5/x.jpg",
                "https://0177.0.0.1/x.jpg",
                "https://127.000.0.1/x.jpg",
                f"https://{overlong_host}/x.jpg",
        ):
            with self.subTest(dish_image_url=bad):
                with self.assertRaises(ValueError):
                    validate(_cat(image_url=bad), None)
            with self.subTest(category_image_url=bad):
                with self.assertRaises(ValueError):
                    validate([{"name": "Mains", "image_url": bad}], None)

    def test_sound_hosts_and_pins_still_pass(self):
        from sales.views import _validate_settings_import_payload as validate

        host_253 = ".".join(["a" * 63, "b" * 63, "c" * 63, "d" * 61])
        for good in (
                "https://example.com/x.jpg",
                "https://cdn.example.co.ma/dishes/x.jpg?w=800",
                "https://xn--bcher-kva.example.com/x.jpg",
                "https://example.xn--bcher-kva/x.jpg",
                "https://chez.localhost/x.jpg",
                "http://localhost:8000/media/x.jpg",
                "http://127.0.0.1:8000/media/x.jpg",
                "https://192.168.1.10/x.jpg",
                f"https://{host_253}/x.jpg",
                "/media/dishes/x.jpg",
                "", None,
        ):
            with self.subTest(image_url=repr(good)):
                validate(_cat(image_url=good), None)
                validate([{"name": "Mains", "image_url": good}], None)
