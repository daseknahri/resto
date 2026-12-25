"""Kepoli next74 Track C: stored fee_tiers read-belt strictness.

Fresh (next73 C residual: stored legacy fee_tiers read-side belt
in models.compute_fee): compute_fee parsed stored JSON tiers
with float(), so respelled text (underscore 1_0, exponent 1e1,
Arabic-Indic/fullwidth digits) counted as a tier fee/km cap, a
bool fee read as 1.0, and NaN/Infinity fee/km passed the
fee<0 / km<=0 checks (NaN compares False) and could be returned
as the delivery fee -- while _validate_fee_tiers (next68)
refuses respelled tiers at write time. Plain decimal text only
for string tier values; respelled/bool/non-finite tiers are
skipped like other malformed tiers. Numbers/plain unchanged.
Wallet OFF.
"""
import math

from django.test import SimpleTestCase

RESPELLED_10 = ("1_0", "10.0_0", "1e1", "1E1",
                "\u0661\u0660", "\uff11\uff10")


def _zone(tiers):
    from accounts.models import DeliveryZone

    return DeliveryZone(name="Z", city="Tanger", fee_tiers=tiers)


class Next74CTests(SimpleTestCase):
    def test_respelled_bool_nonfinite_tiers_skipped(self):
        for raw in RESPELLED_10:
            with self.subTest(raw=raw):
                # Respelled stored fee: tier skipped, no fee.
                zone = _zone([{"km_up_to": None, "fee": raw}])
                self.assertEqual(zone.compute_fee(5), 0.0)
                # Respelled stored km cap: tier skipped, the
                # plain catch-all tier wins instead.
                zone = _zone([{"km_up_to": raw, "fee": 7},
                              {"km_up_to": None, "fee": 9}])
                self.assertEqual(zone.compute_fee(5), 9.0)
        for bad_fee in (True, float("nan"), float("inf"),
                        "nan", "inf"):
            with self.subTest(bad_fee=bad_fee):
                zone = _zone([{"km_up_to": None, "fee": bad_fee}])
                self.assertEqual(zone.compute_fee(5), 0.0)
        for bad_km in (True, float("nan"), float("inf")):
            with self.subTest(bad_km=bad_km):
                zone = _zone([{"km_up_to": bad_km, "fee": 7},
                              {"km_up_to": None, "fee": 9}])
                self.assertEqual(zone.compute_fee(5), 9.0)

    def test_plain_tiers_still_pass(self):
        zone = _zone([{"km_up_to": "10", "fee": "7.50"},
                      {"km_up_to": None, "fee": 9}])
        self.assertEqual(zone.compute_fee(5), 7.5)
        self.assertEqual(zone.compute_fee(15), 9.0)
        zone = _zone([{"km_up_to": 3, "fee": 2.5},
                      {"km_up_to": None, "fee": 5.0}])
        self.assertEqual(zone.compute_fee(2), 2.5)
        self.assertEqual(zone.compute_fee(50), 5.0)
        # Existing pins unchanged: empty/malformed tiers -> 0.
        self.assertEqual(_zone([]).compute_fee(5), 0.0)
        self.assertEqual(
            _zone([{"km_up_to": None, "fee": "abc"}]).compute_fee(5),
            0.0)
        self.assertEqual(
            _zone([{"km_up_to": -1, "fee": 7}]).compute_fee(5), 0.0)
        self.assertFalse(math.isnan(
            _zone([{"km_up_to": None, "fee": 4}]).compute_fee(5)))
