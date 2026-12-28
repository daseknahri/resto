"""Kepoli next86 Track C: tenancy haversine range + profile pair.

Fresh (next85 C residuals): tenancy haversine_km returns 0.0
for unparseable coords (kept -- fee/dispatch callers expect a
float, never a raise), but out-of-range coords (999 degrees)
still minted a bogus distance at unguarded call sites (routing
factor distance), while valid_coord and the accounts
_haversine_km (next85) range-check. Out-of-range now reads as
unparseable 0.0; the (0,0) split is pinned (valid_coord treats
null-island as no coordinate, haversine still measures from
it). Profile lat/lng pair completeness: an explicit half-pair
(one set, other null -- in the payload or against the stored
instance) stored cleanly and read as no-distance everywhere;
the effective pair must now be both set or both null when
either key is written. Wallet OFF.
"""
import math
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from tenancy.delivery_pricing import haversine_km, valid_coord
from tenancy.routing import road_distance_km
from tenancy.serializers import ProfileSerializer


class Next86CHaversineRangeTests(SimpleTestCase):
    def test_out_of_range_reads_unparseable(self):
        bad = (
            (999, 0, 35.7, -5.8), (35.7, 181, 35.7, -5.8),
            (-90.1, 0, 0, 0), (0, -180.1, 0, 0),
            (90.0001, 0, 0, 0), (0, 180.0001, 0, 0),
            ("999", 0, 35.7, -5.8),
        )
        for coords in bad:
            with self.subTest(coords=repr(coords)):
                self.assertEqual(haversine_km(*coords), 0.0)

    def test_unparseable_contract_kept(self):
        for coords in ((None, 0, 0, 0), ("1e1", 0, 0, 0),
                       (True, 0, 0, 0), (math.inf, 0, 0, 0),
                       (0, math.nan, 0, 0)):
            with self.subTest(coords=repr(coords)):
                self.assertEqual(haversine_km(*coords), 0.0)

    def test_in_range_still_measures(self):
        # Tangier -> Casablanca is roughly 290 km straight-line.
        dist = haversine_km(35.78, -5.81, 33.59, -7.62)
        self.assertTrue(250 < dist < 330, dist)
        self.assertGreater(haversine_km(90, 180, -90, -180), 0)
        self.assertEqual(haversine_km(35.7, -5.8, 35.7, -5.8), 0.0)

    def test_null_island_split_pinned(self):
        self.assertFalse(valid_coord(0, 0))
        self.assertGreater(haversine_km(0, 0, 0, 1), 100)

    def test_road_distance_out_of_range_zero(self):
        with patch("tenancy.routing._osrm_base_url",
                   return_value=""):
            self.assertEqual(
                road_distance_km(999, 0, 35.7, -5.8), 0.0)
            self.assertGreater(
                road_distance_km(35.78, -5.81, 35.9, -5.81), 0)


class Next86CProfilePairTests(SimpleTestCase):
    def test_explicit_half_pair_refused(self):
        for data in ({"lat": 35.7, "lng": None},
                     {"lat": None, "lng": -5.8}):
            with self.subTest(data=repr(data)):
                s = ProfileSerializer(data=data, partial=True)
                self.assertFalse(s.is_valid())

    def test_half_pair_against_instance_refused(self):
        instance = SimpleNamespace(
            lat=35.7, lng=-5.8,
            is_menu_temporarily_disabled=False,
            menu_disabled_note="", is_menu_published=False,
            menu_only_mode=False)
        for data in ({"lat": None}, {"lng": None}):
            with self.subTest(data=repr(data)):
                s = ProfileSerializer(
                    instance, data=data, partial=True)
                self.assertFalse(s.is_valid())

    def test_complete_pairs_still_pass(self):
        for data in ({"lat": 35.7, "lng": -5.8},
                     {"lat": None, "lng": None},
                     {}):
            with self.subTest(data=repr(data)):
                s = ProfileSerializer(data=data, partial=True)
                self.assertTrue(s.is_valid(), s.errors)
        instance = SimpleNamespace(
            lat=35.7, lng=-5.8,
            is_menu_temporarily_disabled=False,
            menu_disabled_note="", is_menu_published=False,
            menu_only_mode=False)
        s = ProfileSerializer(
            instance, data={"lat": 36.0}, partial=True)
        self.assertTrue(s.is_valid(), s.errors)
        s = ProfileSerializer(
            instance, data={"lat": None, "lng": None},
            partial=True)
        self.assertTrue(s.is_valid(), s.errors)
