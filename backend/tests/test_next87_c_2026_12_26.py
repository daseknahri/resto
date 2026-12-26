"""Kepoli next87 Track C: OSRM float lane belt.

Residual (next86 C): with DELIVERY_OSRM_URL configured,
road_distance_km fed raw coords to float() for the cache key
and interpolated them raw into the OSRM URL -- respelled text
("3_5.7", "3.57e1"), booleans (True -> 1.0) and out-of-range
points (999 degrees) minted a routed distance, while the
factor lane (haversine_km, next86) reads them unparseable
0.0. A negative/non-finite OSRM distance also broke the
non-negative contract. Plain finite in-range coords only now
(same _plain_float lane as haversine); anything else returns
None so the caller falls back to the factor distance (0.0
for garbage). The (0,0) split and the legacy stored half-pair
(unrelated profile edits unblocked) are pinned, not changed.
Wallet OFF.
"""
import math
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.test import SimpleTestCase

from tenancy.routing import (
    _osrm_distance_km,
    _osrm_route,
    road_distance_km,
    road_route,
)
from tenancy.serializers import ProfileSerializer

BASE = "http://osrm:5000"
GOOD = (35.78, -5.81, 35.90, -5.81)


def _resp(payload):
    resp = MagicMock()
    resp.ok = True
    resp.json.return_value = payload
    return resp


def _distance_payload(meters=5000):
    return {"code": "Ok", "routes": [{"distance": meters}]}


class Next87COsrmCoordTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_garbage_coords_never_reach_osrm(self):
        bad = (
            ("3_5.7", -5.81, 35.90, -5.81),
            ("3.57e1", -5.81, 35.90, -5.81),
            (True, -5.81, 35.90, -5.81),
            (999, -5.81, 35.90, -5.81),
            (35.78, -181, 35.90, -5.81),
            (math.inf, -5.81, 35.90, -5.81),
            (35.78, math.nan, 35.90, -5.81),
            (None, -5.81, 35.90, -5.81),
        )
        for coords in bad:
            with self.subTest(coords=repr(coords)):
                with patch("requests.get") as mock_get:
                    mock_get.return_value = _resp(
                        _distance_payload())
                    self.assertIsNone(
                        _osrm_distance_km(BASE, *coords))
                    mock_get.assert_not_called()

    def test_plain_coords_still_route(self):
        with patch("requests.get") as mock_get:
            mock_get.return_value = _resp(_distance_payload())
            self.assertEqual(
                _osrm_distance_km(BASE, *GOOD), 5.0)
            url = mock_get.call_args.args[0]
            self.assertIn("-5.81,35.78;-5.81,35.9", url)
        # Plain decimal text stays accepted (pinned lane).
        with patch("requests.get") as mock_get:
            mock_get.return_value = _resp(_distance_payload())
            self.assertEqual(
                _osrm_distance_km(
                    BASE, "35.78", "-5.81", "35.90", "-5.81"),
                5.0)

    def test_bad_osrm_distance_refused(self):
        for meters in (-5000, math.inf, math.nan, True, "abc"):
            with self.subTest(meters=repr(meters)):
                with patch("requests.get") as mock_get:
                    mock_get.return_value = _resp(
                        _distance_payload(meters))
                    self.assertIsNone(
                        _osrm_distance_km(BASE, *GOOD))

    def test_road_distance_garbage_falls_back_zero(self):
        with patch("tenancy.routing._osrm_base_url",
                   return_value=BASE), \
                patch("requests.get") as mock_get:
            mock_get.return_value = _resp(_distance_payload())
            self.assertEqual(
                road_distance_km(999, 0, 35.7, -5.8), 0.0)
            self.assertEqual(
                road_distance_km(True, 0, 35.7, -5.8), 0.0)
            mock_get.assert_not_called()
            self.assertEqual(road_distance_km(*GOOD), 5.0)


class Next87COsrmRouteTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def _route_payload(self, distance=5000, duration=600,
                       coords=None):
        if coords is None:
            coords = [[-5.81, 35.78], [-5.81, 35.90]]
        return {"code": "Ok", "routes": [{
            "distance": distance, "duration": duration,
            "geometry": {"coordinates": coords}}]}

    def test_garbage_coords_never_reach_osrm(self):
        for coords in (("3_5.7", -5.81, 35.90, -5.81),
                       (True, -5.81, 35.90, -5.81),
                       (999, -5.81, 35.90, -5.81)):
            with self.subTest(coords=repr(coords)):
                with patch("requests.get") as mock_get:
                    mock_get.return_value = _resp(
                        self._route_payload())
                    self.assertIsNone(_osrm_route(BASE, *coords))
                    mock_get.assert_not_called()

    def test_bad_route_numbers_refused(self):
        for kwargs in ({"distance": -1}, {"duration": -60},
                       {"distance": math.inf},
                       {"duration": math.nan}):
            with self.subTest(kwargs=repr(kwargs)):
                with patch("requests.get") as mock_get:
                    mock_get.return_value = _resp(
                        self._route_payload(**kwargs))
                    self.assertIsNone(_osrm_route(BASE, *GOOD))

    def test_geometry_pairs_validated(self):
        payload = self._route_payload(coords=[
            [-5.81, 35.78], [999, 35.85], ["x", 35.86],
            [-5.81, 35.90]])
        with patch("requests.get") as mock_get:
            mock_get.return_value = _resp(payload)
            out = _osrm_route(BASE, *GOOD)
        self.assertEqual(out["geometry"],
                         [[35.78, -5.81], [35.90, -5.81]])
        self.assertEqual(out["distance_km"], 5.0)

    def test_plain_route_still_passes(self):
        with patch("requests.get") as mock_get:
            mock_get.return_value = _resp(self._route_payload())
            out = _osrm_route(BASE, *GOOD)
        self.assertEqual(out["distance_km"], 5.0)
        self.assertEqual(out["duration_min"], 10)
        self.assertEqual(len(out["geometry"]), 2)


class Next87CPinTests(SimpleTestCase):
    def test_null_island_split_pinned(self):
        # road_route gates valid_coord ((0,0) = no coordinate);
        # road_distance still measures from it (next86 split).
        self.assertEqual(
            road_route(0, 0, 0, 1),
            {"geometry": [], "distance_km": 0.0,
             "duration_min": 0})
        with patch("tenancy.routing._osrm_base_url",
                   return_value=""):
            self.assertGreater(road_distance_km(0, 0, 0, 1), 100)

    def test_legacy_half_pair_unrelated_edit_unblocked(self):
        instance = SimpleNamespace(
            lat=35.7, lng=None,
            is_menu_temporarily_disabled=False,
            menu_disabled_note="", is_menu_published=False,
            menu_only_mode=False)
        s = ProfileSerializer(instance, data={}, partial=True)
        self.assertTrue(s.is_valid(), s.errors)
        # Writing either key still forces a complete pair.
        s = ProfileSerializer(
            instance, data={"lat": 36.0}, partial=True)
        self.assertFalse(s.is_valid())
        s = ProfileSerializer(
            instance, data={"lng": -5.8}, partial=True)
        self.assertTrue(s.is_valid(), s.errors)
