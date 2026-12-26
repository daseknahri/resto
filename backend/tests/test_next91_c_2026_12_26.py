"""Kepoli next91 Track C: ride address + scheduled_for belts.

Residual (next90 C): ride pickup/dropoff address truncated
[:255] at create (non-string already refused next6);
scheduled_for str()-coerced before parse_datetime, and falsy
garbage (0/False/[]) silently read as an immediate trip.
Real text within cap only now, refused before any lookup/
mutation; absent/null/empty scheduled_for stays immediate,
fitting unchanged. Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TransactionTestCase

from accounts.ride_views import RideCreateView

_COORDS = {"pickup_lat": "33.5", "pickup_lng": "-7.6",
           "dropoff_lat": "33.6", "dropoff_lng": "-7.7"}


class Next91CRideCreateTests(TransactionTestCase):
    def _create(self, data):
        req = SimpleNamespace(
            data={**_COORDS, **data},
            user=SimpleNamespace(id=9, wallet_balance="0"))
        with patch("accounts.ride_views._vertical_gate",
                   return_value=None):
            return RideCreateView().post(req)

    def test_address_overlong_refused(self):
        for field in ("pickup_address", "dropoff_address"):
            with self.subTest(field=field):
                resp = self._create(
                    {"payment_method": "cash", field: "x" * 256})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 f"bad_{field}")

    def test_address_fitting_proceeds(self):
        # Fitting addresses pass the cap belt; estimate then
        # runs and the cash create reaches the DB guard, which
        # has no tenant tables in this harness -- any outcome
        # except the address belt proves the belt passed.
        try:
            resp = self._create(
                {"payment_method": "cash",
                 "pickup_address": "x" * 255,
                 "dropoff_address": "x" * 255})
        except Exception:
            return
        self.assertNotEqual(resp.data.get("code"),
                            "bad_pickup_address")
        self.assertNotEqual(resp.data.get("code"),
                            "bad_dropoff_address")

    def test_scheduled_for_nonstring_refused(self):
        for value in (0, False, [], {}, 123, True,
                      ["2027-01-01T10:00:00+00:00"]):
            with self.subTest(value=repr(value)):
                resp = self._create(
                    {"payment_method": "cash",
                     "scheduled_for": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_scheduled_for")

    def test_scheduled_for_absent_or_empty_immediate(self):
        for data in ({}, {"scheduled_for": None},
                     {"scheduled_for": ""}):
            with self.subTest(data=repr(data)):
                try:
                    resp = self._create(
                        {"payment_method": "cash", **data})
                except Exception:
                    continue
                self.assertNotEqual(resp.data.get("code"),
                                    "bad_scheduled_for")
