"""Kepoli next37 Track B: promo/text fingerprint lanes distinct.

Carried (next36 residual): fingerprint text lanes str()-normalised,
so a numeric promo_code (123456) fingerprinted as the digit string
"123456" and the direct-checkout promo lookup str()-coerced it
into matching a digit promo. Promo is now strict text at checkout
(bad_promo_code) and fingerprints distinctly when non-string.
Fresh: every other _idem_norm_text lane collapsed the same way
(customer_name 123 == "123", note ["x"] == "['x']", slug /
delivery_location_url likewise), so a same-key replay with a
changed garbage text lane returned the first order. Non-string
text lanes now fingerprint distinctly; clean respellings (case /
whitespace) still match. Wallet OFF.
"""
from django.test import TransactionTestCase


class Next37BTests(TransactionTestCase):
    def test_strict_promo_code(self):
        from menu.order_service import strict_promo_code

        self.assertEqual(strict_promo_code(None), "")
        self.assertEqual(strict_promo_code(""), "")
        self.assertEqual(strict_promo_code(" save10 "), "SAVE10")
        for bad in (123456, 12.5, True, ["SAVE10"], {"c": "SAVE10"}):
            with self.subTest(promo=bad):
                self.assertIsNone(strict_promo_code(bad))

    def test_fingerprint_text_garbage_distinct(self):
        from menu.order_service import checkout_idempotency_fingerprint as fp

        base = {"items": [{"slug": "tagine", "qty": 1}],
                "customer_name": "123", "promo_code": "123456",
                "delivery_location_url": "https://maps.example/1"}
        clean = fp(base)
        # Harmless respellings still match.
        self.assertEqual(fp({**base, "customer_name": " 123 "}), clean)
        self.assertEqual(fp({**base, "promo_code": " 123456 "}), clean)
        for changed in (
                {**base, "promo_code": 123456},
                {**base, "promo_code": ["123456"]},
                {**base, "customer_name": 123},
                {**base, "customer_name": ["123"]},
                {**base, "delivery_address": ["Rue 1"]},
                {**base, "delivery_location_url": 123},
                {**base, "items": [{"slug": 123, "qty": 1}]},
                {**base, "items": [{"slug": "tagine", "qty": 1,
                                     "note": ["spicy"]}]}):
            with self.subTest(changed=changed):
                self.assertNotEqual(fp(changed), clean)
        # Note list vs its repr string must differ too.
        note_list = fp({"items": [{"slug": "tagine", "qty": 1,
                                   "note": ["spicy"]}]})
        note_repr = fp({"items": [{"slug": "tagine", "qty": 1,
                                   "note": "['spicy']"}]})
        self.assertNotEqual(note_list, note_repr)
