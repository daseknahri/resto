"""Kepoli next74 Track A: delivery-pricing float-text strictness.

Fresh (next73 A residual: delivery radius/distance/coord float()
text lanes): compute_delivery_fee parsed the stored radius and
the distance with float(), and valid_coord/haversine_km parsed
coordinates with float(), so respelled text (underscore 1_0,
exponent 1e1, Arabic-Indic/fullwidth digits) silently became a
radius/distance/coordinate never typed in plain form -- while
the radius write door (_strict_delivery_radius_km, next62) and
stored pricing _dec (next73) refuse respelled text. Plain
decimal text only for string values; respelled radius reads as
unconfigured, respelled distance as unknown, respelled coords
as unparseable. Numbers/plain text unchanged. Wallet OFF.
"""
from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase

RESPELLED_10 = ("1_0", "10.0_0", "1e1", "1E1",
                "\u0661\u0660", "\uff11\uff10")
RESPELLED_LAT = ("3_5.7", "3.57e1", "\u0663\u0665.\u0667",
                 "\uff13\uff15.\uff17")


def _profile(**over):
    base = dict(delivery_fee=10, delivery_base_fee=0,
                delivery_per_km=0, delivery_free_over=0,
                delivery_radius_km=None, delivery_commission_pct=0)
    base.update(over)
    return SimpleNamespace(**base)


class Next74ATests(SimpleTestCase):
    def test_respelled_radius_distance_coords_refused(self):
        from tenancy.delivery_pricing import (
            compute_delivery_fee, haversine_km, valid_coord)

        for raw in RESPELLED_10:
            with self.subTest(raw=raw):
                # Respelled stored radius = unconfigured: a 15 km
                # order is not out of range and pays the flat fee.
                result = compute_delivery_fee(
                    _profile(delivery_radius_km=raw), distance_km=15)
                self.assertFalse(result["out_of_range"])
                self.assertEqual(result["fee"], Decimal("10.00"))
                # Respelled distance = unknown: no distance echo,
                # no out-of-range trip against a plain radius.
                result = compute_delivery_fee(
                    _profile(delivery_radius_km=5), distance_km=raw)
                self.assertIsNone(result["distance_km"])
                self.assertFalse(result["out_of_range"])
                self.assertEqual(result["fee"], Decimal("10.00"))
        for raw in RESPELLED_LAT:
            with self.subTest(raw=raw):
                self.assertFalse(valid_coord(raw, "-5.8"))
                self.assertFalse(valid_coord("35.7", raw))
                self.assertEqual(
                    haversine_km(raw, -5.8, 35.8, -5.9), 0.0)

    def test_plain_radius_distance_coords_still_pass(self):
        from tenancy.delivery_pricing import (
            compute_delivery_fee, haversine_km, valid_coord)

        result = compute_delivery_fee(
            _profile(delivery_radius_km="10"), distance_km=15)
        self.assertTrue(result["out_of_range"])
        result = compute_delivery_fee(
            _profile(delivery_radius_km=10), distance_km=" 10 ")
        self.assertEqual(result["distance_km"], 10.0)
        self.assertFalse(result["out_of_range"])
        self.assertTrue(valid_coord("35.7", "-5.8"))
        self.assertTrue(valid_coord(35.7, -5.8))
        self.assertGreater(
            haversine_km("35.7", "-5.8", "35.8", "-5.9"), 0.0)
        self.assertAlmostEqual(
            haversine_km("35.7", "-5.8", "35.8", "-5.9"),
            haversine_km(35.7, -5.8, 35.8, -5.9))
        # Non-string numerics keep base float() semantics.
        from fractions import Fraction
        self.assertTrue(valid_coord(Decimal("35.7"), Fraction(-58, 10)))
        self.assertGreater(
            haversine_km(Decimal("35.7"), -5.8, 35.8, -5.9), 0.0)
        # Existing pins unchanged.
        self.assertFalse(valid_coord(True, True))
        self.assertFalse(valid_coord("nan", "-5.8"))
        self.assertEqual(haversine_km(True, 1, 2, 2), 0.0)
        result = compute_delivery_fee(
            _profile(delivery_radius_km="nan"), distance_km=15)
        self.assertFalse(result["out_of_range"])
        result = compute_delivery_fee(_profile(), distance_km="inf")
        self.assertIsNone(result["distance_km"])
