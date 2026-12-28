"""Kepoli next115 Track B: money/checkout/fingerprint.

Fresh sibling verified on base: the no-key server
idempotency fingerprint joined its parts with "|" -- a part
carrying the separator (a raw amount / method / reference
from the request, e.g. driver-payout amount "10|cash" with
reference "b" vs amount "10", method "cash", reference
"a|b" shapes) collapsed two distinct money operations onto
one replay lane, so the second silently replayed the first
settlement. Parts are now length-prefixed before hashing:
garbage lanes stay distinct, while the canonical lanes
(same parts, int/str spelling of one id) keep replaying.
Wallet OFF.
"""
from django.test import TransactionTestCase


class Next115BServerFingerprintSeparatorTests(TransactionTestCase):
    def test_separator_parts_do_not_collide(self):
        from accounts.wallet_service import (
            server_idempotency_fingerprint as fp)

        pairs = (
            (("p", "a|b", "c"), ("p", "a", "b|c")),
            (("p", "a|", "b"), ("p", "a", "|b")),
            (("p", "|", ""), ("p", "", "|")),
            (("driverpayout:7", 1, 7, "10|cash", "a", "b"),
             ("driverpayout:7", 1, 7, "10", "cash", "a|b")),
            (("settle:3", 1, 3, 9, "10", "x|y"),
             ("settle:3", 1, 3, 9, "10|x", "y")),
            (("cashtopup:3:9", 1, 3, 9, "5", "r|1"),
             ("cashtopup:3:9", 1, 3, 9, "5|r", "1")),
            (("p", "a:b", "c"), ("p", "a", "b:c")),
            (("p", "1:a", ""), ("p", "1", "a")),
        )
        for left, right in pairs:
            with self.subTest(left=left, right=right):
                self.assertNotEqual(fp(*left), fp(*right))

    def test_canonical_lanes_still_replay(self):
        from accounts.wallet_service import (
            server_idempotency_fingerprint as fp)

        self.assertEqual(fp("p", 1, 7, "10.00"),
                         fp("p", 1, 7, "10.00"))
        # int / digit-string spelling of one id is one lane.
        self.assertEqual(fp("p", 7), fp("p", "7"))
        self.assertTrue(fp("p", 7).startswith("p:fp:"))
        self.assertNotEqual(fp("p", 7), fp("q", 7))
        self.assertNotEqual(fp("p", 7), fp("p", 8))
        self.assertNotEqual(fp("p", "10"), fp("p", "10.00"))
