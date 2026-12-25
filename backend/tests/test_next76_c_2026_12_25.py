"""Kepoli next76 Track C: checkout zone usable-shape fail-open.

Fresh (next75 C residual): checkout_zone_out_of_range failed
open only when a polygon zone stored <3 points or a radius
zone had no centre, so a zone storing >=3 points of which
<3 are usable (respelled/malformed, skipped by contains_point
since next75), a non-list polygon, an unknown shape_type, or
a radius zone with a negative/non-finite radius judged
contains=False and rejected EVERY checkout -- against its
own "no usable polygon cannot judge, fail open" rule. A
shape that cannot judge fails open; a usable shape still
rejects a genuinely outside point. Wallet OFF.
"""
from types import SimpleNamespace

from django.test import TransactionTestCase

from tests._dbprobe import db_available
from tests._isolation import reset_public_schema_state

SQUARE = [
    {"lat": 33.58, "lng": -7.62}, {"lat": 33.58, "lng": -7.58},
    {"lat": 33.62, "lng": -7.58}, {"lat": 33.62, "lng": -7.62},
]
INSIDE = (33.60, -7.60)
OUTSIDE = (33.80, -7.60)


class Next76CTests(TransactionTestCase):
    serialized_rollback = False

    def setUp(self):
        if not db_available():
            self.skipTest("Postgres unavailable")
        reset_public_schema_state()

    def _oor(self, zone, point=INSIDE):
        from accounts.delivery_scale import checkout_zone_out_of_range

        profile = SimpleNamespace(delivery_zone_id=zone.id)
        return checkout_zone_out_of_range(profile, *point)

    def _zone(self, **over):
        from accounts.models import DeliveryZone

        base = dict(name="Z", city="Casablanca", polygon=SQUARE,
                    center_lat=33.60, center_lng=-7.60,
                    approx_radius_km=2)
        base.update(over)
        return DeliveryZone.objects.create(**base)

    def test_unusable_shape_fails_open(self):
        respelled = [
            {"lat": "33.5_8", "lng": -7.62},
            {"lat": "3.358e1", "lng": -7.58},
            {"lat": "\u0663\u0663.62", "lng": -7.58},
            {"lat": 33.62, "lng": -7.62},
        ]
        # >=3 stored, only 1 usable: cannot judge.
        self.assertFalse(self._oor(self._zone(polygon=respelled)))
        self.assertFalse(self._oor(
            self._zone(polygon=respelled), OUTSIDE))
        # 2 usable + garbage is still <3 usable.
        mixed = SQUARE[:2] + [{"lat": "x", "lng": None}, "junk", 7]
        self.assertFalse(self._oor(self._zone(polygon=mixed), OUTSIDE))
        # Non-list polygon / unknown shape cannot judge.
        self.assertFalse(self._oor(
            self._zone(polygon={"lat": 33.6, "lng": -7.6}), OUTSIDE))
        self.assertFalse(self._oor(
            self._zone(shape_type="circle"), OUTSIDE))
        # Radius zone with unusable radius cannot judge.
        for radius in (-2, float("inf"), float("nan")):
            with self.subTest(radius=radius):
                zone = self._zone(
                    shape_type="radius", polygon=[],
                    approx_radius_km=radius)
                self.assertFalse(self._oor(zone, INSIDE))
                self.assertFalse(self._oor(zone, OUTSIDE))

    def test_usable_shape_still_judges(self):
        zone = self._zone()
        self.assertFalse(self._oor(zone, INSIDE))
        self.assertTrue(self._oor(zone, OUTSIDE))
        # Extra garbage points beside >=3 usable: shape judges.
        zone = self._zone(polygon=SQUARE + [{"lat": "x", "lng": 1}])
        self.assertFalse(self._oor(zone, INSIDE))
        self.assertTrue(self._oor(zone, OUTSIDE))
        radius_zone = self._zone(shape_type="radius", polygon=[])
        self.assertFalse(self._oor(radius_zone, (33.605, -7.605)))
        self.assertTrue(self._oor(radius_zone, OUTSIDE))
        # Existing pins unchanged: no zone / no coords fail open.
        from accounts.delivery_scale import checkout_zone_out_of_range

        self.assertFalse(checkout_zone_out_of_range(
            SimpleNamespace(delivery_zone_id=None), *OUTSIDE))
        self.assertFalse(self._oor(zone, (None, None)))
