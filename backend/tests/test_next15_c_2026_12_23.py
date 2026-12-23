"""Kepoli next15 Track C: bool coordinates + delivery config.

Fresh: tenancy.delivery_pricing.valid_coord float()-coerced
booleans, so (True, True) was a valid point at (1, 1) -- ride
estimate/create, dispatch eligibility and zone checks accepted a
boolean as a coordinate, and haversine_km measured from it.
Booleans are not coordinates: valid_coord rejects them and
haversine returns 0.0 (its unparseable contract).
Carried (driver config): delivery_config accessors bool()/int()/
float()-coerced cfg values -- pickup_code_required "false" read
True, max_active_jobs True read 1, min_driver_rating True read
1.0 (rating gate effectively off), dispatch radius True read
1 km, non-finite floats propagated. Invalid cfg values now fall
back to the flagged defaults; env-string spellings still parse.
Wallet OFF.
"""
from django.test import SimpleTestCase


class BoolCoordTests(SimpleTestCase):
    def test_bool_is_not_a_coordinate(self):
        from tenancy.delivery_pricing import haversine_km, valid_coord

        for lat, lng in ((True, True), (True, -5.8), (35.7, False),
                         (False, False)):
            with self.subTest(lat=lat, lng=lng):
                self.assertFalse(valid_coord(lat, lng))
        self.assertEqual(haversine_km(True, True, 35.7, -5.8), 0.0)
        self.assertEqual(haversine_km(35.7, -5.8, True, True), 0.0)

    def test_real_coordinates_still_valid(self):
        from tenancy.delivery_pricing import haversine_km, valid_coord

        self.assertTrue(valid_coord(35.7595, -5.8340))
        self.assertTrue(valid_coord("35.7595", "-5.8340"))
        self.assertGreater(
            haversine_km(35.7595, -5.8340, 35.77, -5.83), 0)

    def test_ride_estimate_rejects_bool_coords(self):
        from accounts.ride_service import estimate_ride

        with self.assertRaises(ValueError):
            estimate_ride(True, True, 35.77, -5.83)


class DeliveryConfigStrictTests(SimpleTestCase):
    def test_pickup_code_required_string_false(self):
        from accounts.delivery_config import pickup_code_required

        self.assertFalse(pickup_code_required(
            {"pickup_code_required": "false"}))
        self.assertFalse(pickup_code_required(
            {"pickup_code_required": "0"}))
        self.assertTrue(pickup_code_required(
            {"pickup_code_required": True}))
        self.assertTrue(pickup_code_required(
            {"pickup_code_required": "true"}))

    def test_bool_and_fractional_cfg_fall_back_to_defaults(self):
        from accounts import delivery_config as dc

        self.assertEqual(dc.max_active_jobs({"max_active_jobs": True}), 2)
        self.assertEqual(dc.max_active_jobs({"max_active_jobs": 1.9}), 2)
        self.assertEqual(dc.max_active_jobs({"max_active_jobs": "3"}), 3)
        self.assertEqual(dc.min_driver_rating({"min_driver_rating": True}),
                         3.5)
        self.assertEqual(dc.dispatch_radius_km(
            {"dispatch_radius_km": True}), 10.0)
        self.assertEqual(dc.dispatch_radius_km(
            {"dispatch_radius_km": float("inf")}), 10.0)
        self.assertEqual(dc.noshow_wait_minutes(
            {"noshow_wait_minutes": True}), 10)
        self.assertEqual(dc.release_exclusion_minutes(
            {"release_exclusion_minutes": 1.9}), 10)
        self.assertEqual(dc.pickup_gps_radius_km(
            {"pickup_gps_radius_km": True}), 0.5)
        self.assertFalse(dc.shift_enforcement_enabled(
            {"shift_enforcement_enabled": ["x"]}))
        self.assertFalse(dc.tip_to_driver({"tip_to_driver": "false"}))
        self.assertEqual(str(dc.driver_min_payout(
            {"driver_min_payout": True})), "10.00")
        self.assertEqual(str(dc.return_payout_pct(
            {"return_payout_pct": True})), "50.00")

    def test_valid_cfg_values_unchanged(self):
        from accounts import delivery_config as dc

        self.assertEqual(dc.max_active_jobs({"max_active_jobs": 4}), 4)
        self.assertEqual(dc.min_driver_rating({"min_driver_rating": 4.2}),
                         4.2)
        self.assertEqual(dc.dispatch_radius_km({"dispatch_radius_km": "7"}),
                         7.0)
        self.assertTrue(dc.shift_enforcement_enabled(
            {"shift_enforcement_enabled": True}))
        self.assertEqual(str(dc.driver_min_payout(
            {"driver_min_payout": "15"})), "15.00")
