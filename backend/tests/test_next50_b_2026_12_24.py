"""Kepoli next50 Track B: marketplace identity-ignored lanes.

Carried (next49 residual): signed-in marketplace guest_cod is
ignored by the lane (intent needs a guest) but still
fingerprinted, so a same-key retry respelling it false-
mismatched. Same shape opposite identity: a guest's use_wallet
is ignored (``is True and linked is not None``) yet True
fingerprinted distinct from off. Canonicalise exactly those
identity-ignored lanes; guest guest_cod and signed-in use_wallet
still change the fingerprint, direct lane unchanged. Wallet OFF.
"""
from django.test import TransactionTestCase


class Next50BTests(TransactionTestCase):
    def _fp(self, data, customer_id=None, source="marketplace"):
        from menu.order_service import \
            checkout_idempotency_fingerprint as fp
        return fp(data, customer_id=customer_id, source=source)

    def test_signed_in_guest_cod_ignored_guest_intent_counts(self):
        base = {"items": [{"slug": "tagine", "qty": 1}],
                "fulfillment_type": "delivery", "restaurant": "demo"}
        signed_off = self._fp(base, customer_id=7)
        for spelling in (True, "true", "1", 1, "yes", [], {}):
            with self.subTest(spelling=spelling):
                self.assertEqual(
                    self._fp({**base, "guest_cod": spelling},
                             customer_id=7),
                    signed_off)
        # Guest intent still counts (next49 spellings).
        guest_off = self._fp(base)
        self.assertNotEqual(
            self._fp({**base, "guest_cod": True}), guest_off)
        self.assertNotEqual(signed_off, guest_off)
        # Direct lane unchanged: signed-in guest_cod still distinct.
        direct_off = self._fp(base, customer_id=7, source="direct")
        self.assertNotEqual(
            self._fp({**base, "guest_cod": True}, customer_id=7,
                     source="direct"),
            direct_off)

    def test_guest_use_wallet_ignored_signed_in_counts(self):
        base = {"items": [{"slug": "tagine", "qty": 1}],
                "fulfillment_type": "pickup", "restaurant": "demo"}
        guest_off = self._fp(base)
        self.assertEqual(
            self._fp({**base, "use_wallet": True}), guest_off)
        signed_off = self._fp(base, customer_id=7)
        self.assertNotEqual(
            self._fp({**base, "use_wallet": True}, customer_id=7),
            signed_off)
        # Direct lane unchanged: guest use_wallet still distinct.
        direct_off = self._fp(base, source="direct")
        self.assertNotEqual(
            self._fp({**base, "use_wallet": True}, source="direct"),
            direct_off)
