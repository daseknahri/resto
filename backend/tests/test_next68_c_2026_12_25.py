"""Kepoli next68 Track C: zone fee_tiers plain-exact strictness.

Fresh (next67 C residual): _validate_fee_tiers parsed km_up_to
and fee with float(), so respelled text (underscore 1_0,
exponent 1e1, Arabic-Indic/fullwidth digits) set the tier that
customers are charged / the auto-fee drivers are paid from, and
a sub-cent fee (10.005) was stored as a float for the auto-fee
lane to round -- money never typed in plain exact form, while
explicit admin fee/payout already refuses both (next67).
String numbers plain decimal only; fee exact 2dp (string or
JSON number); km_up_to JSON numbers unchanged. Wallet OFF.
"""
from decimal import Decimal

from django.test import SimpleTestCase


class Next68CTests(SimpleTestCase):
    def test_respelled_or_subcent_tier_refused(self):
        from accounts.views import _validate_fee_tiers

        cases = [
            [{"km_up_to": 5, "fee": "1_0"}],
            [{"km_up_to": 5, "fee": "1e1"}],
            [{"km_up_to": 5, "fee": "\u0661\u0660"}],
            [{"km_up_to": 5, "fee": "\uff11\uff10"}],
            [{"km_up_to": 5, "fee": "10.005"}],
            [{"km_up_to": 5, "fee": 10.005}],
            [{"km_up_to": "1_0", "fee": "10.00"}],
            [{"km_up_to": "1e1", "fee": "10.00"}],
            [{"km_up_to": "\u0661\u0660", "fee": "10.00"}],
        ]
        for tiers in cases:
            with self.subTest(tiers=tiers):
                cleaned, err = _validate_fee_tiers(tiers)
                self.assertIsNone(cleaned)
                self.assertIn("fee_tiers[0]", err)

    def test_plain_tier_still_passes(self):
        from accounts.views import _validate_fee_tiers

        cleaned, err = _validate_fee_tiers(
            [{"km_up_to": "5.5", "fee": "10.00"},
             {"km_up_to": None, "fee": 15},
             {"km_up_to": 10, "fee": "12.500"}])
        self.assertIsNone(err)
        self.assertEqual(cleaned[0], {"km_up_to": 5.5, "fee": 10.0})
        self.assertEqual(cleaned[1], {"km_up_to": None, "fee": 15.0})
        self.assertEqual(
            Decimal(str(cleaned[2]["fee"])), Decimal("12.50"))
