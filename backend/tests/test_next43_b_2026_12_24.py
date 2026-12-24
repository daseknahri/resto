"""Kepoli next43 Track B: fingerprint code whitespace + phone country.

Fresh: promo_code fingerprinted through the generic text norm, which
collapses internal whitespace runs -- "SAVE  10" / "SAVE\\t10" replayed
the "SAVE 10" order while checkout's strict_promo_code preserves
internal whitespace (a different, unmatched code). Carried-adjacent:
customer_phone fingerprinted as its last 9 digits, so a same-key
replay with a different country code (+33 vs +212, same national
digits) returned the first order and the driver kept the old number.
Code whitespace and country code are part of the lane; clean
respellings (case/outer whitespace, Moroccan trunk/country forms)
still match. Wallet OFF.
"""
from django.test import TransactionTestCase


class Next43BTests(TransactionTestCase):
    def test_fingerprint_promo_code_whitespace_distinct(self):
        from menu.order_service import checkout_idempotency_fingerprint as fp

        base = {"items": [{"slug": "tagine", "qty": 1}]}
        clean = fp({**base, "promo_code": "SAVE 10"})
        # Outer whitespace / case respellings still match (checkout
        # strip+upper absorbs exactly those).
        self.assertEqual(fp({**base, "promo_code": "  save 10 "}), clean)
        for changed in ("SAVE  10", "SAVE\t10", "SAVE\n10", "SAVE10",
                        "SAVE 1 0", 123, ["SAVE 10"]):
            with self.subTest(promo_code=changed):
                self.assertNotEqual(
                    fp({**base, "promo_code": changed}), clean)
        # Blank / whitespace-only is absent, as at checkout.
        self.assertEqual(fp({**base, "promo_code": "   "}), fp(base))
        self.assertEqual(fp({**base, "promo_code": ""}), fp(base))

    def test_fingerprint_phone_country_code_distinct(self):
        from menu.order_service import checkout_idempotency_fingerprint as fp

        base = {"items": [{"slug": "tagine", "qty": 1}]}
        clean = fp({**base, "customer_phone": "+212612345678"})
        # Moroccan respellings of the same number still match.
        for same in ("0612345678", "00212612345678", "212612345678",
                     "+212 612-345-678", "(0612) 345 678", "612345678"):
            with self.subTest(customer_phone=same):
                self.assertEqual(
                    fp({**base, "customer_phone": same}), clean)
        # A different country code with the same national digits is a
        # different contact number; its own respellings match each
        # other, not the Moroccan lane.
        french = fp({**base, "customer_phone": "+33612345678"})
        self.assertNotEqual(french, clean)
        self.assertEqual(
            fp({**base, "customer_phone": "0033612345678"}), french)
        self.assertEqual(
            fp({**base, "customer_phone": "+33 6 12 34 56 78"}), french)
        for changed in ("+212712345678", "+2120612345678",
                        "+1612345678", "0612345679"):
            with self.subTest(customer_phone=changed):
                self.assertNotEqual(
                    fp({**base, "customer_phone": changed}), clean)
