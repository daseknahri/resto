"""Kepoli next44 Track B: fingerprint choice-lane case.

Carried (next43 residual): restaurant / locale / payment_method /
fulfillment_type fingerprinted through the generic text norm
(lower-case + whitespace collapse). Sweep result: restaurant and
payment_method are lower-cased by BOTH checkout lanes (marketplace
slug lookup, cash intent) so lower-casing is correct there and is
pinned. But direct checkout's fulfillment_type / locale are exact
ChoiceFields -- "PICKUP" / "EN" are refused -- while the fingerprint
merged them onto the clean order, so a same-key replay returned the
first order (and its tracking token) instead of a mismatch. The
marketplace lane lower-cases fulfillment_type before use, so case
respellings still match there; locale is exact on both lanes.
Wallet OFF.
"""
from django.test import TransactionTestCase


class Next44BTests(TransactionTestCase):
    def test_fingerprint_fulfillment_locale_case_direct(self):
        from menu.order_service import checkout_idempotency_fingerprint as fp

        base = {"items": [{"slug": "tagine", "qty": 1}],
                "fulfillment_type": "pickup", "locale": "en"}
        clean = fp(base)
        # Outer-whitespace respellings still match (serializer trims).
        self.assertEqual(
            fp({**base, "fulfillment_type": " pickup ",
                "locale": " en "}), clean)
        for changed in ({"fulfillment_type": "PICKUP"},
                        {"fulfillment_type": "Pickup"},
                        {"fulfillment_type": "pick up"},
                        {"fulfillment_type": "pick  up"},
                        {"fulfillment_type": 123},
                        {"locale": "EN"},
                        {"locale": "En"},
                        {"locale": "e n"},
                        {"locale": 123}):
            with self.subTest(changed=changed):
                self.assertNotEqual(fp({**base, **changed}), clean)
        # Blank is absent, as at checkout.
        self.assertEqual(
            fp({**base, "fulfillment_type": "  ", "locale": ""}),
            fp({"items": base["items"]}))

    def test_fingerprint_marketplace_fulfillment_case_absorbed(self):
        from menu.order_service import checkout_idempotency_fingerprint as fp

        base = {"items": [{"slug": "tagine", "qty": 1}],
                "fulfillment_type": "pickup", "locale": "en"}
        clean = fp(base, source="marketplace")
        # Marketplace lower-cases fulfillment_type before use.
        self.assertEqual(
            fp({**base, "fulfillment_type": "PICKUP"},
               source="marketplace"), clean)
        self.assertEqual(
            fp({**base, "fulfillment_type": " Pickup "},
               source="marketplace"), clean)
        # Next45 B: marketplace ignores locale entirely, so it
        # canonicalises away; a different fulfillment still differs.
        self.assertEqual(
            fp({**base, "locale": "EN"}, source="marketplace"), clean)
        self.assertNotEqual(
            fp({**base, "fulfillment_type": "delivery"},
               source="marketplace"), clean)

    def test_fingerprint_restaurant_payment_case_pinned_lower(self):
        from menu.order_service import checkout_idempotency_fingerprint as fp

        base = {"items": [{"slug": "tagine", "qty": 1}],
                "restaurant": "chez-test", "payment_method": "cash"}
        clean = fp(base)
        # Both lanes lower-case these before lookup / cash intent.
        self.assertEqual(
            fp({**base, "restaurant": "CHEZ-TEST",
                "payment_method": "CASH"}), clean)
        self.assertEqual(
            fp({**base, "restaurant": " chez-test ",
                "payment_method": " Cash "}), clean)
        self.assertNotEqual(
            fp({**base, "payment_method": "card"}), clean)
        self.assertNotEqual(
            fp({**base, "restaurant": "other-place"}), clean)
