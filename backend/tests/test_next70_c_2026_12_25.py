"""Kepoli next70 Track C: zone polygon coordinate plain-text.

Fresh (next69 C residual): _valid_polygon parsed lat/lng with
float(), so respelled text (underscore 3_5.7, exponent 3.57e1,
Arabic-Indic/fullwidth digits) set a delivery-zone polygon point
never typed in plain form, while zone radius/fee_tiers already
refuse respelled text (next68/69). Plain decimal text only for
string coordinates; JSON numbers and range/bool pins unchanged.
Wallet OFF.
"""
from django.test import SimpleTestCase


def _poly(lat, lng=-5.8):
    return [{"lat": lat, "lng": lng},
            {"lat": 35.8, "lng": -5.7},
            {"lat": 35.9, "lng": -5.9}]


class Next70CTests(SimpleTestCase):
    def test_respelled_coordinate_refused(self):
        from accounts.views import _valid_polygon

        for raw in ("3_5.7", "35.7e0", "3.57e1", "٣٥.٧", "３５.７"):
            with self.subTest(raw=raw):
                self.assertFalse(_valid_polygon(_poly(raw)))
        self.assertFalse(_valid_polygon(_poly(35.7, lng="-5_8")))

    def test_plain_coordinate_still_passes(self):
        from accounts.views import _valid_polygon

        self.assertTrue(_valid_polygon(_poly(35.7)))
        self.assertTrue(_valid_polygon(_poly("35.7")))
        self.assertTrue(_valid_polygon(_poly(" 35.7 ", lng="-5.8")))
        self.assertTrue(_valid_polygon(_poly(-35)))
        # Range / bool / shape pins unchanged.
        self.assertFalse(_valid_polygon(_poly(91)))
        self.assertFalse(_valid_polygon(_poly(True)))
        self.assertFalse(_valid_polygon(_poly("abc")))
        self.assertFalse(_valid_polygon(_poly(35.7)[:2]))
