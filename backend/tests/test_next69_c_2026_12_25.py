"""Kepoli next69 Track C: zone approx_radius_km plain-text strictness.

Fresh (next68 C residual): _validate_radius parsed the zone
radius with float(), so respelled text (underscore 1_0,
exponent 1e1, Arabic-Indic/fullwidth digits) set the delivery
zone radius at a number never typed in plain form, while zone
fee_tiers already refuse respelled text (next68). Plain decimal
text only for string radii; JSON numbers unchanged. Wallet OFF.
"""
from django.test import SimpleTestCase


class Next69CTests(SimpleTestCase):
    def test_respelled_radius_refused(self):
        from accounts.views import _validate_radius

        for raw in ("1_0", "1_0.5", "1e1", "1E1", "5e0",
                    "\u0661\u0660", "\uff11\uff10", "\u0661\u0660.\u0665"):
            with self.subTest(raw=raw):
                radius, err = _validate_radius(raw)
                self.assertIsNone(radius)
                self.assertIn("approx_radius_km", err)

    def test_plain_radius_still_passes(self):
        from accounts.views import _validate_radius

        self.assertEqual(_validate_radius("10.5"), (10.5, None))
        self.assertEqual(_validate_radius(" 10 "), (10.0, None))
        self.assertEqual(_validate_radius(10), (10.0, None))
        self.assertEqual(_validate_radius(10.5), (10.5, None))
        self.assertEqual(_validate_radius("100"), (100.0, None))
        # Range / bool pins unchanged.
        self.assertIsNone(_validate_radius(0)[0])
        self.assertIsNone(_validate_radius("100.1")[0])
        self.assertIsNone(_validate_radius(True)[0])
