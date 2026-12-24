"""Kepoli next49 Track B: marketplace guest_cod/schedule lanes.

Fresh: next40 modelled guest_cod as direct-checkout ``is True``
only, but the marketplace lane accepts True/"true"/"1"/1 as COD
intent (accounts/views) and treats every other spelling as no
intent -- yet the fingerprint kept "true"/"1"/1 garbage-distinct
from True and "yes"/0 distinct from off, so a same-key retry
respelling the intent false-mismatched. Marketplace now
canonicalises exactly that lane; direct keeps is-True strictness.
Same shape: a falsy scheduled_for (0/False/[]/{}) is no schedule
in the marketplace lane (``if _sched_raw:``) yet fingerprinted
distinct. Wallet OFF.
"""
from django.test import TransactionTestCase


class Next49BTests(TransactionTestCase):
    def _fp(self, data, source="marketplace"):
        from menu.order_service import \
            checkout_idempotency_fingerprint as fp
        return fp(data, source=source)

    def test_marketplace_guest_cod_spellings(self):
        base = {"items": [{"slug": "tagine", "qty": 1}],
                "fulfillment_type": "delivery", "restaurant": "demo"}
        off = self._fp(base)
        on = self._fp({**base, "guest_cod": True})
        self.assertNotEqual(on, off)
        for spelling in ("true", "1", 1, 1.0):
            with self.subTest(spelling=spelling):
                self.assertEqual(
                    self._fp({**base, "guest_cod": spelling}), on)
        # Every other spelling is no intent in the lane.
        for spelling in (False, None, "", "yes", "TRUE", 0, [], {}):
            with self.subTest(spelling=spelling):
                self.assertEqual(
                    self._fp({**base, "guest_cod": spelling}), off)
        # Direct lane is is-True only: garbage stays distinct.
        direct_off = self._fp(base, source="direct")
        direct_on = self._fp({**base, "guest_cod": True},
                             source="direct")
        for spelling in ("true", "1", 1, "yes"):
            with self.subTest(direct=spelling):
                changed = self._fp({**base, "guest_cod": spelling},
                                   source="direct")
                self.assertNotEqual(changed, direct_off)
                self.assertNotEqual(changed, direct_on)

    def test_marketplace_falsy_schedule_is_no_schedule(self):
        base = {"items": [{"slug": "tagine", "qty": 1}],
                "fulfillment_type": "pickup", "restaurant": "demo"}
        clean = self._fp(base)
        for spelling in (0, False, [], {}, "", None):
            with self.subTest(spelling=spelling):
                self.assertEqual(
                    self._fp({**base, "scheduled_for": spelling}),
                    clean)
        # A truthy garbage schedule is refused by the lane:
        # distinct, never the clean order.
        for spelling in ("tomorrow", 123, ["2026-12-25"]):
            with self.subTest(spelling=spelling):
                self.assertNotEqual(
                    self._fp({**base, "scheduled_for": spelling}),
                    clean)
        # Direct serializer refuses falsy garbage: distinct there.
        direct_clean = self._fp(base, source="direct")
        for spelling in (0, False, []):
            with self.subTest(direct=spelling):
                self.assertNotEqual(
                    self._fp({**base, "scheduled_for": spelling},
                             source="direct"),
                    direct_clean)
