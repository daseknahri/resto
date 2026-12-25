"""Kepoli next65 Track C: driver cfg float plain-text strictness.

Fresh: delivery_config._as_float parsed cfg/env text with
float(), so respelled values -- underscore (2_0), exponent
(1e1), Arabic-Indic digits -- silently moved dispatch radius /
rating gate / GPS radius to a value never typed in plain form,
while _as_int beside it already requires plain ASCII digits
(next15 C). Plain decimal text only for string cfg; invalid
falls back to the flagged default, int/float unchanged.
Wallet OFF.
"""
from django.test import TransactionTestCase


class Next65CTests(TransactionTestCase):
    def test_respelled_cfg_float_defaults(self):
        from accounts.delivery_config import (
            dispatch_radius_km, min_driver_rating,
            pickup_gps_radius_km, stack_dropoff_radius_km)

        self.assertEqual(
            dispatch_radius_km({"dispatch_radius_km": "2_0"}), 10.0)
        self.assertEqual(
            stack_dropoff_radius_km(
                {"stack_dropoff_radius_km": "1e1"}), 2.0)
        self.assertEqual(
            min_driver_rating({"min_driver_rating": "5e0"}), 3.5)
        self.assertEqual(
            pickup_gps_radius_km(
                {"pickup_gps_radius_km": "\u0661"}), 0.5)
        self.assertEqual(
            dispatch_radius_km(
                {"dispatch_radius_km": "\uff12\uff10"}), 10.0)

    def test_plain_cfg_float_still_passes(self):
        from accounts.delivery_config import (
            dispatch_radius_km, min_driver_rating)

        self.assertEqual(
            dispatch_radius_km({"dispatch_radius_km": "2.5"}), 2.5)
        self.assertEqual(
            dispatch_radius_km({"dispatch_radius_km": " 2.5 "}), 2.5)
        self.assertEqual(
            dispatch_radius_km({"dispatch_radius_km": 3}), 3.0)
        self.assertEqual(
            dispatch_radius_km({"dispatch_radius_km": 3.5}), 3.5)
        self.assertEqual(
            min_driver_rating({"min_driver_rating": "4.0"}), 4.0)
        self.assertEqual(
            dispatch_radius_km({"dispatch_radius_km": "inf"}), 10.0)
        self.assertEqual(
            dispatch_radius_km({"dispatch_radius_km": True}), 10.0)
