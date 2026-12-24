"""Kepoli next51 Track B: marketplace coord absorb modelled.

Fresh: the marketplace lane parses delivery_lat/lng through
``_parse_coord`` -- out-of-range, garbage, bool, container and
non-finite coords all absorb to None (stored as no pin), yet the
fingerprint kept each spelling distinct/bad, so a same-key retry
respelling an absorbed coord false-mismatched instead of
replaying. Canonicalise exactly the marketplace absorb; valid
pins still count, direct lane (serializer refuses those coords)
unchanged. Wallet OFF.
"""
from django.test import TransactionTestCase


class Next51BTests(TransactionTestCase):
    def _fp(self, data, customer_id=None, source="marketplace"):
        from menu.order_service import \
            checkout_idempotency_fingerprint as fp
        return fp(data, customer_id=customer_id, source=source)

    def test_marketplace_absorbed_coords_canonicalise(self):
        base = {"items": [{"slug": "tagine", "qty": 1}],
                "fulfillment_type": "delivery", "restaurant": "demo"}
        no_pin = self._fp(base)
        for lane, bad in (
                ("delivery_lat", 999), ("delivery_lat", -999),
                ("delivery_lat", "abc"), ("delivery_lat", True),
                ("delivery_lat", []), ("delivery_lat", {}),
                ("delivery_lat", float("inf")),
                ("delivery_lat", float("nan")),
                ("delivery_lng", 181), ("delivery_lng", -181),
                ("delivery_lng", "33.5x"), ("delivery_lng", False)):
            with self.subTest(lane=lane, bad=bad):
                self.assertEqual(
                    self._fp({**base, lane: bad}), no_pin)
        # A valid pin still counts, respellings still match.
        pinned = self._fp({**base, "delivery_lat": 33.5,
                           "delivery_lng": -7.6})
        self.assertNotEqual(pinned, no_pin)
        self.assertEqual(
            self._fp({**base, "delivery_lat": "33.500000",
                      "delivery_lng": "-7.6"}),
            pinned)
        # One valid + one absorbed keeps the valid half.
        self.assertEqual(
            self._fp({**base, "delivery_lat": 33.5,
                      "delivery_lng": 999}),
            self._fp({**base, "delivery_lat": 33.5}))
        # Direct lane unchanged: refused coords stay distinct.
        direct_no_pin = self._fp(base, source="direct")
        self.assertNotEqual(
            self._fp({**base, "delivery_lat": 999},
                     source="direct"),
            direct_no_pin)
        self.assertNotEqual(
            self._fp({**base, "delivery_lat": "abc"},
                     source="direct"),
            direct_no_pin)
