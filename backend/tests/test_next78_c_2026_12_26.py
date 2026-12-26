"""Kepoli next78 Track C: driver destination radius plain-text belt.

Fresh (next77 C sibling): DriverDestinationView lat/lng now go
through the plain-decimal _parse_coord belt, but radius_km in the
same PATCH still used raw float(), so respelled text ("1_0",
"1e1", Arabic-Indic/fullwidth digits) set a heading-home radius
never typed in plain form. String radius is plain decimal only,
mirroring _parse_coord; JSON numbers unchanged; the existing
0.1-50 range and bool refusal are unchanged. Wallet OFF.
"""
from decimal import Decimal

from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from tests._dbprobe import db_available
from tests._isolation import reset_public_schema_state

_seq = [0]


def _mk_driver():
    from accounts.models import Customer

    _seq[0] += 1
    return Customer.objects.create(
        phone=f"+21265{_seq[0]:07d}", name="D", phone_verified=True,
        wallet_balance=Decimal("0.00"), is_driver=True,
        driver_approved=True, is_driver_online=True,
        driver_lat=33.59, driver_lng=-7.61,
        driver_position_updated_at=timezone.now(),
        driver_destination_radius_km=3.0)


class Next78CTests(TransactionTestCase):
    serialized_rollback = False

    def setUp(self):
        if not db_available():
            self.skipTest("Postgres unavailable")
        reset_public_schema_state()
        self.factory = APIRequestFactory()

    def _patch(self, driver, data):
        from accounts.views import DriverDestinationView

        req = self.factory.patch(
            "/api/driver/destination/", data, format="json")
        force_authenticate(req, user=driver)
        return DriverDestinationView.as_view()(req)

    def test_respelled_radius_refused(self):
        driver = _mk_driver()
        # Heavy56 integrate pin flip (justified, rerun): ".5"/"5."
        # moved from passes to refused -- heavy47-B's house
        # plain-decimal regex (same as _parse_coord) is the strict
        # superset union; respelled forms never typed plainly.
        for radius in ("1_0", "1e1", ".5", "5.", "١٠", "１０", "nan", "inf",
                       True, [10], {"r": 10}):
            with self.subTest(radius=repr(radius)):
                resp = self._patch(driver, {"radius_km": radius})
                self.assertEqual(resp.status_code, 400)
                self.assertEqual(resp.data.get("code"), "bad_radius")
                driver.refresh_from_db()
                self.assertEqual(
                    driver.driver_destination_radius_km, 3.0)

    def test_plain_radius_still_passes(self):
        driver = _mk_driver()
        for radius, expected in (("10", 10.0), (" 2.5 ", 2.5),
                                 ("+4", 4.0), (10, 10.0), (2.5, 2.5),
                                 ("0.1", 0.1), ("50", 50.0)):
            with self.subTest(radius=repr(radius)):
                resp = self._patch(driver, {"radius_km": radius})
                self.assertEqual(resp.status_code, 200, resp.data)
                driver.refresh_from_db()
                self.assertEqual(
                    driver.driver_destination_radius_km, expected)
        # Existing range pins unchanged.
        for radius in ("0.05", "51", 0, -1):
            with self.subTest(radius=repr(radius)):
                resp = self._patch(driver, {"radius_km": radius})
                self.assertEqual(resp.status_code, 400)
