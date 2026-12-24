"""Kepoli next41 Track B: fingerprint slug-case/phone/int-crash lanes.

Fresh: item/branch slugs fingerprinted lower-cased while checkout
resolves them exact-case (slug="TAGINE" is items_unavailable,
branch="MAIN" is branch_unavailable), so a same-key replay with a
case-changed slug returned the first order; a letter-garbage phone
("abc", "+212612345678x") digit-stripped onto missing/the clean
phone while checkout refuses it; and int lanes crashed the
fingerprint (computed BEFORE the replay try-block, so a 500) on
Decimal NaN/Infinity/huge-exponent and on a >4300-digit qty string.
Garbage now fingerprints distinctly, clean respellings still match.
Wallet OFF.
"""
from decimal import Decimal

from django.test import TransactionTestCase


class Next41BTests(TransactionTestCase):
    def test_fingerprint_slug_case_distinct(self):
        from menu.order_service import checkout_idempotency_fingerprint as fp

        clean = fp({"items": [{"slug": "tagine", "qty": 1}],
                    "branch": "main"})
        self.assertEqual(
            fp({"items": [{"slug": " tagine ", "qty": 1}],
                "branch": " main "}), clean)
        self.assertNotEqual(
            fp({"items": [{"slug": "TAGINE", "qty": 1}],
                "branch": "main"}), clean)
        self.assertNotEqual(
            fp({"items": [{"slug": "tagine", "qty": 1}],
                "branch": "MAIN"}), clean)

    def test_fingerprint_phone_letter_garbage_distinct(self):
        from menu.order_service import checkout_idempotency_fingerprint as fp

        base = {"items": [{"slug": "tagine", "qty": 1}]}
        clean = fp({**base, "customer_phone": "+212612345678"})
        self.assertEqual(
            fp({**base, "customer_phone": "0612-345-678"}), clean)
        self.assertEqual(
            fp({**base, "customer_phone": "+212 612 345 678"}), clean)
        missing = fp(base)
        for bad in ("abc", "+212612345678x", "call-me", "++212612345678"):
            with self.subTest(phone=bad):
                changed = fp({**base, "customer_phone": bad})
                self.assertNotEqual(changed, clean)
                self.assertNotEqual(changed, missing)

    def test_fingerprint_int_crash_lanes_distinct_no_crash(self):
        from menu.order_service import checkout_idempotency_fingerprint as fp

        clean = fp({"items": [{"slug": "tagine", "qty": 1}]})
        self.assertEqual(
            fp({"items": [{"slug": "tagine", "qty": "1"}]}), clean)
        for bad in (Decimal("NaN"), Decimal("Infinity"),
                    Decimal("-Infinity"), Decimal("1e9999"),
                    "9" * 5000, 10 ** 5000):
            with self.subTest(qty=type(bad).__name__):
                self.assertNotEqual(
                    fp({"items": [{"slug": "tagine", "qty": bad}]}),
                    clean)
        self.assertNotEqual(
            fp({"items": [{"slug": "tagine", "qty": 1,
                           "option_ids": [Decimal("NaN")]}]}), clean)
        self.assertNotEqual(
            fp({"items": [{"slug": "tagine", "qty": 1}],
                "redeem_points": Decimal("Infinity")}), clean)
