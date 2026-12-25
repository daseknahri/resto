"""Kepoli next75 Track C: DeliveryZone.contains_point plain-text belt.

Fresh (next74 C residual): contains_point float()-parsed the
point, the stored polygon points and approx_radius_km, so
respelled text (underscore 33.6_0, exponent 3.36e1,
Arabic-Indic/fullwidth digits) counted as a coordinate never
typed in plain form, a bool point/centre read as 1.0, and an
infinite radius contained every point -- while valid_coord /
haversine_km (next74 A) and stored fee_tiers (next74 C) refuse
respelled text. Worse, a respelled centre made haversine_km
return 0.0, so a radius zone contained ANY point. Plain
decimal text only for string values; respelled/bool/non-finite
point or centre/radius is unusable (False), respelled polygon
points are skipped like malformed points. Numbers/plain text
and non-string numerics unchanged. Wallet OFF.
"""
from decimal import Decimal

from django.test import SimpleTestCase

SQUARE = [
    {"lat": 33.58, "lng": -7.62}, {"lat": 33.58, "lng": -7.58},
    {"lat": 33.62, "lng": -7.58}, {"lat": 33.62, "lng": -7.62},
]
RESPELLED_LAT = ("33.6_0", "3.36e1", "\u0663\u0663.\u0666\u0660",
                 "\uff13\uff13.\uff16\uff10")


def _zone(**over):
    from accounts.models import DeliveryZone

    base = dict(name="Z", city="Casablanca", polygon=SQUARE,
                center_lat=33.60, center_lng=-7.60,
                approx_radius_km=2)
    base.update(over)
    return DeliveryZone(**base)


class Next75CTests(SimpleTestCase):
    def test_respelled_bool_nonfinite_contains_refused(self):
        zone = _zone()
        for raw in RESPELLED_LAT:
            with self.subTest(raw=raw):
                # Respelled point arg: unusable, not inside.
                self.assertFalse(zone.contains_point(raw, -7.60))
                # Respelled stored polygon: points skipped,
                # <3 usable points cannot contain.
                respelled = [
                    {"lat": f"{pt['lat']:.2f}".replace("33.", "33._"),
                     "lng": pt["lng"]}
                    for pt in SQUARE]
                self.assertFalse(
                    _zone(polygon=respelled).contains_point(
                        33.60, -7.60))
                # Respelled radius-zone centre: unusable, and
                # certainly not "distance 0, contains anything".
                radius_zone = _zone(
                    shape_type="radius", polygon=[],
                    center_lat=raw, approx_radius_km=2)
                self.assertFalse(
                    radius_zone.contains_point(33.60, -7.60))
                self.assertFalse(
                    radius_zone.contains_point(0.0, 0.0))
        # Respelled / bool / infinite radius contains nothing.
        for bad_radius in ("2_0", "2e1", True, float("inf"), "inf"):
            with self.subTest(bad_radius=bad_radius):
                radius_zone = _zone(
                    shape_type="radius", polygon=[],
                    approx_radius_km=bad_radius)
                self.assertFalse(
                    radius_zone.contains_point(33.605, -7.605))
        # Bool point / centre is not the coordinate 1.0.
        radius_zone = _zone(
            shape_type="radius", polygon=[], center_lat=1.0,
            center_lng=-7.60, approx_radius_km=5)
        self.assertFalse(radius_zone.contains_point(True, -7.60))
        radius_zone = _zone(
            shape_type="radius", polygon=[], center_lat=True,
            center_lng=-7.60, approx_radius_km=5)
        self.assertFalse(radius_zone.contains_point(1.0, -7.60))

    def test_plain_contains_still_passes(self):
        zone = _zone()
        self.assertTrue(zone.contains_point(33.60, -7.60))
        self.assertTrue(zone.contains_point("33.60", "-7.60"))
        self.assertTrue(zone.contains_point(
            Decimal("33.60"), Decimal("-7.60")))
        self.assertTrue(zone.contains_point(33.58, -7.60))
        self.assertFalse(zone.contains_point(33.80, -7.60))
        plain_poly = [
            {"lat": "33.58", "lng": "-7.62"},
            {"lat": "33.58", "lng": "-7.58"},
            {"lat": "33.62", "lng": "-7.58"},
            {"lat": "33.62", "lng": "-7.62"},
        ]
        self.assertTrue(
            _zone(polygon=plain_poly).contains_point(33.60, -7.60))
        radius_zone = _zone(shape_type="radius", polygon=[])
        self.assertTrue(radius_zone.contains_point(33.605, -7.605))
        self.assertFalse(radius_zone.contains_point(33.80, -7.60))
        radius_zone = _zone(
            shape_type="radius", polygon=[], center_lat="33.60",
            center_lng="-7.60", approx_radius_km="2")
        self.assertTrue(radius_zone.contains_point(33.605, -7.605))
        # Existing pins unchanged.
        self.assertFalse(zone.contains_point("nan", -7.60))
        self.assertFalse(zone.contains_point(None, -7.60))
        self.assertFalse(_zone(polygon=[]).contains_point(33.6, -7.6))
