"""Kepoli next16 Track C: non-finite delivery/ride money + blank papers.

Fresh: haversine_km(NaN/Inf coords) returned ~half the Earth's
circumference (min(1.0, NaN) kept 1.0) instead of 0.0, and the
delivery-pricing / ride-fare Decimal coercion passed NaN/Infinity
and negatives through -- comparisons raised InvalidOperation or
quantize() crashed, and a negative fare config could price a ride
below zero. Non-finite/bool/negative money config reads as 0,
bool/non-finite distance or radius reads as unknown/unset.
Carried (KYC audit): a whitespace-only paper URL counted as a
present document in papers_state, can_work_qs and the dispatch
candidate query, so a driver with blank papers could work / be
offered jobs. Blank-after-strip is missing. Wallet OFF.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, override_settings

NAN = Decimal("NaN")
INF = Decimal("Infinity")


def _profile(**overrides):
    base = {
        "delivery_fee": Decimal("20"), "delivery_base_fee": Decimal("5"),
        "delivery_per_km": Decimal("2"), "delivery_free_over": Decimal("0"),
        "delivery_radius_km": None, "delivery_commission_pct": Decimal("0"),
    }
    base.update(overrides)
    return SimpleNamespace(**base)


class HaversineNonFiniteTests(SimpleTestCase):
    def test_non_finite_coords_measure_zero(self):
        from tenancy.delivery_pricing import haversine_km

        for bad in (float("nan"), float("inf"), float("-inf"), "nan", "inf"):
            with self.subTest(coord=bad):
                self.assertEqual(haversine_km(bad, 0, 33.5, -7.6), 0.0)
                self.assertEqual(haversine_km(33.5, -7.6, 33.6, bad), 0.0)

    def test_valid_coords_still_measure(self):
        from tenancy.delivery_pricing import haversine_km

        self.assertGreater(haversine_km(33.5, -7.6, 33.6, -7.5), 0)


class DeliveryPricingNonFiniteTests(SimpleTestCase):
    def test_configured_non_finite_is_not_configured(self):
        from tenancy.delivery_pricing import delivery_pricing_configured

        for bad in (NAN, INF, Decimal("-5"), True):
            with self.subTest(fee=bad):
                profile = _profile(delivery_fee=bad,
                                   delivery_base_fee=Decimal("0"),
                                   delivery_per_km=Decimal("0"))
                self.assertFalse(delivery_pricing_configured(profile))
        self.assertTrue(delivery_pricing_configured(_profile()))

    def test_compute_fee_non_finite_config_falls_back_flat(self):
        from tenancy.delivery_pricing import compute_delivery_fee

        for override in ({"delivery_per_km": INF},
                         {"delivery_per_km": NAN},
                         {"delivery_free_over": NAN},
                         {"delivery_base_fee": NAN}):
            with self.subTest(override=override):
                result = compute_delivery_fee(
                    _profile(**override), distance_km=3.0,
                    food_subtotal=Decimal("100"))
                self.assertFalse(result["out_of_range"])
                self.assertTrue(result["fee"].is_finite())
                self.assertGreaterEqual(result["fee"], Decimal("0"))

    def test_compute_fee_bad_distance_and_radius_ignored(self):
        from tenancy.delivery_pricing import compute_delivery_fee

        for dist in (float("nan"), float("inf"), True, "nan"):
            with self.subTest(distance_km=dist):
                result = compute_delivery_fee(
                    _profile(), distance_km=dist,
                    food_subtotal=Decimal("50"))
                self.assertIsNone(result["distance_km"])
                self.assertFalse(result["out_of_range"])
                # per-km configured, distance unknown: max(flat, base).
                self.assertEqual(result["fee"], Decimal("20.00"))
        for radius in (True, float("nan"), -5, "nan"):
            with self.subTest(radius=radius):
                result = compute_delivery_fee(
                    _profile(delivery_radius_km=radius), distance_km=3.0,
                    food_subtotal=Decimal("50"))
                self.assertFalse(result["out_of_range"])
                self.assertEqual(result["fee"], Decimal("11.00"))

    def test_compute_fee_negative_config_reads_zero(self):
        from tenancy.delivery_pricing import compute_delivery_fee

        result = compute_delivery_fee(
            _profile(delivery_base_fee=Decimal("-50")),
            distance_km=2.0, food_subtotal=Decimal("50"))
        self.assertEqual(result["fee"], Decimal("4.00"))
        result = compute_delivery_fee(
            _profile(delivery_per_km=Decimal("0"),
                     delivery_fee=Decimal("-20")),
            distance_km=None, food_subtotal=Decimal("50"))
        self.assertEqual(result["fee"], Decimal("0.00"))

    def test_split_fee_non_finite(self):
        from tenancy.delivery_pricing import split_delivery_fee

        for fee in (NAN, INF, Decimal("-10"), True):
            with self.subTest(fee=fee):
                result = split_delivery_fee(_profile(), fee)
                self.assertEqual(result["driver_payout"], Decimal("0.00"))
                self.assertEqual(result["platform_commission"], Decimal("0.00"))
        result = split_delivery_fee(
            _profile(delivery_commission_pct=NAN), Decimal("20"))
        self.assertEqual(result["driver_payout"], Decimal("20.00"))
        self.assertEqual(result["platform_commission"], Decimal("0.00"))
        result = split_delivery_fee(
            _profile(delivery_commission_pct=Decimal("10")), Decimal("20"))
        self.assertEqual(result["driver_payout"], Decimal("18.00"))
        self.assertEqual(result["platform_commission"], Decimal("2.00"))


class RideFareNonFiniteTests(SimpleTestCase):
    def _estimate(self, cfg):
        from accounts.ride_service import estimate_ride

        with patch("accounts.ride_service.PlatformConfig") as config, \
                patch("accounts.ride_service.road_distance_km",
                      return_value=10.0):
            config.get_solo.return_value = cfg
            return estimate_ride(33.5, -7.6, 33.6, -7.5)

    def test_non_finite_and_negative_config_fare_zero(self):
        cfg = SimpleNamespace(
            ride_base_fare=NAN, ride_per_km=INF,
            ride_per_minute=Decimal("-5"), ride_minimum_fare=Decimal("-20"))
        result = self._estimate(cfg)
        self.assertEqual(result["fare"], Decimal("0.00"))

    def test_valid_config_fare_unchanged(self):
        cfg = SimpleNamespace(
            ride_base_fare=Decimal("10"), ride_per_km=Decimal("2"),
            ride_per_minute=Decimal("0"), ride_minimum_fare=Decimal("15"))
        result = self._estimate(cfg)
        self.assertEqual(result["fare"], Decimal("30.00"))


class BlankPapersTests(SimpleTestCase):
    def _customer(self, **overrides):
        base = {
            "driver_id_doc_url": "https://x/id", "driver_licence_url": "https://x/lic",
            "driver_insurance_url": "https://x/ins",
            "driver_registration_url": "https://x/reg",
            "is_driver": True, "is_suspended": False,
            "driver_verification_status": "approved", "driver_approved": True,
            "driver_licence_expiry": None, "driver_insurance_expiry": None,
            "is_driver_online": True,
        }
        base.update(overrides)
        return SimpleNamespace(**base)

    @override_settings(DRIVER_PAPERS_REQUIRED=True)
    def test_whitespace_paper_is_missing(self):
        from accounts.driver_gates import driver_can_work, papers_state

        for field in ("driver_id_doc_url", "driver_licence_url",
                      "driver_insurance_url", "driver_registration_url"):
            with self.subTest(field=field):
                customer = self._customer(**{field: "   "})
                self.assertIn(False, papers_state(customer).values())
                ok, code, extra = driver_can_work(customer)
                self.assertFalse(ok)
                self.assertEqual(code, "papers_incomplete")
                self.assertTrue(extra["missing"])

    @override_settings(DRIVER_PAPERS_REQUIRED=True)
    def test_real_papers_still_can_work(self):
        from accounts.driver_gates import driver_can_work

        ok, code, _extra = driver_can_work(self._customer())
        self.assertTrue(ok)
        self.assertEqual(code, "")

    @override_settings(DRIVER_PAPERS_REQUIRED=True)
    def test_can_work_qs_excludes_blank_papers(self):
        from accounts.driver_gates import can_work_qs

        qs = MagicMock()
        qs.filter.return_value = qs
        qs.exclude.return_value = qs
        can_work_qs(qs)
        patterns = [
            str(call) for call in qs.exclude.call_args_list]
        self.assertTrue(
            any("regex" in p for p in patterns),
            f"blank-paper regex exclude missing: {patterns}")
